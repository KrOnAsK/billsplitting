from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

DATA_DIR = Path(os.environ.get("ZECHE_DATA", "/data"))
DB_PATH = DATA_DIR / "zeche.db"
IMAGE_DIR = DATA_DIR / "images"

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS trips (
    id           TEXT PRIMARY KEY,
    admin_token  TEXT NOT NULL,
    name         TEXT NOT NULL DEFAULT '',
    currency     TEXT NOT NULL DEFAULT '€',
    ocr_lang     TEXT NOT NULL DEFAULT '',
    translate_to TEXT NOT NULL DEFAULT '',
    tricount_key TEXT NOT NULL DEFAULT '',
    paid_by      TEXT NOT NULL DEFAULT '',
    created_at   TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trip_members (
    id         TEXT PRIMARY KEY,
    trip_id    TEXT NOT NULL REFERENCES trips(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    color      TEXT NOT NULL,
    tricount_member TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS bills (
    id              TEXT PRIMARY KEY,
    admin_token     TEXT NOT NULL,
    title           TEXT NOT NULL DEFAULT '',
    paid_by         TEXT NOT NULL DEFAULT '',
    currency        TEXT NOT NULL DEFAULT '€',
    tip_amount      REAL NOT NULL DEFAULT 0,
    tip_mode        TEXT NOT NULL DEFAULT 'equal',
    unclaimed_mode  TEXT NOT NULL DEFAULT 'equal',
    stated_total    REAL,
    tricount_key    TEXT NOT NULL DEFAULT '',
    tricount_tx     TEXT,
    translate_to    TEXT NOT NULL DEFAULT '',
    ocr_lang        TEXT NOT NULL DEFAULT '',
    trip_id         TEXT REFERENCES trips(id) ON DELETE SET NULL,
    image_name      TEXT,
    raw_text        TEXT NOT NULL DEFAULT '',
    locked          INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id       TEXT PRIMARY KEY,
    bill_id  TEXT NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    name     TEXT NOT NULL,
    name_src TEXT,
    qty      REAL NOT NULL DEFAULT 1,
    total    REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS people (
    id         TEXT PRIMARY KEY,
    bill_id    TEXT NOT NULL REFERENCES bills(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    color      TEXT NOT NULL,
    tricount_member TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claims (
    item_id   TEXT NOT NULL REFERENCES items(id) ON DELETE CASCADE,
    person_id TEXT NOT NULL REFERENCES people(id) ON DELETE CASCADE,
    shares    REAL NOT NULL DEFAULT 1,
    PRIMARY KEY (item_id, person_id)
);
CREATE INDEX IF NOT EXISTS idx_items_bill  ON items(bill_id);
CREATE INDEX IF NOT EXISTS idx_people_bill ON people(bill_id);
"""


def init() -> None:
    global _conn
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    _conn.row_factory = sqlite3.Row
    _conn.execute("PRAGMA journal_mode=WAL")
    _conn.execute("PRAGMA foreign_keys=ON")
    _conn.executescript(SCHEMA)
    _migrate()
    _conn.commit()


def _migrate() -> None:
    """Add columns that arrived after the first release."""
    assert _conn is not None
    wanted = {
        "bills": [
            ("translate_to", "TEXT NOT NULL DEFAULT ''"),
            ("tricount_key", "TEXT NOT NULL DEFAULT ''"),
            ("tricount_tx", "TEXT"),
            ("ocr_lang", "TEXT NOT NULL DEFAULT ''"),
            # No REFERENCES here: SQLite can't add a foreign key to an existing
            # table, and the column means the same thing either way.
            ("trip_id", "TEXT"),
        ],
        "items": [("name_src", "TEXT")],
        "people": [("tricount_member", "TEXT")],
    }
    for table, columns in wanted.items():
        have = {r["name"] for r in _conn.execute(f"PRAGMA table_info({table})")}
        for name, decl in columns:
            if name not in have:
                _conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


@contextmanager
def cursor():
    assert _conn is not None, "db.init() was never called"
    with _lock:
        cur = _conn.cursor()
        try:
            yield cur
            _conn.commit()
        except Exception:
            _conn.rollback()
            raise
        finally:
            cur.close()


def rows(sql: str, params: tuple = ()) -> list[dict]:
    with cursor() as cur:
        return [dict(r) for r in cur.execute(sql, params).fetchall()]


def one(sql: str, params: tuple = ()) -> dict | None:
    r = rows(sql, params)
    return r[0] if r else None
