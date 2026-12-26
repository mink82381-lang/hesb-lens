"""Turn printed text into exact dates and amounts, and back."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

MONTHS = {m: i for i, names in enumerate(
    ["JAN JANUARY JANUARI", "FEB FEBRUARY FEBRUARI", "MAR MARCH MAC", "APR APRIL", "MAY MEI",
     "JUN JUNE", "JUL JULY JULAI", "AUG AUGUST OGOS OGO", "SEP SEPT SEPTEMBER",
     "OCT OCTOBER OKT OKTOBER", "NOV NOVEMBER", "DEC DECEMBER DIS DISEMBER"], 1)
    for m in names.split()}
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
# OCR often drops the space before the time: "25/12/20188:13", "27/06/185:02". A four-digit
# year wins unless a colon follows it ("27/06/2012:30" is 2020 at 12:30).
_YEAR = r"((?:19|20)\d{2}(?!:)|\d{2}(?!\d)|\d{2}(?=\d{1,2}:\d{2}))"
_NUMERIC = re.compile(rf"(?<!\d)(\d{{1,2}})\s?([/.\-])\s?(\d{{1,2}})\s?\2{{1,2}}\s?{_YEAR}")
_ISO = re.compile(r"(?<!\d)((?:19|20)\d{2})\s?([/.\-])\s?(\d{1,2})\s?\2\s?(\d{2}(?=\d{1,2}:\d{2})|\d{1,2}(?!\d))")
_COMPACT = re.compile(r"(?<!\d)((?:19|20)\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?!\d)")
_NAMED = re.compile(rf"(?<!\d)(\d{{1,2}})(?:ST|ND|RD|TH)?[\s/.\-,]*({_MONTH})[A-Z]*[\s/.\-,']*((?:19|20)\d{{2}}|\d{{2}}(?!\d))")
_NAMED_US = re.compile(rf"(?<![A-Z])({_MONTH})[\s.\-]*(\d{{1,2}})(?:ST|ND|RD|TH)?[\s,.\-]+((?:19|20)\d{{2}})")


def _date(y, m, d):
    y = int(y)
    try:
        value = date(y + 2000 if y < 100 else y, int(m), int(d))
    except ValueError:
        return None
    return value if 1990 <= value.year <= 2100 else None


def find_dates(text: str, day_first: bool = True) -> list[date]:
    """Every date printed in the text, in reading order, using one day/month convention."""
    text, found = text.upper(), []
    for m in _ISO.finditer(text):
        found.append((m.start(), _date(m[1], m[3], m[4])))
    for m in _COMPACT.finditer(text):
        found.append((m.start(), _date(m[1], m[2], m[3])))
    for m in _NUMERIC.finditer(text):
        first, second = (m[1], m[3]) if day_first else (m[3], m[1])
        # 12/25/2018 can only be month first, whatever the convention.
        found.append((m.start(), _date(m[4], second, first) or _date(m[4], first, second)))
    for m in _NAMED.finditer(text):
        found.append((m.start(), _date(m[3], MONTHS[m[2]], m[1])))
    for m in _NAMED_US.finditer(text):
        found.append((m.start(), _date(m[3], MONTHS[m[1]], m[2])))
    out = []
    for _, value in sorted((f for f in found if f[1]), key=lambda f: f[0]):
        if value not in out:
            out.append(value)
    return out


def parse_date(text, day_first: bool = True) -> date | None:
    found = find_dates(str(text or ""), day_first)
    return found[0] if found else None


def parse_money(text) -> Decimal | None:
    """'RM 1,234.50' -> 1234.50. Returns None when it is not one clear amount."""
    s = re.sub(r"(?i)RM|MYR|USD|SGD|[$\s]", "", str(text if text is not None else ""))
    negative = s.startswith("-") or s.endswith("-") or (s.startswith("(") and s.endswith(")"))
    s = s.strip("-()+")
    if re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", s):
        s = s.replace(",", "")
    elif re.fullmatch(r"\d+,\d{2}", s):
        s = s.replace(",", ".")
    if not re.fullmatch(r"\d{1,12}(\.\d{1,4})?|\.\d{1,2}", s):
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    return -value if negative else value


def money_text(value: Decimal | None) -> str:
    return "" if value is None else f"{value:.2f}"


def quantity_text(value: Decimal | None) -> str:
    if value is None:
        return ""
    return format(value.normalize(), "f")
