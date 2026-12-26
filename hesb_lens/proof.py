"""What a person really has to look at.

evidence.py judges one answer at a time. This looks at the whole document: numbers that agree with each other prove each other,
and a doubt about something that no report needs must not stop a receipt whose shop, date, total and items are clear.
Nothing is hidden: a small doubt keeps its mark and its reason on the page and in Excel.
"""
from decimal import Decimal

from . import total_check
from .evidence import CORRECTED, ENDING, NOT_PROVEN, REVIEW, RIVAL, UNPRINTED, VERIFIED
from .values import money_text, parse_money

KEY_FIELDS = ("seller", "date", "total")
SMALL = {"address", "number", "subtotal", "tax"}   # none of these is added up or grouped in a report
SURE = (VERIFIED, "Confirmed")
SEN = Decimal("0.05")
PAGE_GIVES = "The page check gives this amount."


def _money(fields: dict, name: str) -> Decimal | None:
    return parse_money(fields[name]["value"]) if name in fields else None


def cash_minus_change(lines: list[dict]) -> set[Decimal]:
    """What was paid less the change that was given back: the total, printed by the till in another way."""
    rows = [(role, v) for _, role, v in total_check._amounts([line["text"].upper() for line in lines])]
    paid, change = ({v for role, v in rows if role == r and v > 0} for r in ("paid", "change"))
    return {p - c for p in paid for c in change if p > c}


def _signs(total: Decimal, fields: dict, items: list[dict], lines: list[dict]) -> set[str]:
    """Independent signs that this amount is the total."""
    rows = [(n, role, v) for n, role, v in total_check._amounts([line["text"].upper() for line in lines])]
    signs = set()
    if any(role == "total" and v == total for _, role, v in rows):
        signs.add("label")
    if total in cash_minus_change(lines):
        signs.add("cash")
    tax, subtotal = _money(fields, "tax") or Decimal(0), _money(fields, "subtotal")
    parts = [parse_money(i["amount"]) for i in items]
    sums = [sum(parts, Decimal(0))] if len(parts) > 1 and None not in parts else []
    if subtotal and tax:
        sums.append(subtotal + tax)
    # The till rounds to 5 sen, so 32.68 is paid as 32.70.
    near = lambda x: x == total or (total % SEN == 0 and abs(x - total) < Decimal("0.03"))
    if any(near(s) or near(s + tax) for s in sums[:1]) or any(near(s) for s in sums[1:]):
        signs.add("sum")
    return signs


def settle_total(fields: dict, items: list[dict], lines: list[dict]) -> None:
    """Accept a total that the page proves in two ways, or offer the one that the till paid out."""
    f = fields.get("total")
    total = _money(fields, "total")
    if not f or f["status"] != REVIEW or f["source"] != "ai" or not total or total <= 0:
        return
    if UNPRINTED in f["reason"]:
        given = cash_minus_change(lines)
        if len(given) == 1 and total not in given:
            f.update(value=money_text(given.pop()), reason=f"The cash less the change gives this amount. The AI read {f['proposed']}, which is not printed.")
        return
    if f["reason"].startswith(NOT_PROVEN) or f["reason"].startswith(PAGE_GIVES):
        signs = _signs(total, fields, items, lines)
        if len(signs) >= 2 and (f["reason"].startswith(NOT_PROVEN) or "cash" in signs):  # the AI read something else, so the till must say it too
            words = {"label": "it is printed as the total", "cash": "the cash less the change gives it", "sum": "the other amounts add up to it"}
            text = " and ".join(words[s] for s in ("label", "cash", "sum") if s in signs)
            read = f" The AI first read: {f['proposed']}" if f["proposed"] and parse_money(f["proposed"]) != total else ""
            f.update(status=VERIFIED, reason=f"{text[0].upper()}{text[1:]}.{read}")


def items_proven(fields: dict, items: list[dict]) -> bool:
    """All item amounts together give a total that is itself certain. A wrong or a missed amount would break the sum."""
    total, parts = _money(fields, "total"), [parse_money(i["amount"]) for i in items]
    if not parts or None in parts or total is None or fields["total"]["status"] not in SURE:
        return False
    given, tax, subtotal = sum(parts, Decimal(0)), _money(fields, "tax"), _money(fields, "subtotal")
    targets = {total}
    if tax:
        targets.add(total - tax)
    if subtotal is not None and fields["subtotal"]["status"] in SURE:
        targets.add(subtotal)
    return given in targets or (total % SEN == 0 and abs(given - total) < Decimal("0.03"))


def _small(name: str, f: dict) -> bool:
    if name in SMALL:
        return True
    return name == "seller" and bool(f["value"]) and any(x in f["reason"] for x in (CORRECTED, ENDING, RIVAL))


def stops(fields: dict, items: list[dict], doc_type: str = "receipt") -> tuple[set[str], set[int]]:
    """The fields and the items (by place) that a person must look at before this document can be approved."""
    bill = doc_type == "utility_bill"  # a bill is kept because of its details, so all of them count
    names = {k for k in KEY_FIELDS if k not in fields or fields[k]["status"] not in SURE}
    names |= {k for k, f in fields.items() if f["status"] == REVIEW}
    names = {k for k in names if k not in fields or bill and k in fields and k not in SMALL or not _small(k, fields[k])}
    proven = items_proven(fields, items)
    rows = {n for n, i in enumerate(items) if i["status"] == REVIEW
            and not (i["description"].strip() and (proven or parse_money(i["amount"]) == 0))}
    return names, rows


def needs_person(fields: dict, items: list[dict], doc_type: str = "receipt") -> bool:
    return any(stops(fields, items, doc_type))
