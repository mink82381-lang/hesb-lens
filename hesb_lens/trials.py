"""Live test: people try their own receipts and judge the answers, and the score is kept.

Each receipt that is added while a test is open belongs to it. Its four main answers are copied here
once, when the reading is finished, before anybody can correct them. So a later correction, or reading
the receipt again, cannot improve the score. Deleting a receipt also deletes its answers here; only
"right" or "wrong" stays.
"""
import statistics
from datetime import datetime

from .evidence import VERIFIED

FIELDS = ("seller", "date", "address", "total")
VERDICTS = ("right", "wrong", "skip")  # skip: nothing found and nothing printed, or nobody can tell. An invented answer is wrong
SCHEMA = """
CREATE TABLE IF NOT EXISTS trials (id INTEGER PRIMARY KEY, name TEXT NOT NULL, started_at TEXT NOT NULL, ended_at TEXT, version TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS trial_receipts (id INTEGER PRIMARY KEY, trial_id INTEGER NOT NULL REFERENCES trials(id) ON DELETE CASCADE,
  document_id INTEGER, seconds REAL, frozen INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS trial_answers (receipt_id INTEGER NOT NULL REFERENCES trial_receipts(id) ON DELETE CASCADE, field TEXT NOT NULL,
  value TEXT NOT NULL, status TEXT NOT NULL, verdict TEXT NOT NULL DEFAULT '', PRIMARY KEY (receipt_id, field));
"""


def interval(right: int, n: int) -> tuple[float, float]:
    """95% Wilson range, in percent: where the true score most likely is."""
    if not n:
        return 0.0, 0.0
    z, p = 1.96, right / n
    middle, half = p + z * z / (2 * n), z * ((p * (1 - p) + z * z / (4 * n)) / n) ** 0.5
    return tuple(round(max(0.0, min(100.0, 100 * x / (1 + z * z / n))), 1) for x in (middle - half, middle + half))


# --- used by Store, inside its own transaction ---
def joined(c, doc_id: int) -> None:
    """A receipt was added: it belongs to the open test, if there is one."""
    c.execute("INSERT INTO trial_receipts(trial_id, document_id) SELECT id, ? FROM trials WHERE ended_at IS NULL", (doc_id,))


def freeze(c, doc_id: int) -> None:
    """Copy the answers of the system, once. Called when a reading is finished and before a person changes anything."""
    row = c.execute("SELECT r.id, d.seconds FROM trial_receipts r JOIN documents d ON d.id=r.document_id WHERE d.id=? AND r.frozen=0", (doc_id,)).fetchone()
    if not row:
        return
    found = {f["name"]: f for f in c.execute("SELECT name, value, status FROM fields WHERE document_id=?", (doc_id,))}
    c.executemany("INSERT INTO trial_answers(receipt_id, field, value, status) VALUES(?,?,?,?)",
                  [(row["id"], k, *((found[k]["value"], found[k]["status"]) if k in found else ("", "Not found"))) for k in FIELDS])
    c.execute("UPDATE trial_receipts SET frozen=1, seconds=? WHERE id=?", (row["seconds"], row["id"]))


def forget(c, doc_id: int) -> None:
    """The receipt was deleted. Its number can be used again, so the link must go too."""
    c.execute("UPDATE trial_answers SET value='' WHERE receipt_id IN (SELECT id FROM trial_receipts WHERE document_id=?)", (doc_id,))
    c.execute("UPDATE trial_receipts SET document_id=NULL WHERE document_id=?", (doc_id,))


# --- used by the page ---
def start(store, name: str, version: str) -> int:
    at = datetime.now().isoformat(timespec="seconds")
    with store.connect() as c:
        if row := c.execute("SELECT id FROM trials WHERE ended_at IS NULL").fetchone():
            return row["id"]
        return c.execute("INSERT INTO trials(name, started_at, version) VALUES(?,?,?)",
                         (name.strip()[:80] or "Live test", at, version)).lastrowid


def end(store, trial_id: int) -> None:
    with store.connect() as c:
        c.execute("UPDATE trials SET ended_at=? WHERE id=? AND ended_at IS NULL", (datetime.now().isoformat(timespec="seconds"), trial_id))


def judge(store, receipt_id: int, field: str, verdict: str) -> bool:
    """verdict '' takes a judgement back. A finished test cannot be changed."""
    if verdict not in (*VERDICTS, ""):
        return False
    with store.connect() as c:
        return c.execute("UPDATE trial_answers SET verdict=? WHERE receipt_id=? AND field=? AND receipt_id IN "
                         "(SELECT r.id FROM trial_receipts r JOIN trials t ON t.id=r.trial_id WHERE t.ended_at IS NULL)",
                         (verdict, receipt_id, field)).rowcount == 1


def score(receipts: list[dict]) -> dict:
    answers = [a for r in receipts for a in r["answers"].values()]
    judged = [a for a in answers if a["verdict"] in ("right", "wrong")]
    right, wrong = (sum(a["verdict"] == v for a in judged) for v in ("right", "wrong"))
    silent = sum(a["verdict"] == "wrong" and a["status"] == VERIFIED for a in judged)
    seconds = [r["seconds"] for r in receipts if r["seconds"]]
    fields = {k: [r["answers"][k] for r in receipts if k in r["answers"]] for k in FIELDS}
    return {"receipts": len(receipts), "judged": len(judged), "right": right, "wrong": wrong, "silent": silent, "warned": wrong - silent,
            "waiting": sum(not a["verdict"] for a in answers), "percent": round(100 * right / len(judged), 1) if judged else None,
            "range": interval(right, len(judged)), "seconds": round(statistics.median(seconds), 1) if seconds else None,
            "fields": {k: (sum(a["verdict"] == "right" for a in v), sum(a["verdict"] in ("right", "wrong") for a in v)) for k, v in fields.items()}}


def results(store, trial_id: int = 0) -> list[dict]:
    """All tests, newest first, or only one. Each has its receipts (newest first) and its score."""
    with store.connect() as c:
        trials = [dict(t) for t in c.execute("SELECT * FROM trials WHERE ?=0 OR id=? ORDER BY id DESC", (trial_id, trial_id))]
        for t in trials:
            t["receipts"] = []
            for r in c.execute("SELECT r.*, d.state, d.name, d.currency, d.again, d.error FROM trial_receipts r LEFT JOIN documents d ON d.id=r.document_id "
                               "WHERE r.trial_id=? ORDER BY r.id DESC", (t["id"],)).fetchall():
                answers = {a["field"]: dict(a) for a in c.execute("SELECT * FROM trial_answers WHERE receipt_id=?", (r["id"],))}
                t["receipts"].append({**dict(r), "answers": {k: answers[k] for k in FIELDS if k in answers}})
            t["score"] = score(t["receipts"])
    return trials


def settle(store, without_ai: bool = False) -> None:
    """Freeze receipts whose second look will not come any more, for example because a person took over."""
    with store.connect() as c:
        for r in c.execute("SELECT d.id FROM trial_receipts r JOIN documents d ON d.id=r.document_id WHERE r.frozen=0 "
                           "AND d.state IN ('review','ready') AND (d.again=0 OR ?)", (without_ai,)).fetchall():
            freeze(c, r["id"])
