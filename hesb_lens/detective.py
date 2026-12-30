"""The receipt detective: warns about receipts that look odd. It never changes an answer.

The same paper photographed twice is found by its printed text, not by comparing pictures: two photos of one paper look
different, and two receipts of one shop look alike. What a second visit to a shop never repeats is the printed time.
"""
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from statistics import median

from .evidence import key
from .values import parse_money

SCHEMA = """
CREATE TABLE IF NOT EXISTS dismissed (
  document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE, warning TEXT NOT NULL, at TEXT NOT NULL,
  PRIMARY KEY (document_id, warning));
"""
TIME = re.compile(r"(?<![\d:.])([01]?\d|2[0-3])\s?:\s?([0-5]\d)(?:\s?:\s?([0-5]\d))?(?!\d)")
ALIKE, SHARED = 0.7, 6   # how much of the numbers and codes must be the same, and at least how many
USUAL, TIMES = 4, 3      # a total is unusual when it is 3 times the middle of at least 4 other receipts of the shop


@dataclass
class Warning:
    kind: str   # copy, future, unusual, energy-<use>, or rule-<number>
    text: str
    other: int = 0  # the document it is compared with

    @property
    def key(self) -> str:
        return f"{self.kind}-{self.other}" if self.other else self.kind


def prints(lines: list[dict]) -> dict:
    """What identifies a paper: its printed numbers and codes, and the time on it."""
    codes, times = set(), set()
    for line in lines:
        text = line["text"].upper()
        times |= {f"{int(m[1]) % 12:02d}:{m[2]}" + (f":{m[3]}" if m[3] else "") for m in TIME.finditer(text)}  # 02:15 PM is 14:15
        for word in re.findall(r"[A-Z0-9][A-Z0-9.,:/\-]*", text):
            word = re.sub(r"[^A-Z0-9]", "", word)
            if len(word) >= 3 and re.search(r"\d", word):
                codes.add(word)
    return {"codes": sorted(codes), "times": sorted(times)}


def same_paper(a: dict, b: dict) -> bool:
    """a, b: from prints()."""
    x, y = set(a["codes"]), set(b["codes"])
    both = len(x & y)
    return bool(set(a["times"]) & set(b["times"])) and both >= SHARED and both / min(len(x), len(y)) >= ALIKE


def _different(a: dict, b: dict) -> list[str]:
    """What the two readings of one paper do not agree on. A changed amount is what a dishonest copy would have."""
    out = []
    if a["total"] and b["total"] and parse_money(a["total"]) != parse_money(b["total"]):
        out.append(f"the total is {a['currency']} {a['total']} here and {b['currency']} {b['total']} there")
    if a["date"] and b["date"] and a["date"] != b["date"]:
        out.append(f"the date is {_day(a['date'])} here and {_day(b['date'])} there")
    return out


def _day(value: str) -> str:
    try:
        return f"{date.fromisoformat(value):%d/%m/%Y}"
    except ValueError:
        return value


def copies(docs: list[dict]) -> dict[int, list[Warning]]:
    """The later one of two documents gets the warning. docs: from Store.for_checks(), oldest first."""
    out, by_time, by_facts = defaultdict(list), defaultdict(list), defaultdict(list)
    for d in docs:
        earlier: dict[int, tuple[dict, str]] = {}
        shop = key(d["seller"])
        for fact, why in ((("day", shop, d["date"], d["total"]) if shop and d["date"] and d["total"] else None, "the same seller, date and total"),
                          (("number", shop, key(d["number"])) if shop and len(d["number"]) >= 4 else None, "the same seller and receipt number")):
            if fact:
                for other in by_facts[fact]:
                    earlier.setdefault(other["id"], (other, why))
                by_facts[fact].append(d)
        for time in d["prints"]["times"]:
            for other in by_time[time]:
                if other["id"] not in earlier and same_paper(d["prints"], other["prints"]) and len(_different(d, other)) < 2:
                    earlier[other["id"]] = (other, "the same printed numbers and time")
            by_time[time].append(d)
        for number, (other, why) in sorted(earlier.items()):
            different = _different(d, other)
            text = f"May be the same paper as receipt {number}: {why}."
            out[d["id"]].append(Warning("copy", text + (f" But {' and '.join(different)}." if different else ""), number))
    return out


def odd(docs: list[dict]) -> dict[int, list[Warning]]:
    out, totals = defaultdict(list), defaultdict(list)
    for d in docs:
        if (amount := parse_money(d["total"])) and key(d["seller"]) and d["doc_type"] != "utility_bill":
            totals[(key(d["seller"]), d["currency"])].append((d["id"], amount))
    for d in docs:
        try:
            if date.fromisoformat(d["date"]) > date.fromisoformat(d["added_at"][:10]):
                out[d["id"]].append(Warning("future", f"The date {_day(d['date'])} is after the day this receipt was added, {_day(d['added_at'][:10])}."))
        except ValueError:
            pass
        amount = parse_money(d["total"])
        others = [a for i, a in totals.get((key(d["seller"]), d["currency"]), []) if i != d["id"]]
        if amount and d["doc_type"] != "utility_bill" and len(others) >= USUAL and amount > TIMES * median(others) and amount > max(others):
            out[d["id"]].append(Warning("unusual", f"{d['currency']} {amount:,.2f} is much more than usual for this shop. The middle of its {len(others)} other receipts is {d['currency']} {median(others):,.2f}."))
    return out
