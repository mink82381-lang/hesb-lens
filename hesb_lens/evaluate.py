"""Measure accuracy on receipts with known answers.

    python -m hesb_lens.evaluate IMAGES LABELS [--model NAME] [--limit N] [--name RUN]

LABELS holds one JSON file per picture, with the SROIE names: company, date, address, total.
It may also hold "items": [{"description", "quantity", "unit_price", "amount"}].
A run can be stopped and started again: finished receipts are kept.

For the reserved test receipts use --final. It works once for each set of files, so the
final score cannot be tuned by accident.
"""
import argparse
import csv
import hashlib
import json
import statistics
import sys
from pathlib import Path

from rapidfuzz import fuzz

from . import __version__, ocr
from .ai import LocalAI
from .config import ROOT, load
from .evidence import VERIFIED, key
from .ingest import IMAGES
from .pipeline import normalise, read_document
from .trials import interval
from .values import parse_money

NAMES = {"company": "seller", "date": "date", "address": "address", "total": "total"}


def same(field: str, a: str, b: str) -> bool:
    if field in ("date", "total"):
        return normalise(field, a, True) == normalise(field, b, True)
    return key(a) == key(b)


def match_items(truth: list[dict], got: list[dict]) -> list[dict]:
    """Pair each printed item with one answer. The name decides the pair, the amount decides if it is right."""
    pairs = []
    for t, a in enumerate(truth):
        for g, b in enumerate(got):
            x, y = key(a["description"]), key(b["description"])
            name = fuzz.partial_ratio(x, y) if min(len(x), len(y)) >= 3 else 100 * (x == y)
            if name >= 70:
                amount = parse_money(a["amount"]) == parse_money(b["amount"])
                pairs.append((amount, fuzz.ratio(x, y), -abs(t - g), t, g))
    used_t, used_g, out = set(), set(), []
    for amount, _, _, t, g in sorted(pairs, reverse=True):
        if t in used_t or g in used_g:
            continue
        used_t.add(t), used_g.add(g)
        quantity = parse_money(truth[t]["quantity"])
        out.append({"result": "right" if amount else "wrong amount", "truth": truth[t]["description"], "truth_amount": truth[t]["amount"],
                    "answer": got[g]["description"], "answer_amount": got[g]["amount"], "status": got[g]["status"],
                    "quantity_right": "" if quantity is None else quantity == parse_money(got[g]["quantity"])})
    out += [{"result": "missed", "truth": i["description"], "truth_amount": i["amount"], "answer": "", "answer_amount": "", "status": "",
             "quantity_right": ""} for t, i in enumerate(truth) if t not in used_t]
    out += [{"result": "extra", "truth": "", "truth_amount": "", "answer": i["description"], "answer_amount": i["amount"], "status": i["status"],
             "quantity_right": ""} for g, i in enumerate(got) if g not in used_g]
    return out


def summarise_items(rows: list[dict]) -> dict:
    count = lambda name: sum(r["result"] == name for r in rows)
    printed = len(rows) - count("extra")
    known = [r for r in rows if r["quantity_right"] != ""]
    return {"printed_items": printed, "right": count("right"), "wrong_amount": count("wrong amount"), "missed": count("missed"),
            "extra": count("extra"), "quantity_right": sum(r["quantity_right"] is True for r in known), "quantity_checked": len(known),
            "verified": sum(r["status"] == VERIFIED for r in rows),
            "verified_but_wrong": sum(r["status"] == VERIFIED and r["result"] != "right" for r in rows)}


def summarise(rows: list[dict]) -> dict:
    out = {}
    for field in NAMES.values():
        r = [x for x in rows if x["field"] == field]
        accepted = [x for x in r if x["status"] == VERIFIED]
        right, wrong = sum(x["correct"] for x in r), sum(not x["correct"] for x in accepted)
        out[field] = {"receipts": len(r), "answers_right": right, "answers_right_percent": round(100 * right / len(r), 1) if r else 0,
                      "likely_range_percent": interval(right, len(r)), "verified": len(accepted),
                      "coverage_percent": round(100 * len(accepted) / len(r), 1) if r else 0,
                      "verified_but_wrong": wrong, "not_verified": len(r) - len(accepted)}
    return out


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="hesb_lens.evaluate", description="Measure accuracy on receipts with known answers.")
    p.add_argument("images", type=Path)
    p.add_argument("labels", type=Path)
    p.add_argument("--model", help="another Ollama model to compare")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument("--name", default="", help="name of the results folder")
    p.add_argument("--no-ai", action="store_true", help="text rules only")
    p.add_argument("--final", action="store_true", help="the one scored run on reserved receipts")
    p.add_argument("--enlarge", type=int, help="show the AI small pictures enlarged to this longest side")
    p.add_argument("--one-look", action="store_true", help="do not let the AI look a second time when in doubt")
    p.add_argument("--short", action="store_true", help="the AI writes each item as one line: faster")
    p.add_argument("--short-second", action="store_true", help="the second look asks only about the answers in doubt: faster")
    a = p.parse_args(argv)
    settings = load()
    if a.enlarge is not None:
        settings.enlarge_small_to = a.enlarge
    settings.short_answers |= a.short
    settings.short_second_look |= a.short_second
    if a.one_look:
        settings.second_ai_look = False
    if a.model:
        settings.model, settings.fast_model = a.model, ""
    pictures = sorted(f for f in a.images.iterdir() if f.suffix.lower() in IMAGES)
    pairs = [(f, a.labels / f"{f.stem}.json") for f in pictures if (a.labels / f"{f.stem}.json").exists()]
    pairs = pairs[:a.limit] if a.limit else pairs
    if not pairs:
        print("No pictures with a matching label file were found.")
        return 1
    ai = None if a.no_ai else LocalAI(settings)
    status = ai.status() if ai else {"model": "none"}
    if ai and not status["ready"]:
        print(status["problem"])
        return 1

    # Anything that can change a result is part of the run's identity, so old and new never mix.
    code = hashlib.sha256(b"".join(f.read_bytes() for f in sorted(Path(__file__).parent.glob("*.py")))).hexdigest()[:12]
    identity = {"version": __version__, "code": code, "ai": status, "engine": ocr.engine_name(), "settings": settings.model_dump(mode="json"),
                "files": hashlib.sha256("".join(hashlib.sha256(f.read_bytes()).hexdigest() for f, _ in pairs).encode()).hexdigest()}
    results = ROOT / "results"
    if a.final:
        lock = results / "final-runs" / f"{identity['files'][:16]}.json"
        if lock.exists() and json.loads(lock.read_text(encoding="utf-8")) != identity:
            print("The final test was already run on these receipts with another version or model.\n"
                  "Running it again would mean choosing the best score, so it is blocked.")
            return 1
        lock.parent.mkdir(parents=True, exist_ok=True)
        lock.write_text(json.dumps(identity, indent=1), encoding="utf-8")
    folder = results / (a.name or f"{'final' if a.final else 'dev'}-{status['model'].replace(':', '-').replace('/', '-')}-{hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:8]}")
    if (folder / "identity.json").exists() and json.loads((folder / "identity.json").read_text(encoding="utf-8")) != identity:
        print(f"{folder.name} already holds results from different code, settings or files. Choose another --name.")
        return 1
    (folder / "receipts").mkdir(parents=True, exist_ok=True)
    (folder / "identity.json").write_text(json.dumps(identity, indent=1), encoding="utf-8")

    rows, item_rows, times = [], [], []
    for n, (picture, label) in enumerate(pairs, 1):
        saved = folder / "receipts" / f"{picture.stem}.json"
        if saved.exists():
            entry = json.loads(saved.read_text(encoding="utf-8"))
        else:
            truth = json.loads(label.read_text(encoding="utf-8"))
            try:
                r = read_document(picture.name, picture.read_bytes(), settings, ai)
                entry = {"seconds": r["seconds"], "calls": r["calls"], "notes": r["notes"], "fields":
                         {k: {x: f[x] for x in ("value", "proposed", "status", "reason", "source")} for k, f in r["fields"].items()},
                         "items": [{x: i[x] for x in ("description", "quantity", "unit_price", "amount", "status", "reason")} for i in r["items"]]}
            except Exception as exc:
                if type(exc).__name__ == "AIUnavailable":
                    print(f"\nStopped: {exc} Run the same command again to continue.")
                    return 1
                entry = {"seconds": 0, "calls": [], "notes": [f"{type(exc).__name__}: {exc}"], "fields": {}, "items": []}
            entry["truth"] = {v: truth.get(k, "") for k, v in NAMES.items()}
            entry["truth_items"] = truth.get("items")
            temporary = saved.with_suffix(".tmp")
            temporary.write_text(json.dumps(entry, ensure_ascii=False, indent=1), encoding="utf-8")
            temporary.replace(saved)
        times.append(entry["seconds"])
        for field, truth in entry["truth"].items():
            if truth:  # some labels are blank: those cannot be scored
                got = entry["fields"].get(field, {"value": "", "status": "Not found", "reason": "", "source": ""})
                rows.append({"receipt": picture.stem, "field": field, "truth": truth, "answer": got["value"], "status": got["status"],
                             "correct": same(field, truth, got["value"]), "reason": got["reason"], "source": got["source"]})
        if entry["truth_items"] is not None:
            item_rows += [{"receipt": picture.stem, **m} for m in match_items(entry["truth_items"], entry["items"])]
        print(f"\r{n} of {len(pairs)}", end="", flush=True)

    summary = {"scope": "FINAL TEST" if a.final else "development, not a final score", "receipts": len(pairs), "fields": summarise(rows),
               "totals_read_by_ai": sum(r["field"] == "total" and r["source"] == "ai" and bool(r["answer"]) for r in rows),
               "median_seconds": round(statistics.median(times), 2), "slowest_5_percent_seconds": sorted(times)[int(0.95 * (len(times) - 1))]}
    if item_rows:
        summary["items"] = summarise_items(item_rows)
    (folder / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    for name, table in (("answers.csv", rows), ("items.csv", item_rows)):
        if table:
            with open(folder / name, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.DictWriter(f, table[0].keys())
                writer.writeheader()
                writer.writerows(table)
    print(f"\n\n{'Field':<9}{'Right':>14}{'Likely range':>17}{'Verified':>10}{'Verified but wrong':>20}")
    for field, s in summary["fields"].items():
        low, high = s["likely_range_percent"]
        print(f"{field:<9}{s['answers_right']:>5} of {s['receipts']:<5}{low:>8}-{high}%{s['verified']:>10}{s['verified_but_wrong']:>20}")
    if item_rows:
        i = summary["items"]
        print(f"\nItems: {i['right']} of {i['printed_items']} right, {i['wrong_amount']} with a wrong amount, {i['missed']} missed, {i['extra']} extra")
        print(f"       {i['quantity_right']} of {i['quantity_checked']} quantities right, {i['verified']} Verified, {i['verified_but_wrong']} Verified but wrong")
    print(f"\nTotals read by the AI: {summary['totals_read_by_ai']} of {summary['fields']['total']['receipts']}")
    print(f"Middle time: {summary['median_seconds']} s for each receipt. Results: {folder}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
