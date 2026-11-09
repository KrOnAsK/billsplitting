"""Receipt OCR: image -> line items.

Tesseract does the reading, everything below does the interpreting. Tuned for
Austrian/German restaurant receipts (comma decimals, tax-class letters after
the price, "2 Stk" quantity prefixes) but falls back fine on English ones.
"""
from __future__ import annotations

import functools
import io
import os
import re
import shutil
import threading
from dataclasses import dataclass, asdict
from pathlib import Path

import httpx

from PIL import Image, ImageFilter, ImageMath, ImageOps

try:
    import pytesseract
except ImportError:  # lets the module import in environments without it
    pytesseract = None

try:  # iPhones hand you HEIC unless the user changed a setting they've never seen
    from pillow_heif import register_heif_opener

    register_heif_opener()
except ImportError:
    pass

# A price at the end of a line, optionally followed by a currency symbol and/or
# a tax class letter (A, B, AW, ...) which Austrian registers print per line.
# OCR reads that letter as a digit often enough ("5,60 B" -> "5,60 8"), so one
# spaced-off digit is allowed there too, as are the stars and bars registers
# and paper edges leave behind.
PRICE_END = re.compile(
    r"(?P<price>-?\d{1,4}\s?[.,]\s?\d{2})\s*(?:€|EUR|CHF|\$|[Ll]ei|LEI|RON)?"
    r"(?:\s*[A-Z]{1,2}|\s+\d)?[\s*#]*$"
)
PRICE_ANY = re.compile(r"-?\d{1,4}[.,]\d{2}")

# The unit-price column that sits between the name and the line total:
# "4 APA MIN/PLATA 0.5l X 8.50 | 34.00". Anchored at the end so sizes printed
# inside the name ("0.33l", "300gr") survive.
UNIT_PRICE_TAIL = re.compile(
    r"\s*(?P<mark>[xX*@]\s*)?(?P<unit>\d{1,4}[.,]\d{2})\s*(?:€|EUR|CHF|\$|lei|ron)?\s*$",
    re.IGNORECASE,
)
# A lone "1" in front of the name comes out of OCR as any of these.
QTY_ONE = re.compile(r"^[Iil!]\s+(?=\S{2})")
# ...and the "l" of a drink size comes out as "1": 0,51 / 0,331.
SIZE_L = re.compile(r"\b(0[.,]\d{1,2})1\b")

# "2 x", "2x", "2 Stk", "3 St.", "2"
QTY_PREFIX = re.compile(
    r"^(?P<qty>\d{1,2})\s*(?:[xX*]|Stk\.?|St\.?|Stck\.?)?\s+(?=\D)"
)
QTY_SUFFIX = re.compile(r"^(?P<name>.+?)\s+(?P<qty>\d{1,2})\s*[xX]\s*$")

# Lines that are never a menu item.
NOISE = re.compile(
    r"""\b(
        summe | zwischensumme | gesamt | gesamtbetrag | total | subtotal |
        zu\s*zahlen | betrag | endbetrag | rechnung | rechnungsnr | beleg |
        mwst | ust | steuer | netto | brutto | tax | vat | tva | iva | baza |
        nota\s*de\s*plata | bacsis | bacșis |
        trinkgeld | tip | bar | karte | kartenzahlung | bankomat | visa |
        maestro | mastercard | ec\s*cash | kreditkarte | gegeben | rueckgeld |
        rückgeld | wechselgeld | change | tisch | kellner | bedienung |
        datum | uhrzeit | kasse | bon | tse | signatur | seriennummer |
        atu | uid | iban | bic | tel\.? | telefon | www | http | danke |
        vielen\s*dank | wiedersehen | öffnungszeiten | oeffnungszeiten |
        totale | subtotale | totaal | subtotaal | totalt | sous[\s-]*total |
        suma | razem | celkem | spolu | skupaj | ukupno | összesen | toplam |
        summa | yhteensä | i\s*alt | importe | montant | итого | всего |
        σύνολο | συνολο | contanti | carta | resto | cash | card | espèces |
        especes | rendu | efectivo | tarjeta | cambio | gotovina | kartica |
        gotówka | hotovost
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

TOTAL_LINE = re.compile(
    r"""\b(summe | gesamt(betrag)? | total | zu\s*zahlen | endbetrag |
           totale | totaal | totalt | suma | razem | celkem | spolu | skupaj |
           ukupno | összesen | toplam | summa | yhteensä | i\s*alt |
           итого | всего | σύνολο | συνολο)\b""",
    re.IGNORECASE | re.VERBOSE,
)

# Words that mark a header line as the name of the place rather than the
# receipt's paperwork. Checked before NOISE, because "bar" is in both.
PLACE_HINT = re.compile(
    r"""\b(
        restaurant | ristorante | restaurante | cafe | café | caffe | kaffee |
        bar | pizzeria | trattoria | osteria | taverna | bistro | brasserie |
        gasthaus | gasthof | wirtshaus | heuriger | beisl | stüberl |
        hotel | pub | imbiss | kebap | kebab | sushi | grill | bakery |
        bäckerei | konditorei | berăria | berarie | crama | pensiune
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)


# --------------------------------------------------------------------------- #
# Language packs
#
# The image ships German, English and Romanian. Anything else is fetched from
# the official tesseract data repository on demand and kept in the data volume,
# so it survives a rebuild and can be thrown away when no trip wants it any
# more. Only codes in LANG_NAMES below are ever fetched — the code goes into a
# URL and a filename, so it is never taken on trust from the request.
# --------------------------------------------------------------------------- #

TESSDATA_URL = "https://github.com/tesseract-ocr/tessdata_fast/raw/main/{code}.traineddata"
TESSDATA_DIR = Path(os.environ.get("ZECHE_TESSDATA", "/data/tessdata"))
SYSTEM_TESSDATA = [
    Path("/usr/share/tesseract-ocr/5/tessdata"),
    Path("/usr/share/tesseract-ocr/4.00/tessdata"),
    Path("/usr/share/tessdata"),
]
LANG_CODE = re.compile(r"[a-z]{3}(?:_[a-z]{3,4})?")
_download_lock = threading.Lock()

# Tesseract uses ISO 639-2/T codes. This doubles as the whitelist of what may
# be downloaded, so a code that is not here simply cannot be asked for.
LANG_NAMES = {
    "deu": "German", "eng": "English", "ron": "Romanian", "fra": "French",
    "ita": "Italian", "spa": "Spanish", "por": "Portuguese", "nld": "Dutch",
    "pol": "Polish", "ces": "Czech", "slk": "Slovak", "hun": "Hungarian",
    "hrv": "Croatian", "slv": "Slovenian", "srp": "Serbian", "bul": "Bulgarian",
    "ell": "Greek", "tur": "Turkish", "swe": "Swedish", "nor": "Norwegian",
    "dan": "Danish", "fin": "Finnish", "isl": "Icelandic", "ukr": "Ukrainian",
    "rus": "Russian", "sqi": "Albanian", "mkd": "Macedonian", "cat": "Catalan",
    "heb": "Hebrew", "ara": "Arabic", "jpn": "Japanese", "kor": "Korean",
    "tha": "Thai", "vie": "Vietnamese", "ind": "Indonesian", "chi_sim": "Chinese",
    "chi_tra": "Chinese (traditional)", "est": "Estonian", "lav": "Latvian",
    "lit": "Lithuanian", "msa": "Malay", "swa": "Swahili", "hin": "Hindi",
    "fas": "Persian", "aze": "Azerbaijani", "bel": "Belarusian", "ben": "Bengali",
    "urd": "Urdu", "cym": "Welsh", "gle": "Irish", "afr": "Afrikaans",
    "kat": "Georgian", "hye": "Armenian", "kaz": "Kazakh", "uzb": "Uzbek",
    "bos": "Bosnian", "eus": "Basque", "glg": "Galician", "lat": "Latin",
}


def setup_tessdata() -> None:
    """Point tesseract at a writable directory that starts out as the image's.

    The built-ins go in as symlinks, so 'is this a real file?' is exactly the
    same question as 'did we download this?' — which is all the cleanup needs
    to know.
    """
    try:
        TESSDATA_DIR.mkdir(parents=True, exist_ok=True)
        for src in SYSTEM_TESSDATA:
            if not src.is_dir():
                continue
            for f in src.glob("*.traineddata"):
                link = TESSDATA_DIR / f.name
                if not link.exists():
                    try:
                        link.symlink_to(f)
                    except OSError:  # filesystem without symlinks
                        shutil.copy2(f, link)
            break
        os.environ["TESSDATA_PREFIX"] = str(TESSDATA_DIR)
        available_langs.cache_clear()
    except OSError:
        pass  # read-only volume: carry on with whatever the image ships


@functools.cache
def available_langs() -> list[str]:
    """Language packs tesseract can use right now."""
    if pytesseract is None:
        return []
    try:
        return sorted(set(pytesseract.get_languages(config="")) - {"osd"})
    except Exception:  # tesseract missing or too old for --list-langs
        return []


def downloaded_langs() -> list[str]:
    """The ones we fetched — real files, as opposed to the symlinked built-ins."""
    if not TESSDATA_DIR.is_dir():
        return []
    return sorted(
        p.stem for p in TESSDATA_DIR.glob("*.traineddata")
        if p.is_file() and not p.is_symlink()
    )


def offerable_langs() -> list[dict]:
    have = set(available_langs())
    return [
        {"code": c, "label": n, "installed": c in have}
        for c, n in sorted(LANG_NAMES.items(), key=lambda kv: kv[1])
    ]


def ensure_lang(code: str) -> bool:
    """Download one language pack if it isn't here yet. True if usable after."""
    if code in available_langs() or (TESSDATA_DIR / f"{code}.traineddata").exists():
        return True
    if code not in LANG_NAMES or not LANG_CODE.fullmatch(code):
        return False  # never build a URL or a path out of an unvetted string

    with _download_lock:  # two receipts at once must not race on one file
        available_langs.cache_clear()
        if code in available_langs():
            return True
        target = TESSDATA_DIR / f"{code}.traineddata"
        tmp = TESSDATA_DIR / f".{code}.part"
        try:
            with httpx.stream("GET", TESSDATA_URL.format(code=code),
                              follow_redirects=True, timeout=120) as r:
                r.raise_for_status()
                with open(tmp, "wb") as fh:
                    for chunk in r.iter_bytes(65536):
                        fh.write(chunk)
            if tmp.stat().st_size < 100_000:
                raise ValueError("that download is too small to be a language")
            tmp.replace(target)  # atomic: tesseract never sees a partial file
            available_langs.cache_clear()
            # Confirm tesseract will actually load it — but only where there is
            # a tesseract to ask, or a machine without one would delete every
            # file it just correctly downloaded.
            if pytesseract is not None and code not in available_langs():
                raise ValueError("tesseract will not load it")
            return True
        except Exception:
            for p in (tmp, target):
                p.unlink(missing_ok=True)
            available_langs.cache_clear()
            return False


def ensure_langs(spec: str) -> str:
    """Fetch every part of a 'deu+eng' spec, returning what actually works."""
    ok = [p for p in spec.replace(" ", "").split("+") if p and ensure_lang(p)]
    return "+".join(ok)


def remove_lang(code: str) -> bool:
    """Delete a downloaded pack. Built-ins are symlinks and are left alone."""
    if not LANG_CODE.fullmatch(code or ""):
        return False
    path = TESSDATA_DIR / f"{code}.traineddata"
    if not path.is_file() or path.is_symlink():
        return False
    path.unlink(missing_ok=True)
    available_langs.cache_clear()
    return True


def lang_label(code: str) -> str:
    return " + ".join(LANG_NAMES.get(p, p) for p in code.split("+"))


def resolve_lang(requested: str, fallback: str) -> str:
    """Whitelist what reaches tesseract; anything unknown falls back."""
    parts = [p for p in requested.replace(" ", "").split("+") if p]
    have = set(available_langs())
    if parts and have.issuperset(parts):
        return "+".join(parts)
    return fallback


@dataclass
class ParsedItem:
    name: str
    qty: float
    total: float


def _to_float(raw: str) -> float:
    return float(raw.replace(" ", "").replace(",", "."))


def _flatten(img: Image.Image) -> Image.Image:
    """Divide out the lighting, leaving dark ink on an even white.

    Tesseract picks one black/white threshold for the whole picture, so a
    shadow across the paper used to swallow every line underneath it. The
    background is whatever is left once the ink has been dilated away; the
    table around the receipt is its own background and so comes out white too.
    Dilate-then-erode rather than a blur, because a blur smears paper into the
    table and paints a black frame around the receipt.
    """
    small = img.copy()
    small.thumbnail((400, 400))
    paper = small.filter(ImageFilter.MaxFilter(9)).filter(ImageFilter.MinFilter(9))
    paper = paper.resize(img.size, Image.BILINEAR)
    flat = ImageMath.lambda_eval(
        lambda a: a["min"](a["float"](a["ink"]) * 255 / (a["float"](a["paper"]) + 1), 255),
        ink=img, paper=paper,
    )
    return flat.convert("L")


def _skew(img: Image.Image) -> float:
    """Degrees the text is tilted by, found by trying angles on a thumbnail.

    When the lines are level, the row-by-row brightness swings hardest between
    text and gap. A few degrees off is enough to cost tesseract whole words,
    and nobody holds a phone square to a receipt.
    """
    small = img.copy()
    small.thumbnail((500, 500))

    def crispness(angle: float) -> float:
        rows = small.rotate(angle, resample=Image.BILINEAR, fillcolor=255)
        profile = list(rows.resize((1, rows.height), Image.BOX).getdata())
        return sum((a - b) ** 2 for a, b in zip(profile, profile[1:]))

    # ponytail: ±15° only. A receipt lying sideways needs the EXIF flag, which
    # phones set; tesseract's OSD if that ever turns out not to be enough.
    coarse = max(range(-15, 16), key=crispness)
    return max((coarse + d / 4 for d in range(-4, 5)), key=crispness)


def preprocess(data: bytes) -> Image.Image:
    """Grayscale, even out the light, level the lines, upscale small crops."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    img = _flatten(img.convert("L"))

    angle = _skew(img)
    if abs(angle) >= 0.5:
        img = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=255)

    # Tesseract wants roughly 300 DPI; phone photos of a narrow receipt are
    # often below that once cropped.
    w, h = img.size
    if max(w, h) < 1600:
        scale = 1600 / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)

    return img.filter(ImageFilter.SHARPEN)


def read_text(data: bytes, lang: str = "deu+eng") -> str:
    """OCR the image twice with different layout assumptions, keep the better run."""
    if pytesseract is None:
        raise RuntimeError("pytesseract is not installed")

    img = preprocess(data)
    best_text, best_score = "", (False, -1)
    # 6 = one uniform block, 4 = one column, 11 = sparse text. 11 is the one
    # that copes when the receipt is only part of the frame (hand, table, etc).
    for psm in (6, 4, 11):
        try:
            text = pytesseract.image_to_string(
                img, lang=lang, config=f"--psm {psm} -c preserve_interword_spaces=1"
            )
        except pytesseract.TesseractError:
            continue
        got = parse_lines(text)
        adds_up = got.stated_total is not None and abs(
            sum(i.total for i in got.items) - got.stated_total) < 0.011
        # A run that sums to the printed total read every price right; that
        # beats a run that merely found more lines.
        score = (adds_up, len(got.items))
        if score > best_score:
            best_text, best_score = text, score
    return best_text


@dataclass
class ParseResult:
    items: list[ParsedItem]
    stated_total: float | None
    raw_text: str
    place: str = ""

    def to_dict(self):
        return {
            "items": [asdict(i) for i in self.items],
            "stated_total": self.stated_total,
            "raw_text": self.raw_text,
            "place": self.place,
        }


def guess_place(text: str, limit: int = 10) -> str:
    """The restaurant name, taken from the header lines above the items."""
    fallback = ""
    for raw in text.splitlines()[:limit]:
        line = re.sub(r"\s{2,}", " ", raw).strip(" \t*=|.-–—_")
        if not 3 <= len(line) <= 40 or PRICE_ANY.search(line):
            continue
        if len(re.findall(r"[^\W\d_]", line)) < 3:  # needs real letters
            continue
        if PLACE_HINT.search(line):
            return line
        if not fallback and not NOISE.search(line):
            fallback = line
    return fallback


def _qty(head: str, marked: bool = False) -> tuple[float, str]:
    """Peel the quantity off a name: "2 Bier", "2x Bier", "Bier 2x", "I Bier"."""
    qm = QTY_PREFIX.match(head)
    if qm:
        return float(qm.group("qty")), head[qm.end():].strip()
    one = QTY_ONE.match(head)
    if one:
        return 1.0, head[one.end():].strip()
    # "Bier 2 x 4,20": once the "x 4,20" is gone the count is a bare number.
    sm = QTY_SUFFIX.match(head + " x" if marked else head)
    if sm:
        return float(sm.group("qty")), sm.group("name").strip()
    return 1.0, head


def _name_and_qty(head: str, price: float) -> tuple[str, float]:
    """Split "2 Ottakringer 0,5l 4,20" into the name and how many.

    The number in front of the total is a unit price only if the arithmetic
    says so. It used to be dropped on sight, which ate every drink size that
    OCR read as "0,51" instead of "0,5l".
    """
    um = UNIT_PRICE_TAIL.search(head)
    if um:
        marked = bool(um.group("mark"))
        unit = _to_float(um.group("unit"))
        qty, name = _qty(head[: um.start()].strip(" \t-–—:"), marked)
        count = price / unit if unit else 0.0
        if abs(qty * unit - price) < 0.011 or marked:
            return name, qty
        if qty == 1 and 2 <= round(count) <= 20 and abs(count - round(count)) < 0.01:
            return name, float(round(count))  # "Bier 4,20 8,40", count left unprinted
    qty, name = _qty(head)
    return name, qty


def parse_lines(text: str) -> ParseResult:
    items: list[ParsedItem] = []
    stated_total: float | None = None

    for raw_line in text.splitlines():
        line = re.sub(r"[.·•_]{3,}", " ", raw_line)  # dot leaders
        # The paper's edge and its shadow turn into bars, quotes and dashes.
        line = line.replace("|", " ").strip(" \t'\"`´‘’—–_~")
        if len(line) < 4:
            continue

        m = PRICE_END.search(line)
        if not m:
            continue
        price = _to_float(m.group("price"))
        head = line[: m.start()].strip(" \t-–—:")

        if TOTAL_LINE.search(line):
            if stated_total is None or price > stated_total:
                stated_total = price
            continue
        # Below the total it is tax tables, cash given and change — never food.
        if stated_total is not None and items:
            continue
        if NOISE.search(line) or price <= 0:
            continue

        name, qty = _name_and_qty(head, price)
        name = SIZE_L.sub(r"\1l", re.sub(r"\s{2,}", " ", name)).strip(" \t-–—:,")
        # Any script's letters: the old Latin-only test threw away every line
        # of a Greek, Cyrillic or Japanese receipt.
        if len(name) < 2 or not re.search(r"[^\W\d_]{2}", name):
            continue
        if qty > 20:  # almost certainly a misread table/receipt number
            qty = 1.0

        items.append(ParsedItem(name=name, qty=qty, total=round(price, 2)))

    return ParseResult(
        items=items, stated_total=stated_total, raw_text=text, place=guess_place(text)
    )


def scan(data: bytes, lang: str = "deu+eng") -> ParseResult:
    return parse_lines(read_text(data, lang=lang))
