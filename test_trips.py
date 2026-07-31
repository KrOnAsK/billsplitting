"""End-to-end check of trips against a real, temporary database.

Needs the app's dependencies (unlike test_ocr.py, which needs nothing):

    pip install -r requirements.txt
    PYTHONPATH=. python test_trips.py
"""
import os, shutil, sqlite3, tempfile

DATA = tempfile.mkdtemp(prefix="zeche-test-")
os.environ["ZECHE_DATA"] = DATA
os.environ["ZECHE_TRANSLATE_PROVIDER"] = "none"

# --- migration first: an OLD bills table must gain trip_id on init() ---------
old = sqlite3.connect(os.path.join(DATA, "zeche.db"))
# Exactly the shape the live database has today: everything except the two
# columns this change adds.
old.executescript("""
CREATE TABLE bills (id TEXT PRIMARY KEY, admin_token TEXT NOT NULL,
  title TEXT NOT NULL DEFAULT '', paid_by TEXT NOT NULL DEFAULT '',
  currency TEXT NOT NULL DEFAULT '', tip_amount REAL NOT NULL DEFAULT 0,
  tip_mode TEXT NOT NULL DEFAULT 'equal', unclaimed_mode TEXT NOT NULL DEFAULT 'equal',
  stated_total REAL, tricount_key TEXT NOT NULL DEFAULT '', tricount_tx TEXT,
  translate_to TEXT NOT NULL DEFAULT '', image_name TEXT,
  raw_text TEXT NOT NULL DEFAULT '', locked INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL);
INSERT INTO bills (id, admin_token, created_at) VALUES ('legacy1','tok','2026-01-01T00:00:00+00:00');
""")
old.commit(); old.close()

from fastapi.testclient import TestClient
from app.main import app

with TestClient(app) as c:
    cols = {r["name"] for r in __import__("app.db", fromlist=["db"])._conn.execute("PRAGMA table_info(bills)")}
    assert "trip_id" in cols and "ocr_lang" in cols, cols
    assert c.get("/api/bills/legacy1").status_code == 200, "old bill must survive migration"
    print("migration            ok — trip_id added, legacy bill still readable")

    # --- create a trip ------------------------------------------------------
    r = c.post("/api/trips", json={
        "name": "Romania, July", "currency": "RON", "ocr_lang": "",
        "translate_to": "en", "paid_by": "Jonas", "tricount_key": "tABC",
        "members": ["Jonas", "Andreea", "  ", "Mihai"],
    })
    assert r.status_code == 200, r.text
    trip = r.json()
    tid, ttok = trip["id"], trip["token"]
    names = [m["name"] for m in trip["members"]]
    assert names == ["Jonas", "Andreea", "Mihai"], names          # blank dropped
    assert len({m["color"] for m in trip["members"]}) == 3, "each person a colour"
    print("create trip          ok —", names)

    assert "admin_token" not in c.get(f"/api/trips/{tid}").json()["trip"], "token must not leak"
    print("read trip            ok — admin_token withheld")

    # --- edit: add one, drop one, keep colours ------------------------------
    before = {m["name"]: m["color"] for m in trip["members"]}
    r = c.put(f"/api/trips/{tid}?t={ttok}", json={
        "name": "Romania, July", "currency": "RON", "translate_to": "en",
        "paid_by": "Jonas", "tricount_key": "tABC",
        "members": ["Jonas", "Andreea", "Ioana"],
    })
    after = {m["name"]: m["color"] for m in r.json()["members"]}
    assert set(after) == {"Jonas", "Andreea", "Ioana"}, after
    assert after["Jonas"] == before["Jonas"], "colour must survive an edit"
    assert c.put(f"/api/trips/{tid}?t=wrong", json={"members": []}).status_code == 403
    print("edit trip            ok — colours kept, wrong token refused")

    # --- a bill on the trip gets everyone already on it ---------------------
    r = c.post("/api/bills", data={"trip_id": tid, "title": "Valahia", "currency": "RON"})
    assert r.status_code == 200, r.text
    bid = r.json()["id"]
    st = c.get(f"/api/bills/{bid}").json()
    people = [p["name"] for p in st["people"]]
    assert people == ["Jonas", "Andreea", "Ioana"], people
    assert st["bill"]["trip_id"] == tid
    assert st["bill"]["tricount_key"] == "tABC", "trip's tricount carries over"
    print("bill from trip       ok — people preloaded:", people)

    # --- claiming works against the preloaded people ------------------------
    c.put(f"/api/bills/{bid}?t={r.json()['token']}", json={
        "items": [{"name": "Mititei", "qty": 1, "total": 45.0}]})
    st = c.get(f"/api/bills/{bid}").json()
    item, jonas = st["items"][0]["id"], st["people"][0]["id"]
    st = c.post(f"/api/bills/{bid}/claims",
                json={"person_id": jonas, "item_id": item, "shares": 1}).json()
    owed = {r0["name"]: r0["owes"] for r0 in st["totals"]["rows"]}
    assert owed["Jonas"] == 45.0, owed
    print("claim                ok — Jonas owes", owed["Jonas"])

    # --- a bad trip id must not lose the bill -------------------------------
    r = c.post("/api/bills", data={"trip_id": "nope123", "title": "Orphan"})
    assert r.status_code == 200 and c.get(f"/api/bills/{r.json()['id']}").json()["bill"]["trip_id"] is None
    print("stale trip id        ok — bill still created, unattached")

    bills = c.get(f"/api/trips/{tid}/bills").json()["bills"]
    assert [b["title"] for b in bills] == ["Valahia"], bills
    print("trip bill list       ok —", [b["title"] for b in bills])

shutil.rmtree(DATA, ignore_errors=True)
print("\nALL TRIP CHECKS PASSED")
