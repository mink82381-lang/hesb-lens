"""Check each proposed answer against the text printed on the page.

Every answer ends as one of three statuses, always with a reason a person can read:
    Verified      the image AI's answer is also printed on the page, in the right role
    Needs review  there is an answer, but the page does not settle it
    Not found     nothing was found
The rules never change an answer and never delete one.
"""
import re
from dataclasses import dataclass
from decimal import Decimal

from rapidfuzz import fuzz

from .total_check import MONEY, find_total
from .values import find_dates, parse_date, parse_money

VERIFIED, REVIEW, MISSING = "Verified", "Needs review", "Not found"
STRONG, WEAK = 90, 75
NOT_PROVEN = "Printed on the page, but the page does not prove it is the total."
DAY_MONTH = "Day and month may be the wrong way round."
MORE_DATES = "More than one date is printed on the page."
UNPRINTED = "not found in the printed text"
CORRECTED = "Corrected from the printed text."
ENDING = "The company ending was read as"
WITH_TIME = "Printed with the time of the sale."
RIVAL = "A company name is also printed:"
NO_AMOUNT = "This amount was not found in the printed text."
NOT_BESIDE = "The amount is printed, but not next to this name."
OTHER_NAME = "This amount is on a line with another name."
ZERO = "The amount is zero, so this may not be an item."
SHIFTED = "Another item's amount is printed on this line."
MINUS_REASON = "A minus sign is printed on this line. Check if the amount is negative."


@dataclass
class Finding:
    status: str
    reason: str
    lines: tuple = ()       # indexes of the printed lines used as evidence
    score: float | None = None


def key(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text).upper())


def _digits(text) -> str:
    return re.sub(r"\D", "", str(text))


def check_text(value: str, lines: list[dict], max_span: int, need: int = 4) -> Finding:
    """Sellers and addresses: small letter differences are allowed, digit differences are not."""
    wanted = key(value)
    if not wanted:
        return Finding(MISSING, "Nothing was found for this field.")
    digits = _digits(value)
    keys = [key(line["text"]) for line in lines]
    best = None
    for start in range(len(lines)):
        joined = ""
        for end in range(start, min(start + max_span, len(lines))):
            joined += keys[end]
            if not keys[end]:
                continue
            if len(joined) < 0.6 * len(wanted):
                continue
            # When the printed part is shorter than the answer, compare the whole of both.
            if len(joined) >= len(wanted):
                match = fuzz.partial_ratio_alignment(wanted, joined)
                score = match.score
                # Only the digits inside the matching stretch count, not digits printed nearby.
                stretch = joined[max(0, match.dest_start - 1):match.dest_end + 1]
            else:
                score, stretch = fuzz.ratio(wanted, joined), joined
            same_digits = not digits or digits in _digits(stretch)
            rank = (same_digits and score >= STRONG, score, -(end - start))
            if best is None or rank > best[0]:
                best = (rank, score, same_digits, tuple(range(start, end + 1)))
    if best is None or best[1] < WEAK:
        return Finding(REVIEW, "This was not found in the printed text.", score=best[1] if best else None)
    _, score, same_digits, used = best
    if score >= STRONG and same_digits:
        if len(wanted) < need:
            return Finding(REVIEW, "Too short to check safely.", used, score)
        return Finding(VERIFIED, "Matches the printed text.", used, score)
    if not same_digits:
        return Finding(REVIEW, "The numbers in it differ from the printed text.", used, score)
    return Finding(REVIEW, "Close to the printed text, but not the same.", used, score)


def check_code(value: str, lines: list[dict]) -> Finding:
    """Receipt and account numbers: every character must match."""
    wanted = key(value)
    if not wanted:
        return Finding(MISSING, "Nothing was found for this field.")
    for i, line in enumerate(lines):
        # Compare whole printed words, so that 1234 is not "found" inside 91234.
        words = [key(w) for w in re.split(r"[\s:#]+", line["text"]) if key(w)]
        for a in range(len(words)):
            for b in range(a + 1, min(a + 5, len(words)) + 1):
                if "".join(words[a:b]) == wanted:
                    if len(wanted) < 4:
                        return Finding(REVIEW, "Too short to check safely.", (i,))
                    return Finding(VERIFIED, "Every character matches the printed text.", (i,))
    for i, line in enumerate(lines):
        if len(wanted) >= 4 and wanted in key(line["text"]):
            return Finding(REVIEW, "Printed as part of a longer number or word.", (i,))
    return Finding(REVIEW, "This exact number was not found in the printed text.")


NOT_THE_DATE = re.compile(r"DUE|EXPIR|VALID|EXCHANGE|RETURN|BEFORE|UNTIL|MEMBER|PERIOD|TEMPOH|SEBELUM|LUPUT|TAMAT")


CLOCK = re.compile(r"(?<!\d)(?:[01]?\d|2[0-3])[:.][0-5]\d(?:[:.][0-5]\d)?(?!\d)")


def _printed_with_time(wanted, seen: dict, lines: list[dict]) -> bool:
    """The till prints the time next to the date of the sale. A date with two digits for the year can be read in two ways, so it does not count."""
    timed = {d for d, where in seen.items() for i in where if CLOCK.search(re.sub(r"\d{1,2}[./-]\d{1,2}[./-]\d{2,4}", " ", lines[i]["text"]))}
    return timed == {wanted} and any(str(wanted.year) in lines[i]["text"] for i in seen[wanted])


def check_date(value: str, lines: list[dict], day_first: bool = True, label: re.Pattern | None = None) -> Finding:
    wanted = parse_date(value, day_first)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    if wanted is None:
        return Finding(REVIEW, "This is not a complete date.")
    seen, swapped = {}, ()
    for i, line in enumerate(lines):
        for d in find_dates(line["text"], day_first):
            seen.setdefault(d, []).append(i)
        if wanted in find_dates(line["text"], not day_first):
            swapped = (i,)
    if wanted not in seen:
        if swapped:
            return Finding(REVIEW, DAY_MONTH, swapped)
        return Finding(REVIEW, "This date was not found in the printed text.")
    used = tuple(seen[wanted][:1])
    if label is not None:
        if any(label.search(lines[j]["text"].upper()) for i in seen[wanted] for j in (i, max(0, i - 1))):
            return Finding(VERIFIED, "Printed next to the matching label.", used)
        return Finding(REVIEW, "Printed on the page, but without a clear label.", used)
    rivals = [d for d, where in seen.items() if d != wanted
              and not all(NOT_THE_DATE.search(lines[i]["text"].upper()) for i in where)]
    if all(NOT_THE_DATE.search(lines[i]["text"].upper()) for i in seen[wanted]):
        return Finding(REVIEW, "This looks like a due, expiry or return date.", used)
    if rivals and not _printed_with_time(wanted, seen, lines):
        return Finding(REVIEW, MORE_DATES, used)
    return Finding(VERIFIED, WITH_TIME if rivals else "The only document date printed on the page.", used)


WHOLE = re.compile(r"(?<![A-Z])(?:RM|MYR|[A-Z]{0,2}\$|USD|SGD|€|£)\s*(\d{1,3}(?:,\d{3})+|\d+)(?![\d%]|[.,]\d)")


CENTS = re.compile(r"(?<![\w.])\.(\d\d)(?![\d.])")


def amounts(text: str) -> list[Decimal]:
    """Amounts with cents, also without the zero before them (.21), and whole ones that carry a currency: $4060, RM 325."""
    return ([Decimal(a.replace(",", "") + "." + b) for a, b in MONEY.findall(text)]
            + [Decimal(a.replace(",", "") + ".00") for a in WHOLE.findall(text.upper())]
            + [Decimal("0." + a) for a in CENTS.findall(text)])


def _printed(value: Decimal, lines) -> tuple:
    return tuple(i for i, line in enumerate(lines) if abs(value) in amounts(line["text"]))


def page_total(lines: list[dict]) -> Decimal | None:
    """The total that the page itself proves, whatever the AI says."""
    return find_total([line["text"].upper() for line in lines])


def check_total(value: str, lines: list[dict]) -> Finding:
    wanted = parse_money(value)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    if wanted is None:
        return Finding(REVIEW, "This is not a clear amount.")
    where = _printed(wanted, lines)
    decided = page_total(lines)
    if not where:
        hint = f" The page check suggests {decided:.2f}." if decided is not None else ""
        return Finding(REVIEW, NO_AMOUNT + hint,
                       _printed(decided, lines)[-1:] if decided is not None else ())
    labelled = [i for i in where if re.search(r"T[O0]TAL|JUMLAH|PAYABLE|AMOUNT|DUE|NET", lines[i]["text"].upper())]
    used = tuple((labelled or list(where))[-1:])
    if decided is None:
        return Finding(REVIEW, NOT_PROVEN, used)
    if decided != wanted:
        return Finding(REVIEW, f"The page check suggests {decided:.2f} instead.", used)
    return Finding(VERIFIED, "The image AI and the page check agree on this total.", used)


def check_labelled_money(value: str, lines: list[dict], label: re.Pattern) -> Finding:
    """Subtotal, tax and similar: the amount must sit on, or just below, its own label."""
    wanted = parse_money(value)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    if wanted is None:
        return Finding(REVIEW, "This is not a clear amount.")
    where = _printed(wanted, lines)
    if not where:
        return Finding(REVIEW, NO_AMOUNT)
    for i in where:
        if label.search(lines[i]["text"].upper()):
            return Finding(VERIFIED, "Printed next to the matching label.", (i,))
    for i in where:
        above = lines[i - 1]["text"].upper() if i else ""
        if label.search(above) and not amounts(above) and not re.search("[A-Z]{3}", lines[i]["text"].upper()):
            return Finding(VERIFIED, "Printed next to the matching label.", (i - 1, i))
    return Finding(REVIEW, "Printed on the page, but without a clear label.", where[:1])


WORD = re.compile(r"[^\W\d_]{3}")
MINUS = re.compile(r"(?<![\w-])-\s?\d")
OWN_NAME = re.compile(r"[A-Z]{3,}")
NOT_A_NAME = {"PCS", "PKT", "UNIT", "QTY", "EACH", "DISC", "DISCOUNT", "MYR", "GST", "SST", "NOS", "BTL", "BOX", "SET", "PACK"}


# Lines of the sums below the items. Every word must be one of these, so TOTAL QUARTZ 5W-30 and CASH BOOK stay items.
SUM_WORDS = set("TOTAL SUBTOTAL JUMLAH PAYABLE GST SST TAX TAXES TAXABLE CUKAI ROUNDING ROUNDED PEMBUNDARAN PELARASAN CASH TUNAI CHANGE BAKI "
                "TENDER TENDERED SUPPLIES".split())
WITH_SUMS = SUM_WORDS | set("SUB GRAND NET NETT GROSS KECIL BESAR PERLU DIBAYAR AMOUNT AMT AMAUN DUE SALE SALES SUPPLY SUMMARY SERVICE VAT INC INCL "
                            "INCLUSIVE INCLUDING EXC EXCL EXCLUSIVE EXCLUDING OF WITH BEFORE AFTER TO PAY RM MYR SR ZR ZRL BILL ITEM ITEMS QTY ROUND "
                            "ADJ ADJUSTMENT BALANCE PAID PAYMENT BAYARAN".split())


def sum_line(name: str) -> bool:
    """Is this the name of a total, tax, rounding or payment line instead of an item?"""
    words = re.findall(r"[^\W\d_]+", name.upper())
    return bool(SUM_WORDS.intersection(words)) and WITH_SUMS.issuperset(words)


def _multiplied(before: Decimal, amount: Decimal) -> bool:
    """Some shops print the price without tax and the amount with it: 6% or 10% GST and SST, 8% service tax."""
    return abs(before - amount) <= Decimal("0.02") or any(abs(before * rate - amount) <= Decimal("0.03") for rate in map(Decimal, ("1.06", "1.08", "1.10")))


def check_item(item: dict, lines: list[dict]) -> Finding:
    """An item is Verified when its name and amount are printed close together and the sum works."""
    amount, qty, price = (parse_money(item.get(k)) for k in ("amount", "quantity", "unit_price"))
    name = key(item.get("description", ""))
    if amount is None or not name:
        return Finding(REVIEW, "The name or the amount is missing.")
    if qty is not None and price is not None and not _multiplied(qty * price, amount):
        return Finding(REVIEW, f"{qty.normalize():f} x {price:.2f} does not equal {amount:.2f}.")
    where = _printed(amount, lines)
    if not where:
        return Finding(REVIEW, NO_AMOUNT)
    if not WORD.search(str(item["description"]).upper()):
        return Finding(REVIEW, "This looks like a code or a number, not an item name.", where[:1])
    if amount == 0:
        return Finding(REVIEW, ZERO, where[:1])
    best = (0, 0, 0, 0)
    for i in where:
        for j in range(max(0, i - 3), min(len(lines), i + 2)):
            printed = key(lines[j]["text"])
            if len(printed) < 3:
                continue
            if len(printed) >= len(name):
                score = fuzz.partial_ratio(name, printed)
            else:  # a long name printed over two lines
                score = fuzz.partial_ratio(name, printed + key(lines[min(j + 1, len(lines) - 1)]["text"]))
            best = max(best, (score, -abs(i - j), i, j))
    if best[0] >= 85:
        row, at = lines[best[2]]["text"].upper(), best[2]
        if amount > 0 and MINUS.search(row):
            return Finding(REVIEW, MINUS_REASON, (at,), best[0])
        other = [w for w in OWN_NAME.findall(row) if w not in NOT_A_NAME and fuzz.partial_ratio(key(w), name) < 75]
        if best[3] < at and len(other) >= 2:
            return Finding(REVIEW, OTHER_NAME, (at,), best[0])
        return Finding(VERIFIED, "The name and amount are printed together.", (best[2],), best[0])
    return Finding(REVIEW, NOT_BESIDE, where[:1], best[0])


HEADER = re.compile(r"\b(?:QTY|DESC\w*|PRICE|AMOUNT|AMT|CODE|ITEM)\b")


def names_below(items: list[dict], lines: list[dict]) -> dict[int, str]:
    """{item: name} for items whose name is only the shop's code: '2 D15 8.90 17.80' with THAI ICE TEA on the next line.

    Other shops print the name above the code, so the line above must not be a free name."""
    out, used = {}, {key(i.get("description", "")) for i in items}
    for n, item in enumerate(items):
        code, amount = str(item.get("description", "")).strip().upper(), parse_money(item.get("amount"))
        if WORD.search(code) or not re.fullmatch(r"(?=.*\d)[A-Z0-9-]{2,}", code) or amount is None:
            continue
        at = [i for i in _printed(amount, lines) if code in lines[i]["text"].upper().split()]
        if len(at) != 1 or not 0 < at[0] < len(lines) - 1:
            continue
        above, below = (lines[at[0] + d]["text"].strip() for d in (-1, 1))
        free = WORD.search(above.upper()) and not amounts(above) and not HEADER.search(above.upper()) and key(above) not in used
        if free or not WORD.search(below.upper()) or amounts(below) or sum_line(below) or HEADER.search(below.upper()) or key(below) in used:
            continue
        out[n] = below
        used.add(key(below))
    return out


def shifted(items: list[dict], lines: list[dict]) -> dict[int, int]:
    """{item: line} for items that carry each other's amounts. The sum of the document stays right, so only the lines show it.

    A long name that was read as two items moves every amount after it by one."""
    given, out = [parse_money(i.get("amount")) for i in items], {}
    for n, item in enumerate(items):
        name = key(item.get("description", ""))
        if len(name) < 5 or given[n] is None:
            continue
        score, at = max(((fuzz.partial_ratio(name, k), -j) for j, line in enumerate(lines) if len(k := key(line["text"])) >= len(name) - 1), default=(0, 0))
        printed = amounts(lines[-at]["text"]) if score >= 88 else []
        if printed and given[n] not in printed and printed[-1] != parse_money(item.get("unit_price")) and printed[-1] in given[:n] + given[n + 1:]:
            out[n] = -at
    return out if len(out) > 1 else {}
