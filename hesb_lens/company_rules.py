"""Rules of the company, such as "Staff meals: at most RM 50". Ordinary code checks them against the stored answers.

A broken rule is a warning. It never changes an answer and never sends a receipt to review."""
import re
from datetime import date

from .asking import is_item
from .detective import Warning
from .understand import GROUPS
from .values import parse_money

EVERY = -1  # the rule is for all folders (0 is "no folder")
SCHEMA = """
CREATE TABLE IF NOT EXISTS rules (
  id INTEGER PRIMARY KEY AUTOINCREMENT, folder_id INTEGER NOT NULL DEFAULT -1, kind TEXT NOT NULL, value TEXT NOT NULL, created_at TEXT NOT NULL,
  UNIQUE (folder_id, kind, value));
"""
KINDS = {"most": "Highest total", "words": "Items not allowed", "group": "Item group not allowed", "weekend": "No receipts from Saturday or Sunday",
         "age": "Oldest receipt, in days"}


def clean(kind: str, value: str) -> tuple[str, str]:
    """(the value to store, what is wrong with it)"""
    value = re.sub(r"\s+", " ", value).strip()[:200]
    if kind == "most":
        amount = parse_money(value)
        return (f"{amount:.2f}", "") if amount and amount > 0 else ("", "Type the highest total as an amount, for example 50.")
    if kind == "words":
        words = list(dict.fromkeys(w.strip().lower() for w in value.split(",") if len(w.strip()) >= 2))
        return (", ".join(words), "") if words else ("", "Type the items that are not allowed, for example cigarettes, beer.")
    if kind == "group":
        return (value, "") if value in GROUPS else ("", "Choose an item group.")
    if kind == "weekend":
        return "", ""
    if kind == "age":
        return (str(int(value)), "") if value.isdigit() and 0 < int(value) <= 3650 else ("", "Type a number of days, for example 60.")
    return "", "Choose a rule."


def words_for(rule: dict, currency: str = "MYR") -> str:
    value = rule["value"]
    return {"most": f"At most {currency} {parse_money(value) or 0:,.2f}", "words": f"Not allowed: {value}", "group": f"No items from the group {value}",
            "weekend": "No receipts from Saturday or Sunday", "age": f"Added within {value} day{'' if value == '1' else 's'}"}[rule["kind"]]


def broken(rule: dict, doc: dict, currency: str = "MYR") -> str:
    """Why this document breaks the rule, or "". Something that was not read cannot break a rule."""
    kind, value = rule["kind"], rule["value"]
    try:
        day = date.fromisoformat(doc["date"])
    except ValueError:
        day = None
    if kind == "most":
        total = parse_money(doc["total"])
        return f"The total is {currency} {total:,.2f}." if total and doc["currency"] == currency and total > parse_money(value) else ""
    if kind == "words":
        found = [i["english"] or i["description"] for i in doc["items"] if any(is_item(w, i) for w in value.split(", "))]
        return f"It has {', '.join(dict.fromkeys(found))}." if found else ""
    if kind == "group":
        found = [i["english"] or i["description"] for i in doc["items"] if i["grp"] == value]
        return f"It has {', '.join(dict.fromkeys(found))}." if found else ""
    if kind == "weekend":
        return f"{day:%d/%m/%Y} was a {day:%A}." if day and day.weekday() >= 5 else ""
    late = (date.fromisoformat(doc["added_at"][:10]) - day).days if day else 0
    return f"It was {late} days old when it was added." if late > int(value) else ""


def check(rules: list[dict], docs: list[dict], currency: str = "MYR") -> dict[int, list[Warning]]:
    out = {}
    for d in docs:
        for r in rules:
            if r["folder_id"] in (EVERY, d["folder_id"]) and (why := broken(r, d, currency)):
                out.setdefault(d["id"], []).append(Warning(f"rule-{r['id']}", f"Company rule “{words_for(r, currency)}”: {why}"))
    return out
