"""Local storage. One SQLite file plus one folder per document."""
import functools
import json
import shutil
import sqlite3
import threading
from contextlib import contextmanager
from decimal import Decimal
from pathlib import Path

from .evidence import MISSING, REVIEW, VERIFIED, key
from .pipeline import LABELS, normalise, similar_name
from .proof import KEY_FIELDS, needs_person, stops
from .strict import shop_sign
from . import __version__, company_rules, detective, energy, history, savings, trials
from .history import PERSON, PROGRAM, now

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
ADDED = {"items": {"english": "TEXT NOT NULL DEFAULT ''", "grp": "TEXT NOT NULL DEFAULT ''",
                   "doubt": "TEXT NOT NULL DEFAULT ''"},             # why the meaning of the item needs a person (7.27)
         "documents": {"explained": "INTEGER NOT NULL DEFAULT 0",      # 0 waiting, 1 done, -1 the AI left something out
                       "prints": "TEXT NOT NULL DEFAULT ''",           # what identifies the paper, see detective.py (7.15)
                       "folder_id": "INTEGER NOT NULL DEFAULT 0",      # 0: in no folder (7.14)
                       "again": "INTEGER NOT NULL DEFAULT 0",          # 1 while the second look of the AI is waiting (7.4)
                       "category_by": "TEXT NOT NULL DEFAULT ''",      # "ai" while it is only a suggestion
                       "shop": "TEXT NOT NULL DEFAULT ''",             # the name on the shop sign, when it differs from the seller (7.8)
                       "shop_by": "TEXT NOT NULL DEFAULT ''"}}
NO_FOLDER = 0
READ = "('review','ready','approved')"
TYPES = {"receipt": "Receipt", "invoice": "Invoice", "utility_bill": history.BILL}


def _in_folder(folder: int | None, table: str = "") -> tuple[str, list]:
    """SQL for one folder. None means all folders, 0 the documents that are in no folder."""
    return ("", []) if folder is None else (f" AND {table}folder_id=?", [folder])


def _writes_files(change):
    """The files of a document change together, so that a backup never copies half of a change. Taken before the database is opened."""
    @functools.wraps(change)
    def locked(self, *args, **kwargs):
        with self.files_lock:
            return change(self, *args, **kwargs)
    return locked


class Store:
    def __init__(self, folder: Path):
        self.files_lock = threading.RLock()
        self.folder = folder
        self.files = folder / "documents"
        self.files.mkdir(parents=True, exist_ok=True)
        self.path = folder / "hesb-lens.db"
        with self.connect() as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA + trials.SCHEMA + detective.SCHEMA + company_rules.SCHEMA + energy.SCHEMA + savings.SCHEMA + history.SCHEMA)
            for table, columns in ADDED.items():
                have = {r["name"] for r in c.execute(f"PRAGMA table_info({table})")}
                for name, kind in columns.items():
                    if name not in have:
                        c.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
            c.execute("UPDATE documents SET state='queued', step='' WHERE state='reading'")  # after a crash
            for r in c.execute("SELECT id, doc_type FROM documents WHERE state='review' AND again=0").fetchall():  # read by an older version, with stricter rules
                if not any(self._stops(c, r["id"], r["doc_type"])):
                    c.execute("UPDATE documents SET state='ready' WHERE id=?", (r["id"],))
            history.take_over(c, LABELS, self._item_text, TYPES)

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
    @_writes_files
    def add(self, name: str, sha256: str, data: bytes, folder_id: int = NO_FOLDER) -> int | None:
        """Returns the new id, or None when the same file is already here."""
        with self.connect() as c:
            if c.execute("SELECT 1 FROM documents WHERE sha256=?", (sha256,)).fetchone():
                return None
            doc_id = c.execute("INSERT INTO documents(name, sha256, state, added_at, folder_id) VALUES(?,?,'queued',?,COALESCE((SELECT id FROM folders WHERE id=?),0))",
                               (name[:200], sha256, now(), folder_id)).lastrowid
            trials.joined(c, doc_id)
            history.log(c, doc_id, "added", PERSON, name[:200])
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
            name = self._folder_name(c, folder_id)
            inside = [r["id"] for r in c.execute("SELECT id FROM documents WHERE folder_id=?", (folder_id,))]
            c.execute("UPDATE documents SET folder_id=0 WHERE folder_id=?", (folder_id,))
            c.execute("UPDATE history SET folder_id=0 WHERE folder_id=?", (folder_id,))  # deleted documents too: no page can open that folder any more
            for doc_id in inside:
                history.log(c, doc_id, "moved", PERSON, "The folder was deleted.", [("Folder", name, self._folder_name(c, NO_FOLDER))])
            c.execute("UPDATE measures SET folder_id=0 WHERE folder_id=?", (folder_id,))  # a person typed them, so they stay like the documents
            for table in ("rules", "production", "production_unit", "building"):
                c.execute(f"DELETE FROM {table} WHERE folder_id=?", (folder_id,))
            c.execute("DELETE FROM folders WHERE id=?", (folder_id,))

    def move(self, doc_ids: list[int], folder_id: int) -> int:
        with self.connect() as c:
            if folder_id and not c.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
                return 0
            moved = 0
            for i in dict.fromkeys(doc_ids):
                old = c.execute("SELECT folder_id FROM documents WHERE id=?", (i,)).fetchone()
                if old and old["folder_id"] != folder_id:
                    c.execute("UPDATE documents SET folder_id=? WHERE id=?", (folder_id, i))
                    history.log(c, i, "moved", PERSON, "", [("Folder", self._folder_name(c, old["folder_id"]), self._folder_name(c, folder_id))])
                moved += bool(old)
            return moved

    @staticmethod
    def _folder_name(c, folder_id: int) -> str:
        row = c.execute("SELECT name FROM folders WHERE id=?", (folder_id,)).fetchone()
        return row["name"] if row else "No folder"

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
            was = c.execute("SELECT state FROM documents WHERE id=?", (doc_id,)).fetchone()
            if c.execute("UPDATE documents SET state='queued', step='', error='', approved_at=NULL, again=0 WHERE id=? AND state<>'reading'", (doc_id,)).rowcount and was["state"] != "queued":
                history.log(c, doc_id, "again", PERSON, "It was approved before. It needs a new approval." if was["state"] == "approved" else "")

    def release(self, doc_id: int) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET state='queued', step='' WHERE id=? AND state='reading'", (doc_id,))

    def fail(self, doc_id: int, message: str) -> None:
        with self.connect() as c:
            c.execute("UPDATE documents SET state='failed', step='', error=?, read_at=? WHERE id=?", (message, now(), doc_id))
            history.log(c, doc_id, "failed", PROGRAM, message)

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

    @_writes_files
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
            self._log_reading(c, doc_id, r, second)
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

    def _log_reading(self, c, doc_id: int, r: dict, second: bool) -> None:
        """The first reading is written down completely, a later one only where it differs from what was stored."""
        kind = c.execute("SELECT doc_type FROM documents WHERE id=?", (doc_id,)).fetchone()["doc_type"]
        old = {f["name"]: f["value"] for f in c.execute("SELECT name, value FROM fields WHERE document_id=?", (doc_id,))}
        left = [self._item_text(i) for i in c.execute("SELECT * FROM items WHERE document_id=? ORDER BY position", (doc_id,))]
        first = not old
        rows = [("Type", "" if first else TYPES[kind], TYPES[r["doc_type"]])] if first or kind != r["doc_type"] else []
        rows += [(LABELS[k], old.get(k, ""), f["value"], f["status"]) for k, f in r["fields"].items() if f["value"] != old.get(k, "")]
        for i in r["items"]:
            text = self._item_text(i)
            if text in left:
                left.remove(text)
            else:
                rows.append(("Item", "", text, i["status"]))
        rows += [("Item", text, "") for text in left]
        model = next((call["model"] for call in reversed(r["calls"]) if call.get("model")), "")
        how = f"Version {__version__}, " + (f"with the AI {model}" if model and r["used_ai"] else "without the AI")
        history.log(c, doc_id, "second" if second else "read", PROGRAM, how + ("." if first else ". Only what changed is listed." if rows else ". Nothing changed."), rows)

    @staticmethod
    def _put_items(c, doc_id, items):
        c.executemany("INSERT INTO items(document_id, position, description, quantity, unit_price, amount, status, reason, lines, "
                      "english, grp, doubt) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                      [(doc_id, n, i["description"], i["quantity"], i["unit_price"], i["amount"], i["status"], i["reason"],
                        json.dumps(i.get("lines", [])), i.get("english", ""), i.get("grp", ""), i.get("doubt", "")) for n, i in enumerate(items)])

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
        return {**dict(row), "seller": seller, "shop": shop_sign(lines, seller), "lines": lines, "names": [i["description"] for i in items],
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
            row = c.execute(f"SELECT category, category_by, shop, shop_by FROM documents WHERE id=? AND state IN {READ} AND explained=0", (doc["id"],)).fetchone()
            if not row:
                return  # deleted, or being read again
            c.executemany("UPDATE items SET doubt=CASE WHEN english='' THEN ? ELSE '' END, english=CASE WHEN english='' THEN ? ELSE english END, grp=? WHERE document_id=? AND description=? AND grp=''",
                          [(found.doubts.get(printed, "") if doc["doc_type"] != "utility_bill" else "", english, group, doc["id"], printed) for printed, (english, group) in found.items.items()])
            left = [r[0] for r in c.execute("SELECT description FROM items WHERE document_id=? AND grp=''", (doc["id"],))]
            changed = any(name and name not in doc["names"] for name in left)  # a person edited it meanwhile
            c.execute("UPDATE documents SET explained=? WHERE id=?", (0 if changed else -1 if left or found.problem else 1, doc["id"]))
            if any(self._stops(c, doc["id"], doc["doc_type"])):  # a meaning in doubt also waits for a person
                c.execute("UPDATE documents SET state='review' WHERE id=? AND state='ready'", (doc["id"],))
            if found.category and not row["category"] and not row["category_by"]:
                c.execute("UPDATE documents SET category=?, category_by='ai' WHERE id=?", (found.category, doc["id"]))
            if doc["shop"] and not row["shop_by"]:
                c.execute("UPDATE documents SET shop=?, shop_by='page' WHERE id=?", (doc["shop"], doc["id"]))
            new = c.execute("SELECT category, shop FROM documents WHERE id=?", (doc["id"],)).fetchone()
            rows = [(label, before, after) for label, before, after in (("Category", row["category"], new["category"]), ("Shop name", row["shop"], new["shop"])) if before != after]
            if rows:
                history.log(c, doc["id"], "suggested", PROGRAM, "", rows)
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
        for w in energy.unusual(energy.by_place(self.energy_bills())):
            found.setdefault(w["id"], []).append(detective.Warning(w["kind"], w["text"]))
        fine = self.marked_fine()
        left = [(d, [w for w in found.get(d["id"], []) if (d["id"], w.key) not in fine]) for d in reversed(docs)]
        return [(d, some) for d, some in left if some]

    def marked_fine(self) -> dict[tuple[int, str], str]:
        """{(document, warning): when a person marked it as fine}"""
        with self.connect() as c:
            return {(r["document_id"], r["warning"]): r["at"] for r in c.execute("SELECT * FROM dismissed")}

    def energy_bills(self) -> list[dict]:
        """The approved bills of all folders, with only what energy.py needs."""
        with self.connect() as c:
            docs = {r["id"]: {**dict(r), "fields": {}} for r in c.execute("SELECT id, name, doc_type, currency, folder_id FROM documents WHERE state='approved' AND doc_type='utility_bill' ORDER BY id")}
            for r in c.execute("SELECT f.document_id, f.name, f.value FROM fields f JOIN documents d ON d.id=f.document_id WHERE d.state='approved' AND d.doc_type='utility_bill'"):
                docs[r["document_id"]]["fields"][r["name"]] = {"value": r["value"]}
        return list(docs.values())

    def limit_warnings(self, folder: int | None = None) -> list[dict]:
        """The places over or close to the limit of the Act. A folder is a place; without folders everything is one place."""
        bills, folders = self.energy_bills(), self.folders()
        names = {NO_FOLDER: "No folder" if folders else ""} | {f["id"]: f["name"] for f in folders}
        found = [(place, energy.limit_warning([d for d in bills if d["folder_id"] == place])) for place in names if folder is None or place == folder]
        return [{**w, "folder": names[place]} for place, w in found if w]

    def energy_places(self, folder: int | None = None, last: str = "") -> list[dict]:
        """How much of the limit each place uses, the highest first. A folder is a place, as in limit_warnings."""
        bills, folders = self.energy_bills(), self.folders()
        names = {NO_FOLDER: "No folder" if folders else ""} | {f["id"]: f["name"] for f in folders}
        found = [(place, energy.used_in_a_year([d for d in bills if d["folder_id"] == place], last)) for place in names if folder is None or place == folder]
        return sorted(({**use, "id": place, "folder": names[place]} for place, use in found if use), key=lambda p: -p["gj"])

    def bills_waiting(self, folder: int | None = None) -> int:
        """The energy bills that were read and not approved yet."""
        only, args = _in_folder(folder)
        with self.connect() as c:
            return c.execute("SELECT COUNT(*) FROM documents WHERE doc_type='utility_bill' AND state IN ('review','ready')" + only, args).fetchone()[0]

    def dismiss(self, doc_id: int, warning: str, currency: str = "MYR") -> None:
        text = next((w.text for d, some in self.warnings(currency) if d["id"] == doc_id for w in some if w.key == warning), "")
        with self.connect() as c:
            if text and c.execute("INSERT OR IGNORE INTO dismissed SELECT id,?,? FROM documents WHERE id=?", (warning, now(), doc_id)).rowcount:
                history.log(c, doc_id, "fine", PERSON, text)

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

    # --- what was made each month, to compare the energy with ---
    def production(self, folder: int | None) -> tuple[dict, str]:
        """({month: quantity}, unit)"""
        place = energy.ALL if folder is None else folder
        with self.connect() as c:
            unit = c.execute("SELECT unit FROM production_unit WHERE folder_id=?", (place,)).fetchone()
            return {r["month"]: Decimal(r["quantity"]) for r in c.execute("SELECT month, quantity FROM production WHERE folder_id=?", (place,))}, unit["unit"] if unit else ""

    def save_production(self, folder: int | None, unit: str, quantities: dict[str, str]) -> None:
        """An empty quantity takes the figure of that month away. Months that are not named stay as they are."""
        place = energy.ALL if folder is None else folder
        with self.connect() as c:
            c.execute("INSERT INTO production_unit VALUES(?,?) ON CONFLICT(folder_id) DO UPDATE SET unit=excluded.unit", (place, " ".join(unit.split())[:30]))
            for month, quantity in quantities.items():
                c.execute("DELETE FROM production WHERE folder_id=? AND month=?", (place, month))
                if quantity:
                    c.execute("INSERT INTO production VALUES(?,?,?)", (place, month, quantity))

    # --- the building and the energy-saving measures ---
    def place_report(self, place: int, grid: str, last: str = "") -> dict:
        """Twelve months of one place, from its approved bills."""
        return energy.report([d for d in self.energy_bills() if d["folder_id"] == place], grid, None, last)

    def buildings(self, folder: int | None = None) -> dict[int, dict]:
        """{place: its floor area and kind of building}. Without folders everything is one place, number 0."""
        names = {NO_FOLDER: "No folder"} | {f["id"]: f["name"] for f in self.folders()}
        with self.connect() as c:
            return {r["folder_id"]: {"area": Decimal(r["area"]), "kind": r["kind"], "folder": names[r["folder_id"]]} for r in c.execute("SELECT * FROM building ORDER BY folder_id")
                    if r["folder_id"] in names and (folder is None or r["folder_id"] == folder)}

    def save_building(self, place: int, area: str, kind: str) -> None:
        """An empty area takes the building away."""
        with self.connect() as c:
            c.execute("DELETE FROM building WHERE folder_id=?", (place,))
            if area:
                c.execute("INSERT INTO building VALUES(?,?,?)", (place, area, kind))

    def intensities(self, folder: int | None, grid: str, last: str = "") -> list[dict]:
        """Energy for each square metre of every place with a floor area, the highest first."""
        found = [({**b, "id": place}, energy.intensity(self.place_report(place, grid, last), b["area"], b["kind"])) for place, b in self.buildings(folder).items()]
        return sorted(({**b, **use} for b, use in found if use), key=lambda b: -b["gj"])

    def measures(self, folder: int | None = None) -> list[dict]:
        only, args = _in_folder(folder, "m.")
        with self.connect() as c:
            some = c.execute("SELECT 1 FROM folders").fetchone()
            return [{**dict(r), "folder": r["folder"] or ("No folder" if some else "")} for r in
                    c.execute("SELECT m.*, f.name folder FROM measures m LEFT JOIN folders f ON f.id=m.folder_id WHERE 1=1" + only + " ORDER BY m.id", args)]

    def save_measure(self, m: dict, folder_id: int, measure_id: int = 0) -> bool:
        """Store a measure that savings.clean() accepted: a new one, or changes to an old one."""
        names = ("description", "category", "type", "status", "cost", "quantity", "unit", "money", "measured", "reason", "completed")
        with self.connect() as c:
            if folder_id and not c.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
                return False
            values = [folder_id, now(), *(m[k] for k in names)]
            if measure_id:
                return bool(c.execute(f"UPDATE measures SET folder_id=?, changed_at=?, {', '.join(k + '=?' for k in names)} WHERE id=?", [*values, measure_id]).rowcount)
            c.execute(f"INSERT INTO measures(folder_id, changed_at, {', '.join(names)}) VALUES({','.join('?' * len(values))})", values)
            return True

    def delete_measure(self, measure_id: int) -> None:
        with self.connect() as c:
            c.execute("DELETE FROM measures WHERE id=?", (measure_id,))

    def savings(self, folder: int | None, grid: str, currency: str) -> dict:
        return savings.look(self.measures(folder), lambda place: self.place_report(place, grid), grid, currency)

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
            doc["history"] = history.of_files(c, [doc["sha256"]])[doc["sha256"]]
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
                extra = {"english": " ".join(item.get("english", old["english"] if old else "").split())[:300],
                         "grp": item.get("group", old["grp"] if old else "").strip()[:60]}
                if old and new["description"] != old["description"] and extra == {k: old[k] for k in extra}:
                    extra = {"english": "", "grp": ""}  # another item now: explain it again
                    explain = True
                # A person who approves, or changes the English name or the group, has decided what it means.
                extra["doubt"] = old["doubt"] if old and not approve and extra == {k: old[k] for k in extra} else ""
                if not old and not extra["grp"]:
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
            if log:
                history.log(c, doc_id, "corrected", PERSON, "", [(what, TYPES.get(a, a), TYPES.get(b, b)) if what == "Type" else (what, a, b) for what, a, b in log])
            if doc["state"] == "approved" and not approve:
                history.log(c, doc_id, "reopened", PERSON, "It was saved without approving it again.")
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
        doubt = [(LABELS[r["name"]], "", r["value"]) for r in c.execute("SELECT name, value FROM fields WHERE document_id=? AND status=?", (doc_id, REVIEW)) if r["name"] in LABELS]
        doubt += [("Item", "", Store._item_text(r)) for r in c.execute("SELECT * FROM items WHERE document_id=? AND status=? ORDER BY position", (doc_id, REVIEW))]
        note = "" if looked else "Together with other documents that were ready. This one was not opened."
        history.log(c, doc_id, "approved", PERSON, note, [(*row, "Accepted, the page did not prove it" if looked else "Still a small doubt") for row in doubt])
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

    @_writes_files
    def delete(self, doc_id: int) -> None:
        """The picture and the answers go. The history stays, see history.py."""
        with self.connect() as c:
            doc = c.execute("SELECT state FROM documents WHERE id=? AND state<>'reading'", (doc_id,)).fetchone()
            if doc:
                bill = history.was_a_bill(c, doc_id)
                if not bill:
                    history.empty(c, doc_id)
                rows = [(LABELS[r["name"]], r["value"], "") for r in c.execute("SELECT name, value FROM fields WHERE document_id=? AND value<>''", (doc_id,)) if r["name"] in LABELS] if bill else []
                history.log(c, doc_id, "deleted", PERSON, "It was approved." if doc["state"] == "approved" else "It was not approved.", rows)
                c.execute("DELETE FROM documents WHERE id=?", (doc_id,))
                trials.forget(c, doc_id)
                shutil.rmtree(self.dir(doc_id), ignore_errors=True)

    # --- the history of every document ---------------------------------------
    def histories(self, files: list[str]) -> dict[str, list[dict]]:
        with self.connect() as c:
            return history.of_files(c, files)

    def deleted(self, folder: int | None = None) -> list[list[dict]]:
        """The history of every document that was deleted, oldest first."""
        with self.connect() as c:
            return list(history.of_files(c, history.deleted(c, folder)).values())

    def newest_history(self, folder: int | None = None, step: str = "", limit: int = 100, offset: int = 0) -> tuple[list[dict], int]:
        with self.connect() as c:
            return history.newest(c, folder, step, limit, offset)
