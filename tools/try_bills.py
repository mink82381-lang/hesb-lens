"""Score the bill reader on bills with known answers.

    python tools/try_bills.py samples/electricity-office.zip            the real AI reads them
    python tools/try_bills.py samples/electricity-office.zip --given    the right answers are given, to test only the checks
    python tools/try_bills.py samples/electricity-office.zip --wrong    wrong numbers from the same page are given: none may be Verified

The answers are in the CSV file beside the ZIP.
"""
import csv
import re
import sys
import zipfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hesb_lens import pipeline  # noqa: E402
from hesb_lens.ai import PAGE_FIELDS, UTILITY_FIELDS, LocalAI  # noqa: E402
from hesb_lens.config import load  # noqa: E402
from hesb_lens.evidence import key  # noqa: E402
from hesb_lens.values import parse_money  # noqa: E402


class Given:
    """Answers with the known truth instead of reading the picture."""
    def __init__(self, truth):
        self.truth, self.calls = truth, []

    def read_page(self, image, other_size=False, want=None):
        return {**{k: self.truth.get(k, "") for k in PAGE_FIELDS}, "doc_type": "utility_bill", "currency": "MYR", "items": []}

    def read_utility(self, image):
        return {k: self.truth.get(k, "") for k in UTILITY_FIELDS}


def wrong_numbers(lines, truth) -> list[str]:
    """Every other number on the page that somebody could take for the energy used."""
    used = parse_money(truth["usage_kwh"]) if truth["usage_kwh"] else pipeline.thermal(truth["thermal_usage"])[0]
    found = {n for line in lines for n in re.findall(r"(?<![\d.,/-])\d[\d,]*(?:\.\d+)?(?![\d/-])", line["text"])}
    return sorted(n for n in found if (v := parse_money(n)) is not None and v != used and v > 1)


def main(path: Path, how: str) -> None:
    settings = load()
    with open(path.with_suffix(".csv"), encoding="utf-8") as f:
        truths = {r.pop("file"): r for r in csv.DictReader(f)}
    with zipfile.ZipFile(path) as z:
        files = [(n, z.read(n)) for n in sorted(truths)]
    prepared = lambda item: pipeline.prepare(*item, settings)
    prepared(files[0])  # loads the text reader once
    with ThreadPoolExecutor(3 if how else 1) as pool:
        ready = list(pool.map(prepared, files))
    right, verified, bad, seconds = Counter(), Counter(), [], []
    for (name, data), ahead in zip(files, ready):
        truth = truths[name]
        if how == "--wrong":
            for n in wrong_numbers(ahead["lines"], truth):
                right["tried"] += 1
                unit = pipeline.thermal(truth.get("thermal_usage", ""))[1]
                if (pipeline.check_thermal(f"{n} {unit}", ahead["lines"]) if unit else pipeline.check_usage(n, ahead["lines"])).status == "Verified":
                    bad.append(f"{name}: {n} {unit or 'kWh'} was Verified")
            continue
        found = pipeline.read_document(name, data, settings, Given(truth) if how else LocalAI(settings), prepared=ahead)
        seconds.append(found["seconds"])
        for k, wanted in truth.items():
            f = found["fields"].get(k, {"value": "", "status": "Not found", "reason": "The page was not seen as a bill."})
            same = key(f["value"]) == key(wanted) or parse_money(f["value"]) is not None and parse_money(f["value"]) == parse_money(wanted)
            right[k] += same
            verified[k] += f["status"] == "Verified"
            if not same or f["status"] == "Needs review":
                bad.append(f"{name} {k}: {f['value'] or 'nothing'} ({f['status']}, {f['reason']})" + ("" if same else f"  right: {wanted or 'nothing'}"))
    if how == "--wrong":
        print(f"{right['tried']} wrong numbers tried, {len(bad)} Verified")
    else:
        print(f"{len(files)} bills, {sorted(seconds)[len(seconds) // 2]:.1f} s each (median)")
        for k in next(iter(truths.values())):
            print(f"  {k:18} right {right[k]:3} of {len(files)}   Verified {verified[k]:3}")
    print("\n".join(bad))


if __name__ == "__main__":
    if sys.argv[2:] not in ([], ["--given"], ["--wrong"]) or len(sys.argv) < 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), sys.argv[2] if len(sys.argv) > 2 else "")
