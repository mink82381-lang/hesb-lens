"""Find the dates in a question by rules, in English and Malay. The AI is not asked about time.

A small AI counts months badly ("the last three months"), and a wrong period gives a wrong amount that looks right."""
import calendar
import re
from datetime import date, timedelta

from .values import MONTHS, find_dates

NUMBERS = {w: n for n, w in enumerate("one two three four five six seven eight nine ten eleven twelve".split(), 1)} | {
    w: n for n, w in enumerate("satu dua tiga empat lima enam tujuh lapan sembilan sepuluh sebelas".split(), 1)}
_MONTH = "|".join(sorted((m for m in MONTHS), key=len, reverse=True))
# "may" and "mac" are also ordinary words, so they need a year, or a word such as "in" before them.
_NAMED = re.compile(rf"\b({_MONTH})\b(?:\s*,?\s*((?:19|20)\d\d))?", re.I)
_BEFORE_MONTH = re.compile(r"(?:\b(?:in|for|of|since|from|until|to|and|or|during|between|before|after|vs|versus|with|on|last|this|bulan|pada|dalam|dan|sejak|dari|hingga|sampai)|[,&-])\s*$", re.I)
_YEAR = re.compile(r"(?<![\d.,/-])(?<!rm )(?<!rm)((?:19|20)\d\d)(?![\d/-]|[.,]\d)", re.I)
_COUNT = r"(\d{1,3}|" + "|".join(NUMBERS) + r")"
UNITS = {"day": "day", "hari": "day", "week": "week", "minggu": "week", "month": "month", "bulan": "month", "year": "year", "tahun": "year"}
_UNIT = r"(day|week|month|year|hari|minggu|bulan|tahun)s?"
_LAST = re.compile(rf"\b(?:last|past|previous)\s+{_COUNT}\s+{_UNIT}\b|\b{_COUNT}\s+{_UNIT}\s+(?:lepas|lalu|terakhir)\b", re.I)
_THIS = re.compile(r"\bthis\s+(week|month|year)\b|\b(minggu|bulan|tahun)\s+ini\b", re.I)
_PREVIOUS = re.compile(r"\b(?:last|previous|past)\s+(week|month|year)\b|\b(minggu|bulan|tahun)\s+(?:lepas|lalu)\b", re.I)
_TODAY = re.compile(r"\btoday\b|\bhari\s+ini\b", re.I)
_YESTERDAY = re.compile(r"\byesterday\b|\bsemalam\b|\bkelmarin\b", re.I)
_SINCE = re.compile(r"\b(?:since|sejak|after|selepas|starting|bermula)\b", re.I)
_UNTIL = re.compile(r"\b(?:before|until|till|up\s+to|sebelum)\b", re.I)
_RANGE = re.compile(r"\bbetween\b|\bantara\b|\b(?:from|dari)\b.*\b(?:to|until|till|hingga|sampai|ke)\b|(?:\bto\b|\buntil\b|\bhingga\b|\bsampai\b)", re.I)
_PER = re.compile(r"\b(?:each|every|per|by|setiap|sebulan)\s*$", re.I)


def month(year: int, number: int) -> tuple[date, date]:
    return date(year, number, 1), date(year, number, calendar.monthrange(year, number)[1])


def back(day: date, months: int) -> date:
    n = day.year * 12 + day.month - 1 - months
    return date(n // 12, n % 12 + 1, min(day.day, calendar.monthrange(n // 12, n % 12 + 1)[1]))


def this(unit: str, today: date) -> tuple[date, date]:
    if unit == "week":
        first = today - timedelta(days=today.weekday())
        return first, first + timedelta(days=6)
    return month(today.year, today.month) if unit == "month" else (date(today.year, 1, 1), date(today.year, 12, 31))


def label(start: date | None, end: date | None) -> str:
    text = lambda d: f"{d.day} {d:%B %Y}"
    if start and end:
        if (start, end) == month(start.year, start.month):
            return f"{start:%B %Y}"
        if (start.month, start.day, end.month, end.day) == (1, 1, 12, 31) and start.year == end.year:
            return str(start.year)
        return text(start) if start == end else f"{text(start)} to {text(end)}"
    return f"from {text(start)}" if start else f"up to {text(end)}" if end else "All dates"


def find(question: str, today: date) -> tuple[list[tuple[date | None, date | None]], str]:
    """(periods, the question without them). More than one period means that they are compared."""
    found, rest = [], question  # (place in the question, first day, last day)

    def take(pattern, make, allowed=lambda m: True):
        nonlocal rest
        for m in pattern.finditer(rest):
            if allowed(m) and (days := make(m)):
                found.append((m.start(), *days))
                rest = rest[:m.start()] + " " * (m.end() - m.start()) + rest[m.end():]

    def last(m):
        n, unit = (m[1] or m[3]).lower(), UNITS[(m[2] or m[4]).lower()]
        n = int(n) if n.isdigit() else NUMBERS[n]
        if not n:
            return None
        if unit in ("day", "week"):
            return today - timedelta(days=n * (7 if unit == "week" else 1) - 1), today
        return back(today, n * (12 if unit == "year" else 1)) + timedelta(days=1), today

    def previous(m):
        unit = UNITS[(m[1] or m[2]).lower()]
        first = this(unit, today)[0] - timedelta(days=1)
        return this(unit, first)

    def exact(m):
        days = find_dates(m[0])
        return (days[0], days[0]) if days else None

    def named(m):
        number = MONTHS[m[1].upper()]
        year = int(m[2]) if m[2] else shared or (today.year if number <= today.month else today.year - 1)
        return month(year, number)

    take(re.compile(r"(?<!\d)(?:\d{4}-\d{1,2}-\d{1,2}|\d{1,2}[/.-]\d{1,2}[/.-]\d{2,4})(?!\d)"), exact)
    take(re.compile(rf"(?<!\d)\d{{1,2}}(?:st|nd|rd|th)?\s+(?:of\s+)?(?:{_MONTH})\s*,?\s*(?:19|20)\d\d\b", re.I), exact)
    take(re.compile(rf"(?<!\d)(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({_MONTH})\b", re.I),
         lambda m: next(((d, d) for y in (today.year, today.year - 1) for d in find_dates(f"{m[1]} {m[2]} {y}") if d <= today or y < today.year), None))
    take(_LAST, last)
    take(_THIS, lambda m: this(UNITS[(m[1] or m[2]).lower()], today))
    take(_PREVIOUS, previous)
    take(_TODAY, lambda m: (today, today))
    take(_YESTERDAY, lambda m: (today - timedelta(days=1),) * 2)
    # "January and March 2026": the year written once belongs to both months.
    years = [int(m[2]) for m in _NAMED.finditer(rest) if m[2]]
    shared = years[-1] if len(set(years)) == 1 else None
    take(_NAMED, named, lambda m: m[1].upper() not in ("MAY", "MAC", "MAR", "DIS", "OGO", "DEC", "SEP", "JAN", "JUN", "OCT") or bool(m[2])
         or bool(_BEFORE_MONTH.search(rest[:m.start()])) or m[1][:1].isupper())
    take(_YEAR, lambda m: (date(int(m[1]), 1, 1), date(int(m[1]), 12, 31)))
    found.sort()
    spans = list(dict.fromkeys((a, b) for _, a, b in found))
    if len(spans) == 2 and _RANGE.search(rest):
        return [(min(spans[0][0], spans[1][0]), max(spans[0][1], spans[1][1]))], rest
    if len(spans) == 1:
        lead = question[:found[0][0]]
        if m := _SINCE.search(lead):
            return [(spans[0][0] if m[0].lower() not in ("after", "selepas") else spans[0][1] + timedelta(days=1), None)], _SINCE.sub(" ", rest)
        if m := _UNTIL.search(lead):
            return [(None, spans[0][1] if m[0].lower() not in ("before", "sebelum") else spans[0][0] - timedelta(days=1))], _UNTIL.sub(" ", rest)
    return spans, rest
