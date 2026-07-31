"""Receipt OCR: image -> line items.

Tesseract does the reading, everything below does the interpreting. Tuned for
Austrian/German restaurant receipts (comma decimals, tax-class letters after
the price, "2 Stk" quantity prefixes) but falls back fine on English ones.
"""
from __future__ import annotations

import functools
import io
import re
from dataclasses import dataclass, asdict

from PIL import Image, ImageOps, ImageFilter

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
PRICE_END = re.compile(
    r"(?P<price>-?\d{1,4}[.,]\d{2})\s*(?:€|EUR|CHF|\$)?\s*(?P<tax>[A-Z]{1,2})?\s*$"
)
PRICE_ANY = re.compile(r"-?\d{1,4}[.,]\d{2}")

# The unit-price column that sits between the name and the line total:
# "4 APA MIN/PLATA 0.5l X 8.50 | 34.00". Anchored at the end so sizes printed
# inside the name ("0.33l", "300gr") survive.
UNIT_PRICE_TAIL = re.compile(
    r"\s*(?:[xX*@]\s*)?-?\d{1,4}[.,]\d{2}\s*(?:€|EUR|CHF|\$|lei|ron)?\s*$", re.IGNORECASE
)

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
        vielen\s*dank | wiedersehen | öffnungszeiten | oeffnungszeiten
    )\b""",
    re.IGNORECASE | re.VERBOSE,
)

TOTAL_LINE = re.compile(
    r"\b(summe|gesamt(betrag)?|total|zu\s*zahlen|endbetrag)\b", re.IGNORECASE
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


# Tesseract uses ISO 639-2/T codes. Only the ones worth naming — anything
# installed that isn't here shows up in the picker as its raw code.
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
}


@functools.cache
def available_langs() -> list[str]:
    """Language packs actually installed in this container."""
    if pytesseract is None:
        return []
    try:
        return sorted(set(pytesseract.get_languages(config="")) - {"osd"})
    except Exception:  # tesseract missing or too old for --list-langs
        return []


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


def preprocess(data: bytes) -> Image.Image:
    """Grayscale, straighten contrast, upscale small phone crops."""
    img = Image.open(io.BytesIO(data))
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    img = ImageOps.autocontrast(img, cutoff=2)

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
    best_text, best_score = "", -1
    # 6 = one uniform block, 4 = one column, 11 = sparse text. 11 is the one
    # that copes when the receipt is only part of the frame (hand, table, etc).
    for psm in (6, 4, 11):
        try:
            text = pytesseract.image_to_string(
                img, lang=lang, config=f"--psm {psm} -c preserve_interword_spaces=1"
            )
        except pytesseract.TesseractError:
            continue
        score = len(parse_lines(text).items)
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


def parse_lines(text: str) -> ParseResult:
    items: list[ParsedItem] = []
    stated_total: float | None = None

    for raw_line in text.splitlines():
        line = re.sub(r"[.·•_]{3,}", " ", raw_line)  # dot leaders
        line = line.replace("|", " ").strip()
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
        if NOISE.search(line) or price <= 0:
            continue

        # A line like "2 Ottakringer 4,20 8,40" carries unit price + total.
        # Drop that trailing unit price, plus the "x" some registers put in
        # front of it, so only the name is left.
        head = UNIT_PRICE_TAIL.sub("", head).strip(" \t-–—:")

        qty = 1.0
        qm = QTY_PREFIX.match(head)
        if qm:
            qty = float(qm.group("qty"))
            head = head[qm.end():].strip()
        else:
            sm = QTY_SUFFIX.match(head)
            if sm:
                qty = float(sm.group("qty"))
                head = sm.group("name").strip()

        name = re.sub(r"\s{2,}", " ", head).strip(" \t-–—:,")
        if len(name) < 2 or not re.search(r"[A-Za-zÄÖÜäöüß]{2}", name):
            continue
        if qty > 20:  # almost certainly a misread table/receipt number
            qty = 1.0

        items.append(ParsedItem(name=name, qty=qty, total=round(price, 2)))

    return ParseResult(
        items=items, stated_total=stated_total, raw_text=text, place=guess_place(text)
    )


def scan(data: bytes, lang: str = "deu+eng") -> ParseResult:
    return parse_lines(read_text(data, lang=lang))
