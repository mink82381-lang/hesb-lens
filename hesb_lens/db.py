"""Local storage. One SQLite file plus one folder per document."""
import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from .evidence import MISSING, REVIEW, VERIFIED, key
from .pipeline import LABELS, normalise, similar_name
from .proof import KEY_FIELDS, needs_person, stops
from .strict import shop_sign
from . import company_rules, detective, trials

CONFIRMED = "Confirmed"  # a person looked at it and accepted it
STATES = ("queued", "reading", "review", "ready", "approved", "failed")
SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE, state TEXT NOT NULL,
  doc_type TEXT NOT NULL DEFAULT 'receipt', currency TEXT NOT NULL DEFAULT 'MYR', category TEXT NOT NULL DEFAULT '',
  pages INTEGER NOT NULL DEFAULT 0, used_ai INTEGER NOT NULL DEFAULT 0, notes TEXT NOT NULL DEFAULT '[]',
  error TEXT NOT NULL DEFAULT '', step TEXT NOT NULL DEFAULT '', seconds REAL,
  added_at TEXT NOT NULL, read_at TEXT, approved_at TEXT);
CREATE TABLE IF NOT EXISTS fields (
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, name TEXT NOT NULL,
  value TEXT NOT NULL, proposed TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL,
  source TEXT NOT NULL, lines TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (document_id, name));
CREATE TABLE IF NOT EXISTS items (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  position INTEGER NOT NULL, description TEXT NOT NULL, quantity TEXT NOT NULL, unit_price TEXT NOT NULL,
  amount TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL, lines TEXT NOT NULL DEFAULT '[]');
CREATE TABLE IF NOT EXISTS corrections (
  id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
  what TEXT NOT NULL, before TEXT NOT NULL, after TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sellers (
  printed_key TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS folders (
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE COLLATE NOCASE, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS documents_state ON documents(state);
CREATE INDEX IF NOT EXISTS items_document ON items(document_id);
"""

# Added in 7.1. An older database gets these columns when it is opened; nothing in it is changed.
ADDED = {"items": {"english": "TEXT NOT NULL DEFAULT ''", "grp": "TEXT NOT NULL DEFAULT ''"},
         "documents": {"explained": "INTEGER NOT NULL DEFAULT 0",      # 0 waiting, 1 done, -1 the AI left something out
                       "prints": "TEXT NOT NULL DEFAULT ''",           # what identifies the paper, see detective.py (7.15)
                       "folder_id": "INTEGER NOT NULL DEFAULT 0",      # 0: in no folder (7.14)
                       "again": "INTEGER NOT NULL DEFAULT 0",          # 1 while the second look of the AI is waiting (7.4)
                       "category_by": "TEXT NOT NULL DEFAULT ''",      # "ai" while it is only a suggestion
                       "shop": "TEXT NOT NULL DEFAULT ''",             # the name on the shop sign, when it differs from the seller (7.8)
                       "shop_by": "TEXT NOT NULL DEFAULT ''"}}
NO_FOLDER = 0
READ = "('review','ready','approved')"


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _in_folder(folder: int | None, table: str = "") -> tuple[str, list]:
    """SQL for one folder. None means all folders, 0 the documents that are in no folder."""
    return ("", []) if folder is None else (f" AND {table}folder_id=?", [folder])


class Store:
    def __init__(self, folder: Path):
        self.folder = folder
        self.files = folder / "documents"
        self.files.mkdir(parents=True, exist_ok=True)
        self.path = folder / "hesb-lens.db"
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA + trials.SCHEMA + detective.SCHEMA + company_rules.SCHEMA)
            for table, columns in ADDED.items():
                have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in have:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            c.execute("UPDATE documents SET state='queued', step='' WHERE state='reading'")  # after a crash
            for r in c.execute("SELECT id, doc_type FROM documents WHERE state='review' AND again=0").fetchall():  # read by an older version, with stricter rules
                if not any(self._stops(c, r["id"], r["doc_type"])):
                    c.execute("UPDATE documents SET state='ready' WHERE id=?", (r["id"],))

    @contextmanager
    def connect(self):
        c = sqlite3.connect(self.path, timeout=30)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA foreign_keys=ON")
        try:
            with c:
                yield c
        finally:
            c.close()

    def dir(self, doc_id: int) -> Path:
        return self.files / str(int(doc_id))

    # --- adding and reading -------------------------------------------------
    def add(self, name: str, sha256: str, data: bytes, folder_id: int = NO_FOLDER) -> int | None:
        """Returns the new id, or None when the same file is already here."""
        with self.connect() as c:
            if c.execute("SELECT 1 FROM documents WHERE sha256=?", (sha256,)).fetchone():
                return None
            doc_id = c.execute("INSERT INTO documents(name, sha256, state, added_at, folder_id) VALUES(?,?,'queued',?,COALESCE((SELECT id FROM folders WHERE id=?),0))",
                               (name[:200], sha256, now(), folder_id)).lastrowid
            trials.joined(c, doc_id)
            folder = self.dir(doc_id)
            if folder.exists():  # left over from a deleted document whose id is used again
                shutil.rmtree(folder)
            folder.mkdir(parents=True)
            (folder / "original").write_bytes(data)
        return doc_id

    def id_of(self, sha256: str) -> int | None:
        """The document that already holds this file."""
        with self.connect() as c:
            row = c.execute("SELECT id FROM documents WHERE sha256=?", (sha256,)).fetchone()
        return row["id"] if row else None

    # --- folders ------------------------------------------------------------
    def folders(self) -> list[dict]:
        with self.connect() as c:
            return [dict(r) for r in c.execute(
                """SELECT f.id, f.name, COUNT(d.id) documents, COALESCE(SUM(d.state='review'),0) review, COALESCE(SUM(d.state='ready'),0) ready,
                   COALESCE(SUM(d.state='approved'),0) approved FROM folders f LEFT JOIN documents d ON d.folder_id=f.id
                   GROUP BY f.id ORDER BY f.name COLLATE NOCASE""")]

    def save_folder(self, name: str, folder_id: int = 0) -> tuple[int, str]:
        """Make a folder, or give one a new name. Returns (its number, what went wrong)."""
        name = " ".join(name.split())[:60]
        if not name:
            return 0, "Type a name for the folder."
        if name.lower() in ("all folders", "no folder"):
            return 0, "This name is used by HESB Lens itself. Choose another one."
        try:
            with self.connect() as c:
                if folder_id:
                    return folder_id if c.execute("UPDATE folders SET name=? WHERE id=?", (name, folder_id)).rowcount else 0, ""
                return c.execute("INSERT INTO folders(name, created_at) VALUES(?,?)", (name, now())).lastrowid, ""
        except sqlite3.IntegrityError:
            return 0, f"There is already a folder called {name}."

    def delete_folder(self, folder_id: int) -> None:
        """Only the folder goes. Its documents stay, in no folder."""
        with self.connect() as c:
            c.execute("UPDATE documents SET folder_id=0 WHERE folder_id=?", (folder_id,))
            c.execute("DELETE FROM rules WHERE folder_id=?", (folder_id,))
            c.execute("DELETE FROM folders WHERE id=?", (folder_id,))

    def move(self, doc_ids: list[int], folder_id: int) -> int:
        with self.connect() as c:
            if folder_id and not c.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
                return 0
            return sum(c.execute("UPDATE documents SET folder_id=? WHERE id=?", (folder_id, i)).rowcount for i in doc_ids)

    def next_queued(self):
        with self.connect() as c:
            row = c.execute("SELECT * FROM documents WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if row and c.execute("UPDATE documents SET state='reading', step='Starting' WHERE id=? AND state='queued'",
                                 (row["id"],)).rowcount:
                return dict(row)
        return None

    def set_step(self, doc_id: int, step: str) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET step=? WHERE id=?", (step, doc_id))

    def requeue(self, doc_id: int) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET state='queued', step='', error='', approved_at=NULL, again=0 WHERE id=? AND state<>'reading'", (doc_id,))

    def release(self, doc_id: int) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET state='queued', step='' WHERE id=? AND state='reading'", (doc_id,))

    def fail(self, doc_id: int, message: str) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET state='failed', step='', error=?, read_at=? WHERE id=?", (message, now(), doc_id))

    # --- the second look of the AI, after every waiting document had its first one ---
    def peek_queued(self) -> dict | None:
        """The document that will be read next. It stays in the queue."""
        with self.connect() as c:
            row = c.execute("SELECT id, name FROM documents WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
        return dict(row) if row else None

    def next_second(self) -> dict | None:
        with self.connect() as c:
            row = c.execute("SELECT id, name, seconds FROM documents WHERE again=1 AND state='review' ORDER BY id LIMIT 1").fetchone()
        path = self.dir(row["id"]) / "first.json" if row else None
        if row and not path.exists():
            self.hold(row["id"])
            return self.next_second()
        return {**dict(row), "first": json.loads(path.read_text(encoding="utf-8"))} if row else None

    def second_waiting(self, doc_id: int = 0) -> int:
        with self.connect() as c:
            return c.execute("SELECT COUNT(*) FROM documents WHERE again=1 AND state='review'" + (" AND id=?" if doc_id else ""),
                             (doc_id,) if doc_id else ()).fetchone()[0]

    def hold(self, doc_id: int) -> None:
        """No second look: a person is working on this document, or the look failed."""
        with self.connect() as c:
            c.execute("UPDATE documents SET again=0 WHERE id=?", (doc_id,))

    def save_reading(self, doc_id: int, r: dict, second: bool = False) -> None:
        """second: the result of the second look. It is dropped when a person changed or approved the document meanwhile."""
        folder = self.dir(doc_id)
        if not folder.exists() or (second and not self.second_waiting(doc_id)):
            return  # deleted, or taken over by a person, while it was being read
        for old in folder.glob("page-*.jpg"):
            old.unlink()
        for n, image in enumerate(r["images"]):
            image.save(folder / f"page-{n}.jpg", "JPEG", quality=88)
        sizes = [list(image.size) for image in r["images"]]
        reading = {"lines": r["lines"], "sizes": sizes, "ai_calls": r["calls"], "read_at": now()}
        (folder / "reading.json").write_text(json.dumps(reading, ensure_ascii=False, indent=1), encoding="utf-8")
        if r["first"]:
            (folder / "first.json").write_text(json.dumps(r["first"], ensure_ascii=False), encoding="utf-8")
        else:
            (folder / "first.json").unlink(missing_ok=True)
        state = "review" if r["first"] or needs_person(r["fields"], r["items"], r["doc_type"]) else "ready"
        with self.connect() as c:
            if second and not c.execute("UPDATE documents SET again=0 WHERE id=? AND again=1 AND state='review'", (doc_id,)).rowcount:
                return
            c.execute("UPDATE documents SET prints=? WHERE id=?", (json.dumps(detective.prints(r["lines"])), doc_id))
            c.execute("DELETE FROM dismissed WHERE document_id=?", (doc_id,))
            c.execute("DELETE FROM fields WHERE document_id=?", (doc_id,))
            c.execute("DELETE FROM items WHERE document_id=?", (doc_id,))
            c.executemany("INSERT INTO fields VALUES(?,?,?,?,?,?,?,?)",
                          [(doc_id, k, f["value"], f["proposed"], f["status"], f["reason"], f["source"], json.dumps(f["lines"]))
                           for k, f in r["fields"].items()])
            self._put_items(c, doc_id, r["items"])
            known = c.execute("SELECT category FROM sellers WHERE printed_key=?", (key(r["fields"]["seller"]["value"]),)).fetchone()
            c.execute("UPDATE documents SET state=?, step='', error='', doc_type=?, currency=?, category=?, category_by=?, shop='', shop_by='', explained=0, again=?, pages=?, used_ai=?, "
                      "notes=?, seconds=?, read_at=? WHERE id=?",
                      (state, r["doc_type"], r["currency"], known["category"] if known else "", "seller" if known and known["category"] else "", int(bool(r["first"])), len(sizes), int(r["used_ai"]),
                       json.dumps([n for n in [*r["notes"], r["items_note"]] if n], ensure_ascii=False), r["seconds"], now(), doc_id))
            if not r["first"]:
                trials.freeze(c, doc_id)

    @staticmethod
    def _put_items(c, doc_id, items):
        c.executemany("INSERT INTO items(document_id, position, description, quantity, unit_price, amount, status, reason, lines, "
                      "english, grp) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                      [(doc_id, n, i["description"], i["quantity"], i["unit_price"], i["amount"], i["status"], i["reason"],
                        json.dumps(i.get("lines", [])), i.get("english", ""), i.get("grp", "")) for n, i in enumerate(items)])

    # --- explaining: English names, groups and a category --------------------
    def next_unexplained(self) -> dict | None:
        with self.connect() as c:
            row = c.execute(f"SELECT id, doc_type FROM documents WHERE state IN {READ} AND explained=0 AND again=0 ORDER BY id LIMIT 1").fetchone()
            if not row:
                return None
            seller = c.execute("SELECT value FROM fields WHERE document_id=? AND name='seller'", (row["id"],)).fetchone()
            items = c.execute("SELECT description, status FROM items WHERE document_id=? AND grp='' ORDER BY position", (row["id"],)).fetchall()
        seller = seller["value"] if seller else ""
        path = self.dir(row["id"]) / "reading.json"
        lines = json.loads(path.read_text(encoding="utf-8")).get("lines", []) if path.exists() else []
        return {**dict(row), "seller": seller, "shop": shop_sign(lines, seller), "names": [i["description"] for i in items],
                "unproven": [i["description"] for i in items if i["status"] == "Needs review"]}

    def unexplained(self) -> int:
        with self.connect() as c:
            return c.execute(f"SELECT COUNT(*) FROM documents WHERE state IN {READ} AND explained=0").fetchone()[0]

    def explained(self, doc_id: int) -> bool:
        with self.connect() as c:
            row = c.execute("SELECT explained FROM documents WHERE id=?", (doc_id,)).fetchone()
        return bool(row and row["explained"])

    def save_explained(self, doc: dict, found) -> None:
        """Fill in blanks only. What a person typed, and every amount, stays as it is."""
        with self.connect() as c:
            row = c.execute(f"SELECT category, category_by, shop_by FROM documents WHERE id=? AND state IN {READ} AND explained=0", (doc["id"],)).fetchone()
            if not row:
                return  # deleted, or being read again
            c.executemany("UPDATE items SET english=CASE WHEN english='' THEN ? ELSE english END, grp=? WHERE document_id=? AND description=? AND grp=''",
                          [(english, group, doc["id"], printed) for printed, (english, group) in found.items.items()])
            left = [r[0] for r in c.execute("SELECT description FROM items WHERE document_id=? AND grp=''", (doc["id"],))]
            changed = any(name and name not in doc["names"] for name in left)  # a person edited it meanwhile
            c.execute("UPDATE documents SET explained=? WHERE id=?", (0 if changed else -1 if left or found.problem else 1, doc["id"]))
            if found.category and not row["category"] and not row["category_by"]:
                c.execute("UPDATE documents SET category=?, category_by='ai' WHERE id=?", (found.category, doc["id"]))
            if doc["shop"] and not row["shop_by"]:
                c.execute("UPDATE documents SET shop=?, shop_by='page' WHERE id=?", (doc["shop"], doc["id"]))
        folder = self.dir(doc["id"])
        if folder.exists():
            (folder / "explained.json").write_text(json.dumps({"ai_calls": found.calls, "problem": found.problem, "at": now()},
                                                              ensure_ascii=False, indent=1), encoding="utf-8")

    def explain_again(self, doc_id: int) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET explained=0 WHERE id=?", (doc_id,))

    # --- the receipt detective and the company rules -------------------------
    def for_checks(self) -> list[dict]:
        """Every document that was read, with only what the checks need. Oldest first."""
        with self.connect() as c:
            for r in c.execute(f"SELECT id FROM documents WHERE state IN {READ} AND prints=''").fetchall():  # read before 7.15
                path = self.dir(r["id"]) / "reading.json"
                lines = json.loads(path.read_text(encoding="utf-8")).get("lines", []) if path.exists() else []
                c.execute("UPDATE documents SET prints=? WHERE id=?", (json.dumps(detective.prints(lines)), r["id"]))
            docs = {r["id"]: {**dict(r), "prints": json.loads(r["prints"]), "seller": "", "date": "", "total": "", "number": "", "items": []} for r in c.execute(
                f"""SELECT id, name, state, doc_type, currency, shop, added_at, folder_id, prints FROM documents WHERE state IN {READ} ORDER BY id""")}
            for r in c.execute("SELECT document_id, name, value FROM fields WHERE name IN ('seller','date','total','number')"):
                if r["document_id"] in docs:
                    docs[r["document_id"]][r["name"]] = r["value"]
            for r in c.execute("SELECT document_id, description, english, grp FROM items ORDER BY document_id, position"):
                if r["document_id"] in docs:
                    docs[r["document_id"]]["items"].append(dict(r))
        return list(docs.values())

    def warnings(self, currency: str = "MYR") -> list[tuple[dict, list]]:
        """[(document, its warnings)] for every document with a warning that nobody has marked as fine. Newest first."""
        docs, found = self.for_checks(), {}
        for part in (detective.copies(docs), detective.odd(docs), company_rules.check(self.rules(), docs, currency)):
            for doc_id, some in part.items():
                found.setdefault(doc_id, []).extend(some)
        with self.connect() as c:
            fine = {(r["document_id"], r["warning"]) for r in c.execute("SELECT document_id, warning FROM dismissed")}
        left = [(d, [w for w in found.get(d["id"], []) if (d["id"], w.key) not in fine]) for d in reversed(docs)]
        return [(d, some) for d, some in left if some]

    def dismiss(self, doc_id: int, warning: str) -> None:
        with self.connect() as c:
            if c.execute("SELECT 1 FROM documents WHERE id=?", (doc_id,)).fetchone():
                c.execute("INSERT OR IGNORE INTO dismissed VALUES(?,?,?)", (doc_id, warning[:60], now()))

    def rules(self) -> list[dict]:
        with self.connect() as c:
            return [dict(r) for r in c.execute("SELECT r.*, COALESCE(f.name,'') folder FROM rules r LEFT JOIN folders f ON f.id=r.folder_id ORDER BY f.name IS NOT NULL, f.name COLLATE NOCASE, r.id")]

    def add_rule(self, folder_id: int, kind: str, value: str) -> str:
        """Returns what is wrong, or "" when the rule was stored."""
        value, problem = company_rules.clean(kind, value)
        if problem:
            return problem
        with self.connect() as c:
            if folder_id > 0 and not c.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
                return "This folder was deleted."
            c.execute("INSERT OR IGNORE INTO rules(folder_id, kind, value, created_at) VALUES(?,?,?,?)", (max(folder_id, company_rules.EVERY), kind, value, now()))
        return ""

    def delete_rule(self, rule_id: int) -> None:
        with self.connect() as c:
            c.execute("DELETE FROM rules WHERE id=?", (rule_id,))
            c.execute("DELETE FROM dismissed WHERE warning=?", (f"rule-{rule_id}",))

    # --- looking things up --------------------------------------------------
    def counts(self, folder: int | None = None) -> dict:
        only, args = _in_folder(folder)
        with self.connect() as c:
            found = dict(c.execute(f"SELECT state, COUNT(*) FROM documents WHERE 1=1{only} GROUP BY state", args).fetchall())
        return {s: found.get(s, 0) for s in STATES}

    def item_count(self, folder: int | None = None) -> int:
        only, args = _in_folder(folder, "d.")
        with self.connect() as c:
            return c.execute(f"SELECT COUNT(*) FROM items i JOIN documents d ON d.id=i.document_id WHERE 1=1{only}", args).fetchone()[0]

    def reading_now(self):
        with self.connect() as c:
            row = c.execute("SELECT id, name, step FROM documents WHERE state='reading'").fetchone()
        return dict(row) if row else None

    def documents(self, state: str = "", text: str = "", limit: int = 100, offset: int = 0, folder: int | None = None) -> tuple[list[dict], int]:
        only, args = _in_folder(folder, "d.")
        where = ["1=1" + only]
        if state in STATES:
            where.append("d.state=?")
            args.append(state)
        if text:
            safe = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            where.append("(d.name LIKE ? ESCAPE '\\' OR d.category LIKE ? ESCAPE '\\' OR d.shop LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM fields f WHERE "
                         "f.document_id=d.id AND f.value LIKE ? ESCAPE '\\') OR EXISTS (SELECT 1 FROM items i WHERE "
                         "i.document_id=d.id AND (i.description LIKE ? ESCAPE '\\' OR i.english LIKE ? ESCAPE '\\')))")
            args += [f"%{safe}%"] * 6
        clause = " AND ".join(where)
        with self.connect() as c:
            total = c.execute(f"SELECT COUNT(*) FROM documents d WHERE {clause}", args).fetchone()[0]
            rows = [dict(r) for r in c.execute(
                f"""SELECT d.*, COALESCE((SELECT name FROM folders WHERE id=d.folder_id),'') folder, (SELECT value FROM fields WHERE document_id=d.id AND name='seller') seller,
                    (SELECT value FROM fields WHERE document_id=d.id AND name='date') date,
                    (SELECT value FROM fields WHERE document_id=d.id AND name='total') total
                    FROM documents d WHERE {clause} ORDER BY d.id DESC LIMIT ? OFFSET ?""", [*args, limit, offset])]
            for r in rows:
                r["doubtful"] = sum(map(len, self._stops(c, r["id"], r["doc_type"]))) if r["state"] == "review" else 0
        return rows, total

    def document(self, doc_id: int) -> dict | None:
        with self.connect() as c:
            row = c.execute("SELECT d.*, COALESCE((SELECT name FROM folders WHERE id=d.folder_id),'') folder FROM documents d WHERE id=?", (doc_id,)).fetchone()
            if not row:
                return None
            doc = dict(row)
            doc["notes"] = json.loads(doc["notes"])
            stored = {f["name"]: dict(f) for f in c.execute("SELECT * FROM fields WHERE document_id=?", (doc_id,))}
            doc["fields"] = {k: {**stored[k], "lines": json.loads(stored[k]["lines"])} for k in LABELS if k in stored}
            doc["items"] = [{**dict(i), "lines": json.loads(i["lines"])}
                            for i in c.execute("SELECT * FROM items WHERE document_id=? ORDER BY position", (doc_id,))]
            doc["corrections"] = [dict(x) for x in c.execute("SELECT * FROM corrections WHERE document_id=? ORDER BY id DESC", (doc_id,))]
            doc["stops"] = stops(doc["fields"], doc["items"], doc["doc_type"])
            doc["same"] = self._same(c, doc)
        path = self.dir(doc_id) / "reading.json"
        doc["reading"] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"lines": [], "sizes": [], "ai_calls": []}
        return doc

    @staticmethod
    def _same(c, doc) -> list[dict]:
        """Other documents with the same seller, date and total, or the same seller and receipt number: maybe photographed twice."""
        value = lambda k: doc["fields"].get(k, {}).get("value", "")
        values, number, out = [value(k) for k in KEY_FIELDS], value("number"), []
        if value("seller") and len(number) >= 4:
            out = [{**dict(r), "why": "seller and receipt number"} for r in c.execute(
                """SELECT d.id, d.name FROM documents d WHERE d.id<>? AND
                   EXISTS(SELECT 1 FROM fields WHERE document_id=d.id AND name='seller' AND value=? COLLATE NOCASE) AND
                   EXISTS(SELECT 1 FROM fields WHERE document_id=d.id AND name='number' AND value=? COLLATE NOCASE) LIMIT 5""",
                (doc["id"], value("seller"), number))]
        if not all(values):
            return out
        known = {r["id"] for r in out}
        return out + [{**dict(r), "why": "seller, date and total"} for r in c.execute(
            """SELECT d.id, d.name FROM documents d WHERE d.id<>? AND
               EXISTS(SELECT 1 FROM fields WHERE document_id=d.id AND name='seller' AND value=? COLLATE NOCASE) AND
               EXISTS(SELECT 1 FROM fields WHERE document_id=d.id AND name='date' AND value=?) AND
               EXISTS(SELECT 1 FROM fields WHERE document_id=d.id AND name='total' AND value=?) LIMIT 5""", (doc["id"], *values)) if r["id"] not in known]

    def neighbour(self, doc_id: int, folder: int | None = None) -> int | None:
        """The next document that is waiting for a person."""
        only, args = _in_folder(folder)
        with self.connect() as c:
            row = c.execute(f"SELECT id FROM documents WHERE state IN ('review','ready') AND id<>?{only} ORDER BY (state='ready'), (id<?), id LIMIT 1",
                            (doc_id, *args, doc_id)).fetchone()
        return row["id"] if row else None

    # --- what a person does -------------------------------------------------
    def save_person(self, doc_id: int, values: dict, items: list[dict], doc_type: str, currency: str,
                    category: str, approve: bool, day_first: bool, shop: str | None = None) -> None:
        """Store a person's edits. Every change is kept in the corrections list."""
        with self.connect() as c:
            doc = c.execute("SELECT * FROM documents WHERE id=?", (doc_id,)).fetchone()
            if not doc or doc["state"] in ("queued", "reading"):
                return
            trials.freeze(c, doc_id)
            log = []
            stored = {f["name"]: f for f in c.execute("SELECT * FROM fields WHERE document_id=?", (doc_id,))}
            for name in LABELS:
                if name not in values:
                    continue
                value = normalise(name, values[name].strip()[:500], day_first)
                old = stored.get(name)
                if old is None:
                    if value:
                        c.execute("INSERT INTO fields VALUES(?,?,?,?,?,?,?,?)", (doc_id, name, value, "", CONFIRMED, "Typed in by you.", "person", "[]"))
                        log.append((LABELS[name], "", value))
                elif value != old["value"]:
                    c.execute("UPDATE fields SET value=?, status=?, reason=?, source='person', lines='[]' WHERE document_id=? AND name=?",
                              (value, CONFIRMED if value else MISSING, "Corrected by you." if value else "Cleared by you.", doc_id, name))
                    log.append((LABELS[name], old["value"], value))
                    if name == "seller":
                        self._remember(c, old["proposed"], value)
            old_items = c.execute("SELECT * FROM items WHERE document_id=? ORDER BY position", (doc_id,)).fetchall()
            by_id = {str(i["id"]): i for i in old_items}
            kept, explain = [], False
            for item in items:
                new = {"description": item.get("description", "").strip()[:300], "quantity": item.get("quantity", "").strip()[:30],
                       "unit_price": normalise("total", item.get("unit_price", ""), True)[:30],
                       "amount": normalise("total", item.get("amount", ""), True)[:30]}
                if not any(new.values()):
                    continue
                old = by_id.pop(item.get("id", ""), None)
                extra = {"english": item.get("english", old["english"] if old else "").strip()[:300],
                         "grp": item.get("group", old["grp"] if old else "").strip()[:60]}
                if old and new["description"] != old["description"] and extra == {k: old[k] for k in extra}:
                    extra = {"english": "", "grp": ""}  # another item now: explain it again
                    explain = True
                elif not old and not extra["grp"]:
                    explain = True
                log += [(label, old[k], extra[k]) for k, label in (("english", "English name"), ("grp", "Item group"))
                        if old and extra[k] != old[k] and (extra[k] or not explain)]
                if old and all(old[k] == v for k, v in new.items()):
                    kept.append({**dict(old), **extra, "lines": json.loads(old["lines"])})
                    continue
                kept.append({**new, **extra, "status": CONFIRMED, "reason": "Corrected by you." if old else "Added by you.", "lines": []})
                log.append(("Item", self._item_text(old) if old else "", self._item_text(new)))
            log += [("Item", self._item_text(i), "") for i in by_id.values()]
            c.execute("DELETE FROM items WHERE document_id=?", (doc_id,))
            self._put_items(c, doc_id, kept)
            for label, before, after in (("Type", doc["doc_type"], doc_type), ("Currency", doc["currency"], currency),
                                         ("Category", doc["category"], category),
                                         ("Shop name", doc["shop"], doc["shop"] if shop is None else shop)):
                if before != after:
                    log.append((label, before, after))
            c.execute("UPDATE documents SET doc_type=?, currency=?, category=?, category_by=?, explained=?, again=0 WHERE id=?",
                      (doc_type, currency, category, "you" if category != doc["category"] else doc["category_by"],
                       0 if explain else doc["explained"], doc_id))
            if shop is not None and shop != doc["shop"]:
                c.execute("UPDATE documents SET shop=?, shop_by='you' WHERE id=?", (shop, doc_id))
            c.executemany("INSERT INTO corrections(document_id, what, before, after, at) VALUES(?,?,?,?,?)",
                          [(doc_id, *entry, now()) for entry in log])
            if approve:
                self._approve(c, doc_id)
            else:
                state = "review" if any(self._stops(c, doc_id, doc_type)) else "ready"
                c.execute("UPDATE documents SET state=?, approved_at=NULL, error='' WHERE id=?", (state, doc_id))

    @staticmethod
    def _stops(c, doc_id: int, doc_type: str) -> tuple[set, set]:
        """What still needs a person, from what is stored."""
        return stops({r["name"]: dict(r) for r in c.execute("SELECT * FROM fields WHERE document_id=?", (doc_id,))},
                     [dict(r) for r in c.execute("SELECT * FROM items WHERE document_id=? ORDER BY position", (doc_id,))], doc_type)

    @staticmethod
    def _item_text(item) -> str:
        return " | ".join(str(item[k]) for k in ("description", "quantity", "unit_price", "amount"))

    @staticmethod
    def _approve(c, doc_id: int, looked: bool = True) -> None:
        """looked: a person had this document open. Approved in one go, its small doubts keep their mark."""
        trials.freeze(c, doc_id)
        for table in ("fields", "items") if looked else ():
            c.execute(f"UPDATE {table} SET status=?, reason='Accepted by you.' WHERE document_id=? AND status=?", (CONFIRMED, doc_id, REVIEW))
        c.execute("UPDATE documents SET state='approved', approved_at=?, error='' WHERE id=?", (now(), doc_id))
        row = c.execute("SELECT f.value, d.category, d.category_by FROM fields f JOIN documents d ON d.id=f.document_id "
                        "WHERE d.id=? AND f.name='seller'", (doc_id,)).fetchone()
        if row and key(row["value"]) and row["category"] and row["category_by"] != "ai":  # learn only what a person chose
            c.execute("INSERT INTO sellers VALUES(?,?,?) ON CONFLICT(printed_key) DO UPDATE SET category=excluded.category",
                      (key(row["value"]), row["value"], row["category"]))

    def approve_ready(self, folder: int | None = None) -> int:
        """Approve every document that needs no person."""
        only, args = _in_folder(folder)
        with self.connect() as c:
            ids = [r["id"] for r in c.execute(f"SELECT id FROM documents WHERE state='ready'{only}", args)]
            for doc_id in ids:
                self._approve(c, doc_id, looked=False)
        return len(ids)

    @staticmethod
    def _remember(c, printed: str, name: str) -> None:
        """Learn a better spelling of a seller. A completely different name is not learned:
        it usually means the wrong line was read, and would spoil other documents."""
        if printed and name and key(printed) != key(name) and similar_name(printed, name):
            c.execute("INSERT INTO sellers(printed_key, name) VALUES(?,?) ON CONFLICT(printed_key) DO UPDATE SET name=excluded.name",
                      (key(printed), name))

    def alias(self, printed: str) -> str | None:
        with self.connect() as c:
            row = c.execute("SELECT name FROM sellers WHERE printed_key=?", (key(printed),)).fetchone()
        return row["name"] if row else None

    def delete(self, doc_id: int) -> None:
        with self.connect() as c:
            if c.execute("DELETE FROM documents WHERE id=? AND state<>'reading'", (doc_id,)).rowcount:
                trials.forget(c, doc_id)
                shutil.rmtree(self.dir(doc_id), ignore_errors=True)
