"""Decide which printed amount on a Malaysian receipt is the payable total.

Used as a second opinion, never as the answer on its own: a total is Verified only when
this rule and the image AI choose the same amount. Lines are the upper-case text of
each printed line. Amounts are exact Decimals.
"""
import re
from decimal import Decimal, ROUND_HALF_UP

SEN5 = Decimal("0.05")
MONEY = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d+)[.,](\d{2})(?![\d%])")
SUBTOTAL = re.compile(r"SUB\s*-?T|EXCL|BEFORE|W/O|TAXABLE|JUMLAH KECIL|SUB\s*-?JUMLAH|SEBELUM")
TOTAL = re.compile(r"T[O0]TA[L1I]|JUMLAH|PAYABLE|AMOUNT DUE|AMT DUE|BALANCE DUE|NETT?\b|TO PAY|AMOUNT\b")
NOT_TOTAL = re.compile(r"QTY|QUANTITY|ITEMS?\b|G\.?S\.?T\.?(?! ?INC)|\bTAX|DISC|SAV(E|ING)|CASH|CHANGE"
                       r"|TENDER|ROUNDING|ROUND ADJ|PAID|POINT|S\.?R\b"
                       r"|KUANTITI|BARANG|CUKAI|DISKAUN|JIMAT|TUNAI|PELARASAN|PENGGENAPAN|PEMBUNDARAN")
INCLUSIVE = re.compile(r"INCL|INC\.?\b|WITH GST|ROUNDED|TERMASUK")
PAID = re.compile(r"CASH|TENDER|TUNAI|PAID|VISA|MASTER|CARD|RECEIVED|PAYMENT|\bKAD\b")
TAX = re.compile(r"G\.?S\.?T|TAX|SST|SERVICE|CUKAI")
ROUNDING = re.compile(r"ROUND|PELARASAN|PENGGENAPAN|PEMBUNDARAN")


def _role(line):
    if SUBTOTAL.search(line):
        return "subtotal"
    if re.search(r"CHANGE|BAKI", line):
        return "change"
    if ROUNDING.search(line) and not re.search(r"T[O0]TAL|AMOUNT|JUMLAH", line):
        return "rounding"
    if TOTAL.search(line) and (INCLUSIVE.search(line) or not NOT_TOTAL.search(line)):
        return "total"
    if PAID.search(line):
        return "paid"
    if TAX.search(line):
        return "tax"
    return None


def _amounts(lines):
    """(line number, role, amount). A label alone on a line applies to the next line."""
    out, pending = [], None
    for k, line in enumerate(lines):
        found = [Decimal(a.replace(",", "") + "." + b) for a, b in MONEY.findall(line)]
        role = _role(line)
        if found:
            if (role is None and pending and k - pending[0] == 1 and len(found) == 1
                    and not re.search("[A-Z]{3}", line)):
                role = pending[1]
            out += [(k, role, v) for v in found]
            pending = None
        elif role:
            pending = (k, role)
    return out


def _adds_up(rows):
    """Totals proven by the printed sum: subtotal + every tax, service charge and rounding line below it."""
    last = {}  # the amount at the end of each line
    for k, role, v in rows:
        last[k] = (role, v)
    proven = set()
    for k, (role, sub) in last.items():
        if role != "subtotal" or sub <= 0:
            continue
        added, charges, rounding = Decimal(0), 0, [Decimal(0)]
        for j in sorted(j for j in last if j > k):
            role, v = last[j]
            if role is None and charges and v < SEN5:
                role = "rounding"  # its label was too faint to read
            if role == "tax":
                added, charges = added + v, charges + 1
            elif role == "rounding":
                rounding, charges = [v, -v], charges + 1
            elif charges >= 2:  # one charge alone is the older, weaker "sum" signal
                whole = {sub + added + r for r in rounding}
                # The rounding line is often too faint to read, so the rounded sum counts as well.
                whole.add(((sub + added) / SEN5).quantize(Decimal(1), rounding=ROUND_HALF_UP) * SEN5)
                if v in whole:
                    proven.add(v)
                break
            elif role is not None:
                break
    return proven


def _signals(rows):
    def having(*roles):
        return {v for _, r, v in rows if r in roles and v > 0}
    total, paid, change, sub = having("total"), having("paid"), having("change"), having("subtotal")
    added = having("tax", "rounding")
    values = {v for _, _, v in rows if v > 0}
    others = [v for _, r, v in rows if r not in ("paid", "change")]
    sig, proven = {}, _adds_up(rows)
    for v in values:
        sig[v] = {
            "label": v in total,
            "cash": v in paid or any(p - c == v for p in paid | total for c in change),
            "sum": v in sub or v in proven or any(s + a == v for s in sub for a in added),
            "adds up": v in proven,
            "repeated": len({k for k, _, x in rows if x == v}) >= 2,
            "largest": bool(others) and v == max(others),
        }
    # 5-sen rounding: if 23.26 and 23.25 are both printed, 23.25 is what was payable.
    for v in values:
        if v % SEN5 == 0:
            continue
        r = (v / SEN5).quantize(Decimal(1), rounding=ROUND_HALF_UP) * SEN5
        if r in sig and (sig[r]["label"] or sig[r]["cash"] or any(q == "rounding" and x == r for _, q, x in rows)):
            for name in sig[v]:
                sig[r][name] = sig[r][name] or sig[v][name]
            sig[r]["rounded"] = True
            sig[v] = dict.fromkeys(sig[v], False)
    return sig


def find_total(lines, need=2, lead=2):
    """Return the payable total, or None when the page does not settle it.

    need: signals the winner must have. lead: how many more than the runner-up.
    """
    sig = _signals(_amounts(lines))
    if not sig:
        return None
    proven = [v for v in sig if sig[v].get("adds up") and (sig[v]["label"] or sig[v]["cash"])]
    if len(proven) == 1:
        return proven[0]
    ranked = sorted(sig, key=lambda v: -sum(sig[v].values()))
    best = ranked[0]
    top = sum(sig[best].values())
    second = sum(sig[ranked[1]].values()) if len(ranked) > 1 else None
    if not (sig[best]["label"] or sig[best]["cash"]) or top < need:
        return None
    if second is not None and top - second < lead:
        return None
    if not sig[best]["cash"] and any(s["cash"] and s["label"] for s in sig.values()):
        return None
    return best
