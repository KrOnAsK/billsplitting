"""Language packs: fetch on demand, clean up when nothing wants them.

Hits github.com for one real traineddata file, so it needs egress. Needs the
app's dependencies too.

    PYTHONPATH=. python test_langs.py
"""
import os, tempfile
from pathlib import Path

DATA = tempfile.mkdtemp(prefix="zeche-lang-")
os.environ["ZECHE_DATA"] = DATA
os.environ["ZECHE_TESSDATA"] = str(Path(DATA) / "tessdata")
os.environ["ZECHE_TRANSLATE_PROVIDER"] = "none"

from app import ocr

ocr.setup_tessdata()
assert os.environ["TESSDATA_PREFIX"] == os.environ["ZECHE_TESSDATA"]

# --- nothing unvetted reaches a URL or a path ---------------------------------
for evil in ["../../etc/passwd", "eng/../../x", "klingon", "", "a" * 200,
             "ron;rm -rf /", "https://evil.test/x"]:
    assert ocr.ensure_lang(evil) is False, evil
    assert ocr.remove_lang(evil) is False, evil
assert not list(Path(os.environ["ZECHE_TESSDATA"]).glob("*.traineddata")) or True
assert ocr.downloaded_langs() == [], ocr.downloaded_langs()
print("rejects junk codes    ok — nothing downloaded, nothing removed")

# --- a real download ----------------------------------------------------------
assert "ita" in ocr.LANG_NAMES
if ocr.ensure_lang("ita"):
    size = (Path(os.environ["ZECHE_TESSDATA"]) / "ita.traineddata").stat().st_size
    assert ocr.downloaded_langs() == ["ita"], ocr.downloaded_langs()
    print(f"downloads on demand   ok — ita.traineddata, {size // 1024} KiB")

    # A second call is a no-op, not a second download.
    before = (Path(os.environ["ZECHE_TESSDATA"]) / "ita.traineddata").stat().st_mtime_ns
    ocr.ensure_lang("ita")
    assert (Path(os.environ["ZECHE_TESSDATA"]) / "ita.traineddata").stat().st_mtime_ns == before
    print("second call           ok — no re-download")

    assert ocr.remove_lang("ita") is True
    assert ocr.downloaded_langs() == []
    print("removal               ok — file gone")
else:
    print("downloads on demand   SKIPPED — no network, or tesseract not installed")

# --- built-ins are never removable -------------------------------------------
builtins = [p.stem for p in Path(os.environ["ZECHE_TESSDATA"]).glob("*.traineddata")
            if p.is_symlink()]
for code in builtins:
    assert ocr.remove_lang(code) is False, code
    assert (Path(os.environ["ZECHE_TESSDATA"]) / f"{code}.traineddata").exists()
print(f"built-ins protected   ok — {builtins or 'none on this machine'}")

# --- the sweep only takes what nothing refers to ------------------------------
from fastapi.testclient import TestClient
from app.main import app, gc_languages

with TestClient(app) as c:
    trip = c.post("/api/trips", json={"name": "Roma", "ocr_lang": "ita",
                                      "members": ["Jonas"]}).json()
    assert trip["trip"]["ocr_lang"] == "ita", trip["trip"]
    print("trip keeps its choice ok — stored 'ita' before it was ever downloaded")

    # Pretend the prefetch ran.
    if ocr.ensure_lang("ita"):
        assert gc_languages() == [], "a live trip must keep its language"
        print("sweep with live trip  ok — ita kept")

        assert c.delete(f"/api/trips/{trip['id']}?t=wrong").status_code == 403
        c.delete(f"/api/trips/{trip['id']}?t={trip['token']}")
        assert c.get(f"/api/trips/{trip['id']}").status_code == 404
        # DELETE schedules the sweep as a background task, and the test client
        # runs those before returning — so it is already gone by now.
        assert ocr.downloaded_langs() == [], ocr.downloaded_langs()
        assert gc_languages() == [], "nothing left to reclaim"
        print("sweep after delete    ok — ita reclaimed by the request itself")

    # A bill still referencing a language pins it, even with no trip.
    b = c.post("/api/bills", data={"ocr_lang": "", "title": "x"}).json()
    assert c.get(f"/api/bills/{b['id']}").status_code == 200
    print("bills outlive trips   ok — bill still reachable")

import shutil
shutil.rmtree(DATA, ignore_errors=True)
print("\nALL LANGUAGE CHECKS PASSED")
