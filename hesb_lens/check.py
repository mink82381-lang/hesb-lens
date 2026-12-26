"""Check that this computer can run HESB Lens, with one real reading by the real AI.

Automated tests use a pretend AI, so they cannot show whether the installed model really
answers. This check does.
"""
import json
import sys
from pathlib import Path

from . import __version__, ocr
from .ai import LocalAI
from .config import ROOT, load
from .pipeline import KEY_FIELDS, LABELS, read_document
from .understand import explain

# A Malay sample: a word that a correct English name has to contain, and the right group.
MALAY = {"seller": "Pasar Mini Contoh Jaya Enterprise", "date": "2026-12-08", "total": "70.85"}
MALAY_WORDS = {"BERAS": ("rice", "Food"), "GULA": ("sugar", "Food"), "TELUR": ("egg", "Food"), "MINYAK": ("oil", "Food"),
               "SABUN": ("dish", "Household"), "UBAT GIGI": ("toothpaste", "Personal care")}
EXPECTED = {"seller": "Kedai Runcit Contoh Sdn Bhd", "date": "2026-11-14", "total": "27.35"}


def _version(text: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in text.split("-")[0].split(".")[:3])


def main() -> int:
    ok = True

    def line(good, name, detail=""):
        nonlocal ok
        ok = ok and good is not False
        print(f"[{'OK' if good else 'NOTE' if good is None else 'PROBLEM'}] {name}{': ' + str(detail) if detail else ''}")

    settings = load()
    line(True, "HESB Lens", __version__)
    line(sys.version_info[:2] >= (3, 12), "Python", sys.version.split()[0])
    try:
        line(True, "Text reader", ocr.engine_name())
    except Exception as exc:
        line(False, "Text reader", exc)
        return 1
    ai = LocalAI(settings)
    status = ai.status()
    if not status["ready"]:
        line(False, "Image AI", status["problem"])
        return 1
    line(True, "Image AI", f"{status['model']} ({status['digest']}), Ollama {status['version']}")
    if _version(status["version"]) < (0, 31, 2):
        line(None, "Ollama version", "older than 0.31.2, which can ignore the JSON format. Please update Ollama.")

    sample = ROOT / "samples" / "receipt.png"
    print("\nReading the sample receipt with the real AI. The first time can take a minute or two.")
    try:
        result = read_document(sample.name, sample.read_bytes(), settings, ai)
    except Exception as exc:
        line(False, "Sample receipt", exc)
        return 1
    for field in KEY_FIELDS:
        got = result["fields"][field]
        same = got["value"].lower() == EXPECTED[field].lower() and got["source"] == "ai"
        line(same, LABELS[field], f"{got['value'] or 'empty'} ({got['status']})")
    line(len(result["items"]) == 4 or None, "Items", f"{len(result['items'])} of 4 read")
    for note in result["notes"]:
        line(None, "Note", note)
    for call in result["calls"]:
        print(f"     AI call: {call['seconds']} s, {call['answer_tokens']} tokens, ended by {call['done_reason']}, way: {call['way']}")
    calls, seconds = list(result["calls"]), result["seconds"]

    print("\nReading a Malay receipt and putting its items into English.")
    try:
        malay = read_document("malay-grocery.png", (ROOT / "samples" / "malay-grocery.png").read_bytes(), settings, ai)
        calls += malay["calls"]
        for field in KEY_FIELDS:
            got = malay["fields"][field]
            line(got["value"].lower() == MALAY[field].lower() or None, LABELS[field], f"{got['value'] or 'empty'} ({got['status']})")
        found = explain(ai, malay["doc_type"], malay["fields"]["seller"]["value"], [i["description"] for i in malay["items"]])
        calls += found.calls
        for item in malay["items"]:
            english, group = found.items.get(item["description"], ("", ""))
            word = next((w for k, w in MALAY_WORDS.items() if k in item["description"].upper()), ("?", ""))
            line((word[0] in english.lower() and group == word[1]) or None, item["description"], f"{english or 'no English name'} | {group or 'no group'}")
        line(len(malay["items"]) == 6 or None, "Items", f"{len(malay['items'])} of 6 read")
        line(bool(found.items), "English names", found.problem or f"category {found.category or 'empty'}, {sum(c['seconds'] for c in found.calls):.1f} s")
    except Exception as exc:
        line(False, "Malay receipt", exc)
    try:
        for m in ai.http.get("/api/ps").json().get("models", []):
            size, gpu = m.get("size") or 0, m.get("size_vram") or 0
            if size:
                print(f"     Memory: {size / 1e9:.1f} GB, {100 * gpu / size:.0f}% on the graphics chip")
    except Exception:
        pass
    print(f"     Whole reading of the first receipt: {seconds} s")
    log = settings.data_dir / "last-check.json"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(json.dumps({"status": status, "calls": calls, "seconds": seconds, "engine": ocr.engine_name()},
                              indent=1, ensure_ascii=False), encoding="utf-8")
    print("\nEverything works. Open START.cmd." if ok else f"\nSomething needs attention. Details: {log}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
