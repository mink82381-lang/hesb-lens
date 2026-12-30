"""The history of every document: what was read, corrected, approved, moved or deleted, and when.

One event has one row that says what happened (its `what` is empty) and one row below it for each value it touched.
Rows are only added, and nothing in the app edits them. The history belongs to the file (its fingerprint, sha256), not to the document number, because a
number can be used again after a document was deleted. So it also stays when the document is deleted.

One exception, for privacy: when a document that was never a bill is deleted, its values and texts are emptied and only the
steps and times stay. The history of an energy bill keeps everything, because a figure of a report may have come from it.
"""
from datetime import datetime

SCHEMA = """
CREATE TABLE IF NOT EXISTS history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event INTEGER NOT NULL, sha256 TEXT NOT NULL, document_id INTEGER NOT NULL, folder_id INTEGER NOT NULL,
  at TEXT NOT NULL, who TEXT NOT NULL, step TEXT NOT NULL, what TEXT NOT NULL DEFAULT '', before TEXT NOT NULL DEFAULT '',
  after TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS history_file ON history(sha256);
CREATE INDEX IF NOT EXISTS history_event ON history(event);
"""
PERSON, PROGRAM = "Person", "HESB Lens"
STEPS = {"added": "Added", "read": "Read", "second": "Read a second time", "suggested": "Suggested", "failed": "Could not be read", "corrected": "Corrected",
         "approved": "Approved", "reopened": "Approval taken back", "again": "Sent to be read again", "moved": "Moved", "fine": "Warning marked as fine", "deleted": "Deleted"}
BILL = "Utility bill"  # how the type is written here
OLDER = "From before version 7.22, which kept only the newest reading."


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def log(c, doc_id: int, step: str, who: str, note: str = "", rows=(), at: str = "") -> None:
    """Part of the change it describes: c is the connection of that change, so both are stored or neither.

    rows: (what, before, after) or (what, before, after, note)"""
    doc = c.execute("SELECT sha256, folder_id FROM documents WHERE id=?", (doc_id,)).fetchone()
    if not doc:
        return
    same = (doc["sha256"], doc_id, doc["folder_id"], at or now(), who, step)
    event = c.execute("INSERT INTO history(event, sha256, document_id, folder_id, at, who, step, note) VALUES(0,?,?,?,?,?,?,?)", (*same, note)).lastrowid
    c.execute("UPDATE history SET event=id WHERE id=?", (event,))
    c.executemany("INSERT INTO history(event, sha256, document_id, folder_id, at, who, step, what, before, after, note) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  [(event, *same, *row, *[""] * (4 - len(row))) for row in rows])


def was_a_bill(c, doc_id: int) -> bool:
    """Now, or at any time before somebody changed its type."""
    return bool(c.execute("SELECT 1 FROM documents WHERE id=? AND doc_type='utility_bill' UNION SELECT 1 FROM history h JOIN documents d ON d.sha256=h.sha256 "
                          "WHERE d.id=? AND h.what='Type' AND ? IN (h.before, h.after)", (doc_id, doc_id, BILL)).fetchone())


def empty(c, doc_id: int) -> None:
    c.execute("UPDATE history SET before='', after='', note='' WHERE sha256=(SELECT sha256 FROM documents WHERE id=?)", (doc_id,))
    c.execute("DELETE FROM history WHERE what<>'' AND sha256=(SELECT sha256 FROM documents WHERE id=?)", (doc_id,))


def take_over(c, labels: dict, item_text, types: dict) -> None:
    """Documents from before 7.22 have no history yet: write down what is still known about them, once."""
    for d in c.execute("SELECT * FROM documents WHERE sha256 NOT IN (SELECT sha256 FROM history)").fetchall():
        log(c, d["id"], "added", PERSON, d["name"], at=d["added_at"])
        fixed = c.execute("SELECT * FROM corrections WHERE document_id=? ORDER BY id", (d["id"],)).fetchall()
        if d["read_at"] and d["state"] in ("review", "ready", "approved"):
            fields = c.execute("SELECT * FROM fields WHERE document_id=?", (d["id"],)).fetchall()
            read = [("Type", "", types.get(d["doc_type"], d["doc_type"]))]
            # A corrected value is no longer what was read. Its corrections, below, say what it was before.
            read += [(labels.get(f["name"], f["name"]), "", f["value"], f["status"]) for f in fields if f["value"] and f["source"] != "person"]
            read += [("Item", "", item_text(i), i["status"]) for i in c.execute("SELECT * FROM items WHERE document_id=? ORDER BY position", (d["id"],)) if not i["reason"].endswith("by you.")]
            older = [x for x in fixed if x["at"] < d["read_at"]]
            _corrections(c, d["id"], older, types)
            log(c, d["id"], "read", PROGRAM, OLDER, read, d["read_at"])
            fixed = fixed[len(older):]
        elif d["state"] == "failed":
            log(c, d["id"], "failed", PROGRAM, d["error"], at=d["read_at"] or d["added_at"])
        _corrections(c, d["id"], fixed, types)
        if d["approved_at"]:
            log(c, d["id"], "approved", PERSON, at=d["approved_at"])


def _corrections(c, doc_id: int, rows: list, types: dict) -> None:
    for at in dict.fromkeys(x["at"] for x in rows):
        log(c, doc_id, "corrected", PERSON, "", [(x["what"], *(types.get(v, v) if x["what"] == "Type" else v for v in (x["before"], x["after"]))) for x in rows if x["at"] == at], at)


def _events(rows) -> list[dict]:
    out = {}
    for r in rows:
        r = dict(r)
        if r["id"] == r["event"]:
            out[r["event"]] = {**r, "title": STEPS.get(r["step"], r["step"]), "rows": []}
        elif r["event"] in out:
            out[r["event"]]["rows"].append(r)
    return list(out.values())


SELECT = """SELECT h.*, COALESCE(d.id, 0) now_id, COALESCE((SELECT note FROM history a WHERE a.sha256=h.sha256 AND a.step='added' AND a.note<>'' ORDER BY a.id LIMIT 1), '') file
            FROM history h LEFT JOIN documents d ON d.sha256=h.sha256"""


def of_files(c, files: list[str]) -> dict[str, list[dict]]:
    """{fingerprint: its events}, oldest first."""
    out = {f: [] for f in files}
    for start in range(0, len(files), 500):
        part = files[start:start + 500]
        for e in _events(c.execute(f"{SELECT} WHERE h.sha256 IN ({','.join('?' * len(part))}) ORDER BY h.id", part)):
            out[e["sha256"]].append(e)
    return out


def _place(folder: int | None) -> tuple[str, list]:
    """Where a document is now, or was when it was deleted. SQL about the row h."""
    return ("", []) if folder is None else (" AND COALESCE(d.folder_id, (SELECT folder_id FROM history z WHERE z.sha256=h.sha256 ORDER BY z.id DESC LIMIT 1))=?", [folder])


def deleted(c, folder: int | None = None) -> list[str]:
    """The fingerprints of the files that are no longer here."""
    only, args = _place(folder)
    return [r[0] for r in c.execute(f"SELECT h.sha256 FROM history h LEFT JOIN documents d ON d.sha256=h.sha256 WHERE d.id IS NULL{only} GROUP BY h.sha256 ORDER BY MIN(h.id)", args)]


def newest(c, folder: int | None, step: str, limit: int, offset: int) -> tuple[list[dict], int]:
    """(events of all documents, newest first, how many there are)"""
    only, args = _place(folder)
    if step in STEPS:
        only, args = only + " AND h.step=?", [*args, step]
    where = f"FROM history h LEFT JOIN documents d ON d.sha256=h.sha256 WHERE h.id=h.event{only}"
    total = c.execute(f"SELECT COUNT(*) {where}", args).fetchone()[0]
    ids = [r[0] for r in c.execute(f"SELECT h.id {where} ORDER BY h.at DESC, h.id DESC LIMIT ? OFFSET ?", [*args, limit, offset])]
    found = {e["id"]: e for e in _events(c.execute(f"{SELECT} WHERE h.event IN ({','.join('?' * len(ids))}) ORDER BY h.id", ids))}
    return [found[i] for i in ids], total
