"""Translate Pica share numbers to API comic IDs; keep an unambiguous numeric fallback."""
import re
import sqlite3
from contextlib import closing
from pathlib import Path

import requests


CID = re.compile(r"[0-9a-f]{24}", re.I)
INDEX = Path("data/pica_ids.db")
CATALOG = Path(__file__).with_name("share_numbers.sqlite3")
SHARE_URL = "https://recommend.go2778.com/pic/share/get/"


def open_index():
    INDEX.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(INDEX)
    db.execute("CREATE TABLE IF NOT EXISTS ids (cid TEXT PRIMARY KEY, number INTEGER UNIQUE)")
    db.execute("ATTACH DATABASE ? AS catalog", (str(CATALOG),))
    return db


def decimal_id(cid):
    return str(int(cid, 16)).zfill(29)


def number_for(cid):
    with closing(open_index()) as db:
        row = db.execute("SELECT number FROM catalog.ids WHERE cid=? UNION ALL SELECT number FROM main.ids WHERE cid=? LIMIT 1", (cid, cid)).fetchone()
    return str(row[0]) if row else decimal_id(cid)


def resolve_number(value, online=True):
    if not re.fullmatch(r"[0-9]+", value):
        return None
    if len(value) == 29:
        n = int(value)
        return f"{n:024x}" if n < 2**96 else None
    if len(value) > 18 or int(value) == 0:
        return None
    n = int(value)
    with closing(open_index()) as db:
        row = db.execute("SELECT cid FROM catalog.ids WHERE number=? UNION ALL SELECT cid FROM main.ids WHERE number=? LIMIT 1", (n, n)).fetchone()
        if row:
            return row[0]
        if online:
            response = requests.get(SHARE_URL, params={"shareId": n}, timeout=5)
            if response.status_code == 404:
                return None
            response.raise_for_status()
            cid = response.json().get("cid")
            if isinstance(cid, str) and CID.fullmatch(cid):
                with db:
                    db.execute("INSERT OR IGNORE INTO ids VALUES(?,?)", (cid.lower(), n))
                return cid.lower()
    return None


def stored_pdf(root, cid):
    for name in dict.fromkeys((number_for(cid), decimal_id(cid), cid)):
        path = root / f"{name}.pdf"
        if path.is_file():
            return path
    return None
