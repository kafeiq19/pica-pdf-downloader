import json
import sqlite3
from contextlib import closing
from pathlib import Path
from urllib.parse import urlencode

from util import comic_download_path
from pica_ids import CID, number_for, resolve_number, stored_pdf


ROOT = Path("comics_pdf")
DB = Path("data/pdf_history.db")


def save(db, key, cid, title, paths):
    db.execute("""
        INSERT OR REPLACE INTO history (key, cid, title, completed, paths)
        VALUES (?, ?, ?, ?, ?)
    """, (key, cid, title, max(path.stat().st_mtime for path in paths),
          json.dumps([path.relative_to(ROOT).as_posix() for path in paths])))


def import_existing():
    DB.parent.mkdir(exist_ok=True)
    titles, directories = {}, {}
    crawler_db = Path("data/downloaded.db")
    if crawler_db.exists():
        with closing(sqlite3.connect(crawler_db)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='downloaded_comics'").fetchone():
                for cid, title, author in db.execute("SELECT comic_id,title,author FROM downloaded_comics WHERE title IS NOT NULL AND author IS NOT NULL"):
                    titles[cid] = title
                    relative = Path(comic_download_path({"title": title, "author": author})).relative_to("comics")
                    directories[ROOT / relative] = cid
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS history (key TEXT PRIMARY KEY, cid TEXT, title TEXT, completed REAL, paths TEXT)")
        legacy = {}
        for path in ROOT.rglob("*.pdf"):
            if path.parent != ROOT:
                legacy.setdefault(path.parent, []).append(path)
        for directory, paths in legacy.items():
            cid = directories.get(directory)
            save(db, cid or str(directory), cid, titles.get(cid, directory.name), sorted(paths))
        for path in ROOT.glob("*.pdf"):
            cid = path.stem if CID.fullmatch(path.stem) else resolve_number(path.stem, online=False)
            if cid:
                save(db, cid, cid, titles.get(cid, number_for(cid)), [stored_pdf(ROOT, cid)])


def record(cid):
    path = stored_pdf(ROOT, cid)
    with closing(sqlite3.connect("data/downloaded.db")) as crawler:
        row = crawler.execute("SELECT title FROM downloaded_comics WHERE comic_id=?", (cid,)).fetchone()
    with closing(sqlite3.connect(DB)) as db, db:
        save(db, cid, cid, (row[0] if row and row[0] else cid), [path])


def history_page(page):
    limit = 20
    with closing(sqlite3.connect(DB)) as db:
        total = db.execute("SELECT COUNT(*) FROM history").fetchone()[0]
        rows = db.execute("SELECT cid,title,completed,paths FROM history ORDER BY completed DESC,key LIMIT ? OFFSET ?",
                          (limit, (page - 1) * limit)).fetchall()
    items = []
    for cid, title, completed, raw in rows:
        number = number_for(cid) if cid and CID.fullmatch(cid) else None
        paths = json.loads(raw)
        files = []
        for i, name in enumerate(paths, 1):
            if (ROOT / name).is_file():
                label = Path(name).name
                if number:
                    label = f"{number}.pdf" if len(paths) == 1 else f"{number}-{i}.pdf"
                files.append({"name": label, "url": "/pdf?" + urlencode({"file": name, "as": label})})
        items.append({"id": number, "title": number if title == cid else title, "completed": completed, "files": files})
    return {"items": items, "page": page, "pages": (total + limit - 1) // limit, "total": total}
