"""What a person really has to look at.

evidence.py judges one answer at a time. This looks at the whole document: numbers that agree with each other prove each other,
and a doubt about something that no report needs must not stop a receipt whose shop, date, total and items are clear.
Nothing is hidden: a small doubt keeps its mark and its reason on the page and in Excel.
"""
import re
from decimal import Decimal

from . import total_check
from .evidence import amounts, CORRECTED, ENDING, NO_AMOUNT, NOT_PROVEN, NOT_BESIDE, OTHER_NAME, REVIEW, RIVAL, SHIFTED, UNPRINTED, VERIFIED
from .values import money_text, parse_money

KEY_FIELDS = ("seller", "date", "total")
SMALL = {"address", "number", "subtotal", "tax"}   # none of these is added up or grouped in a report
SURE = (VERIFIED, "Confirmed")
SEN = Decimal("0.05")
PAGE_GIVES = "The page check gives this amount."
SUGGESTS = "The page check suggests"
START = re.compile(r"SUB\s*-?\s*T(?:O?TA?L|TL)|JUMLAH KECIL|SUB\s*-?JUMLAH|(?:CARRIED|BROUGHT) FORWARD")
LESS = re.compile(r"[-~\u2212\u2013]\s*(?:RM|S?\$)?\s*[\d,]+[.,]\d\d(?!.*\d)|\([^()\d]*[\d,]+[.,]\d\d\)\s*$|DISC|DISKAUN|VOUCHER|REBAT|\bLESS\b")
INSIDE = re.compile(r"INCL|INC\.?\b|TERMASUK")


def _money(fields: dict, name: str) -> Decimal | None:
    return parse_money(fields[name]["value"]) if name in fields else None


def cash_minus_change(lines: list[dict]) -> set[Decimal]:
    """What was paid less the change that was given back: the total, printed by the till in another way."""
    texts = [line["text"].upper() for line in lines]
    rows = [(role, v) for _, role, v in total_check._amounts(texts)]
    paid, change = ({v for role, v in rows if role == r and v > 0} for r in ("paid", "change"))
    both = [amounts(t) for t in texts if re.search(r"TENDER.*CHANGE|TUNAI.*BAKI", t)]  # "Tendered: 10.00 Change: 6.45"
    return {p - c for p in paid for c in change if p > c} | {b[0] - b[1] for b in both if len(b) == 2 and b[0] > b[1]}


def printed_sums(lines: list[dict]) -> set[Decimal]:
    """Totals reached by adding up the printed lines below a subtotal: 77.00 - 7.70 discount + 5.54 GST = 74.84.

    The label of a discount, a charge or a tax may be misread. Its amount is enough, because one wrong or missed amount breaks the sum.
    When the sum goes on after a total (net amount, then service charge, then grand total), only the last one counts."""
    texts, out = [line["text"].upper() for line in lines], set()
    for k, text in enumerate(texts):
        if not START.search(text) or not amounts(text):
            continue
        so_far, added, reached, at = [amounts(text)[-1]], 0, None, k
        for j in range(k + 1, min(k + 12, len(texts))):
            line, found = texts[j], amounts(texts[j])
            if lines[j]["page"] != lines[k]["page"]:
                break
            if not found:
                continue
            v = found[-1]
            if v in so_far:
                if added and v > 0:
                    reached, so_far, at = v, [v], j
                continue
            role = total_check._role(line)
            if role in ("paid", "change") and not re.search(r"THANK|TERIMA KASIH|DISC", line):
                break
            if role == "total" and reached is None:
                break  # a total that the lines above it do not explain
            if role == "total" and v != reached:
                reached = None
                break
            if role == "tax" and INSIDE.search(line) or v == 0:
                continue
            step = [-v] if LESS.search(line) else [v, -v] if role == "rounding" else [v]
            so_far, added = [s + x for s in so_far for x in step], added + 1
        if reached is not None and not any(role == "total" and v > reached for n, role, v in total_check._amounts(texts) if n > at):
            out.add(reached)
    return out


def _signs(total: Decimal, fields: dict, items: list[dict], lines: list[dict]) -> set[str]:
    """Independent signs that this amount is the total."""
    rows = [(n, role, v) for n, role, v in total_check._amounts([line["text"].upper() for line in lines])]
    signs = set()
    if any(role == "total" and v == total for _, role, v in rows) or any("TOTAL AMOUNT DUE" in line["text"].upper() and total in amounts(line["text"]) for line in lines):
        signs.add("label")
    if total in cash_minus_change(lines):
        signs.add("cash")
    every = [(n, v) for n, line in enumerate(lines) for v in amounts(line["text"])]
    if len({n for n, v in every if v == total}) >= 3 and total == max(v for _, v in every):
        signs.add("repeated")
    tax, subtotal = _money(fields, "tax") or Decimal(0), _money(fields, "subtotal")
    parts = [parse_money(i["amount"]) for i in items]
    sums = [sum(parts, Decimal(0))] if len(parts) > 1 and None not in parts else []
    if subtotal and tax:
        sums.append(subtotal + tax)
    # The till rounds to 5 sen, so 32.68 is paid as 32.70.
    near = lambda x: x == total or (total % SEN == 0 and abs(x - total) < Decimal("0.03"))
    if any(near(s) or near(s + tax) for s in sums[:1]) or any(near(s) for s in sums[1:]):
        signs.add("sum")
    if total in printed_sums(lines):
        signs.add("sum")
    return signs


def settle_total(fields: dict, items: list[dict], lines: list[dict]) -> None:
    """Accept a total that the page proves in two ways, or offer the one that the till paid out."""
    f = fields.get("total")
    total = _money(fields, "total")
    if f and f["status"] == VERIFIED and f["source"] == "ai" and len(paid := printed_sums(lines) & cash_minus_change(lines)) == 1 and total not in paid:
        f.update(status=REVIEW, reason=f"The till was paid {money_text(paid.pop())}, and the lines below the subtotal add up to it.")
    if not f or f["status"] != REVIEW or f["source"] != "ai" or not total or total <= 0:
        return
    if UNPRINTED in f["reason"]:
        given = cash_minus_change(lines)
        if len(given) == 1 and total not in given:
            f.update(value=money_text(given.pop()), reason=f"The cash less the change gives this amount. The AI read {f['proposed']}, which is not printed.")
        return
    if f["reason"].startswith((NOT_PROVEN, PAGE_GIVES, SUGGESTS)):
        signs = _signs(total, fields, items, lines)
        if len(signs) >= 2 and (f["reason"].startswith(NOT_PROVEN) or "cash" in signs):  # the AI read something else, so the till must say it too
            words = {"label": "it is printed as the total", "cash": "the cash less the change gives it", "sum": "the other amounts add up to it",
                     "repeated": "it is the largest amount and printed at least three times"}
            if signs == {"cash", "repeated"} or signs == {"label", "repeated"}:
                return  # both are only the same number printed again
            text = " and ".join(words[s] for s in ("label", "cash", "sum", "repeated") if s in signs)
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


def settle_small(fields: dict, items: list[dict]) -> None:
    """Take the mark from a small doubt that the other numbers of the document answer, so that a mark means something.

    On 54 practice receipts and 6 of the owner, every doubt of these kinds was about a right answer (28 of 28)."""
    seller, total, tax, subtotal = fields.get("seller"), _money(fields, "total"), _money(fields, "tax"), _money(fields, "subtotal")
    if seller and seller["status"] == REVIEW and _small("seller", seller):
        seller["status"] = VERIFIED
    sure = lambda name: name in fields and fields[name]["status"] in SURE
    near = lambda x, y: x == y or (total % SEN == 0 and abs(x - y) < Decimal("0.03"))
    if total and tax and subtotal and sure("total") and near(subtotal + tax, total):
        for name, other in (("tax", "subtotal"), ("subtotal", "tax")):
            if fields[name]["status"] == REVIEW and UNPRINTED in fields[name]["reason"] and (sure(other) or items_proven(fields, items)):
                fields[name].update(status=VERIFIED, reason="The subtotal and the tax add up to the total.")
    if items_proven(fields, items) and not any(i["reason"] == SHIFTED for i in items):
        for i in items:
            if i["status"] == REVIEW and i["description"].strip() and i["reason"] in (NO_AMOUNT, NOT_BESIDE, OTHER_NAME):
                i.update(status=VERIFIED, reason="All items together add up to the total.")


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
    rows = {n for n, i in enumerate(items) if i["status"] == REVIEW and not bill  # the lines of a bill are parts of its charges, and nothing adds them up
            and not (i["reason"] != SHIFTED and i["description"].strip() and (proven or parse_money(i["amount"]) == 0))}
    rows |= {n for n, i in enumerate(items) if i.get("doubt") and not bill}  # the meaning is in doubt, see understand.py
    return names, rows


def needs_person(fields: dict, items: list[dict], doc_type: str = "receipt") -> bool:
    return any(stops(fields, items, doc_type))
