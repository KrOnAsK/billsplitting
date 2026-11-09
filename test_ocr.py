"""Parser check — run with `python test_ocr.py`. No pytest, no tesseract needed."""
from app.ocr import lang_label, parse_lines, resolve_lang

ROMANIAN = """Restaurant Valahia
Nota de plata
Cuptor3                    Andreea
Data 10.07.2026            Ora 19:03
Cant  Denumire            Pret Valoare
4   APA MIN/PLATA 0.5l   X  8.50 34.00
1   BUCUR LA HALBA       X 15.50 15.50
2   GAMA PEPSI 0.33l     X 11.50 23.00
5   MITITEI              X  9.00 45.00
1   SUPA GULAS HRIBI 300gr X 22.00 22.00
Total                        583.50
(Baza) TVA 11                457.66
TVA 11                        50.34
Sugestie bacsis restaurant
50Lei Bacsis =            642.00Lei
"""

AUSTRIAN = """Gasthaus Zum Ochsen
Tisch 4                 Kellner: Eva
2 Ottakringer 0,5l      4,20    8,40 A
1 Wiener Schnitzel             18,90 A
Summe                          27,30
MwSt 10%                        2,48
"""


def check(text, want_items, want_total, want_place):
    r = parse_lines(text)
    got = [(i.name, i.qty, i.total) for i in r.items]
    assert got == want_items, got
    assert r.stated_total == want_total, r.stated_total
    assert r.place == want_place, r.place


check(
    ROMANIAN,
    [
        ("APA MIN/PLATA 0.5l", 4.0, 34.0),
        ("BUCUR LA HALBA", 1.0, 15.5),
        ("GAMA PEPSI 0.33l", 2.0, 23.0),
        ("MITITEI", 5.0, 45.0),
        ("SUPA GULAS HRIBI 300gr", 1.0, 22.0),
    ],
    583.50,
    "Restaurant Valahia",
)
check(
    AUSTRIAN,
    [("Ottakringer 0,5l", 2.0, 8.4), ("Wiener Schnitzel", 1.0, 18.9)],
    27.30,
    "Gasthaus Zum Ochsen",
)

# What tesseract really hands back from a phone photo: "l" read as "1", a tax
# letter read as a digit, the paper edge as bars and quotes, a lone "1" as "I".
NOISY = """| Gasthaus Zum Ochsen           |
' 2 Ottakringer 0,51            8,40 A
| I Wiener Schnitzel           18,90 A |
| 2 Espresso                    5,60 8
| Bier 2 x 4,20                 8,40
| Cola 0,331 3,50               7,00 *
| Summe                        48,30 —
| MwSt 10%                      4,39
| A 20% 12,00 2,40             14,40
| Gegeben Bar                  50,00
"""
check(
    NOISY,
    [("Ottakringer 0,5l", 2.0, 8.4), ("Wiener Schnitzel", 1.0, 18.9),
     ("Espresso", 2.0, 5.6), ("Bier", 2.0, 8.4), ("Cola 0,33l", 2.0, 7.0)],
    48.30,
    "Gasthaus Zum Ochsen",
)

# Totals in other languages are totals, not the most expensive dish; and names
# in other alphabets are names.
check(
    """Trattoria Da Enzo
2 Coperto 5,00
1 Tagliatelle al ragù 12,00
TOTALE 17,00
Contanti 20,00
Resto 3,00
""",
    [("Coperto", 2.0, 5.0), ("Tagliatelle al ragù", 1.0, 12.0)], 17.0, "Trattoria Da Enzo",
)
check(
    """Ταβέρνα Ο Νίκος
1 Χωριάτικη 8,50
2 Σουβλάκι 7,00
ΣΥΝΟΛΟ 15,50
""",
    [("Χωριάτικη", 1.0, 8.5), ("Σουβλάκι", 2.0, 7.0)], 15.5, "Ταβέρνα Ο Νίκος",
)

# Nothing unvetted reaches the tesseract command line. With no tesseract
# installed the whitelist is empty, so everything falls back — which is the
# safe direction, and what makes this assertable without tesseract.
assert resolve_lang("", "deu+eng") == "deu+eng"
assert resolve_lang("klingon", "deu+eng") == "deu+eng"
assert resolve_lang("; rm -rf /", "deu+eng") == "deu+eng"
assert resolve_lang("ron", "deu+eng") in ("ron", "deu+eng")
assert lang_label("deu+eng+ron") == "German + English + Romanian"
assert lang_label("xyz") == "xyz"

print("ocr parser OK")
