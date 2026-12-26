"""How long does a pile of receipts take? Uses its own temporary data folder, never your documents.

    .venv\\Scripts\\python tools\\time_batch.py receipts-50\\images 10
    .venv\\Scripts\\python tools\\time_batch.py receipts-50\\images 10 --one-by-one --answers answers.json
"""
import argparse
import hashlib
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hesb_lens import __version__, ocr  # noqa: E402
from hesb_lens.config import load  # noqa: E402
from hesb_lens.db import Store  # noqa: E402
from hesb_lens.worker import Worker  # noqa: E402


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("images", type=Path)
    p.add_argument("count", type=int)
    p.add_argument("--short", action="store_true")
    p.add_argument("--short-second", action="store_true")
    p.add_argument("--one-by-one", action="store_true", help="add a receipt only when the one before is finished")
    p.add_argument("--answers", type=Path, help="write all answers to this file, to compare two versions")
    a = p.parse_args()
    settings = load()
    for name in ("short_answers", "short_second_look"):
        if getattr(a, name.replace("_answers", "").replace("_look", "")) and hasattr(settings, name):
            setattr(settings, name, True)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        settings.data_dir = Path(folder)
        store = Store(settings.data_dir)
        worker = Worker(store, settings)
        worker.ai.load()
        ocr.warm_up()
        files = sorted(a.images.iterdir())[:a.count]

        def add(f: Path) -> None:
            data = f.read_bytes()
            store.add(f.name, hashlib.sha256(data).hexdigest(), data)

        def save() -> None:
            if a.answers:
                docs = [store.document(d["id"]) for d in store.documents(limit=1000)[0]]
                a.answers.write_text(json.dumps({d["name"]: {
                    "fields": {k: [f["value"], f["status"], f["reason"]] for k, f in d["fields"].items()},
                    "items": [[i["description"], i["quantity"], i["amount"], i["status"]] for i in d["items"]]} for d in docs}, indent=1), encoding="utf-8")
        if a.one_by_one:
            firsts, alls = [], []
            for f in files:
                started = time.perf_counter()
                add(f)
                worker.step()
                firsts.append(time.perf_counter() - started)
                while store.second_waiting() and worker.step():
                    pass
                alls.append(time.perf_counter() - started)
                while worker.step():  # English names, not timed
                    pass
            save()
            print(f"{__version__}: {a.count} receipts one by one. First answers: median {statistics.median(firsts):.1f} s "
                  f"(from {min(firsts):.1f} to {max(firsts):.1f}). With the second look: median {statistics.median(alls):.1f} s")
            return 0
        for f in files:
            add(f)
        started, first, reading = time.perf_counter(), 0.0, 0.0
        while worker.step():
            now, counts = time.perf_counter() - started, store.counts()
            if not first:
                first = now
            if not counts["queued"] and not reading:
                reading = now
        done = time.perf_counter() - started
        save()
    print(f"{__version__}: {a.count} receipts. First one {first:.1f} s, first answers of all {reading:.1f} s, everything done {done:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
