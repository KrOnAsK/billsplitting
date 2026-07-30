"""Receipt OCR: image -> line items.

Tesseract does the reading, everything below does the interpreting. Tuned for
Austrian/German restaurant receipts (comma decimals, tax-class letters after
the price, "2 Stk" quantity prefixes) but falls back fine on English ones.
"""
from __future__ import annotations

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
        mwst | ust | steuer | netto | brutto | tax | vat |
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
    for psm in (6, 4):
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

    def to_dict(self):
        return {
            "items": [asdict(i) for i in self.items],
            "stated_total": self.stated_total,
            "raw_text": self.raw_text,
        }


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
        # Everything before the final price that still looks like money is a
        # unit price, so drop it from the name.
        head = PRICE_ANY.sub(" ", head).strip(" \t-–—:")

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

    return ParseResult(items=items, stated_total=stated_total, raw_text=text)


def scan(data: bytes, lang: str = "deu+eng") -> ParseResult:
    return parse_lines(read_text(data, lang=lang))
