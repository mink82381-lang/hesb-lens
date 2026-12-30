"""Energy-saving measures: what each costs, what it saves in a year, and how many years it needs to pay for itself.

A person types the measures. The program only adds up: energy in GJ, carbon, money and payback. Nothing here asks the AI.

Where the rules come from: Guidelines on Energy Efficiency and Conservation Report (GP/ST/No.45/2024), 4.1.9:
- the list of measures has a category, a type, a description, the investment cost and the status; a rejected one needs a reason;
- the completed ones also have the yearly saving in GJ and in MYR, the payback, and the month in which they were completed;
- simple payback in years = investment cost / money saved in a year (Equation 3).
"""
import re
from decimal import Decimal

from . import energy
from .values import parse_money

SCHEMA = """
CREATE TABLE IF NOT EXISTS measures (
  id INTEGER PRIMARY KEY, folder_id INTEGER NOT NULL DEFAULT 0, description TEXT NOT NULL, category TEXT NOT NULL, type TEXT NOT NULL,
  status TEXT NOT NULL, cost TEXT NOT NULL DEFAULT '', quantity TEXT NOT NULL DEFAULT '', unit TEXT NOT NULL DEFAULT 'kWh', money TEXT NOT NULL DEFAULT '',
  measured INTEGER NOT NULL DEFAULT 0, reason TEXT NOT NULL DEFAULT '', completed TEXT NOT NULL DEFAULT '', changed_at TEXT NOT NULL);
"""
CATEGORIES = {"Operation": "a change in how things are run", "System": "several parts together", "Equipment": "one new or changed machine"}
# 4.1.9.5. The guideline says that its list is not complete, so "Other" is here too.
TYPES = ("Air conditioner", "AHU", "Awareness programme", "Boiler", "Burner", "Chiller", "Cogeneration or trigeneration", "Compressor", "Cooling tower", "Dryer", "Energy monitoring system",
         "Fan", "Furnace", "Heat exchanger", "Heater", "Inverter (VSD, VFD)", "Lighting", "Motor", "Passive design", "Process", "Pump", "Renewable energy", "Thermal oil heater", "Waste heat recovery", "Other")
PROPOSED, RUNNING, COMPLETED, REJECTED = STATUSES = ("Proposed", "In progress", "Completed", "Rejected")
UNITS = {"kWh": "Electricity"} | {unit: kind for unit, (kind, _, _) in energy.THERMAL.items()}
BLANK = {"id": 0, "folder_id": 0, "description": "", "category": "Equipment", "type": "Lighting", "status": PROPOSED, "cost": "", "quantity": "", "unit": "kWh", "money": "",
         "measured": 0, "reason": "", "completed": ""}


def clean(form: dict) -> tuple[dict, str]:
    """(what is stored, what is wrong). A wrong form is never stored, and the person gets their own words back."""
    text = lambda name, most: " ".join(str(form.get(name, "")).split())[:most]
    m = {"description": text("description", 200), "category": text("category", 20), "type": text("type", 40), "status": text("status", 20), "unit": text("unit", 10),
         "reason": text("reason", 300), "completed": text("completed", 7), "measured": int(bool(form.get("measured")))}
    problem = ""
    for name, called in (("cost", "cost"), ("quantity", "energy saved"), ("money", "money saved")):
        m[name], fine = energy.clean_quantity(text(name, 30))
        if not fine:
            m[name] = text(name, 30)
            problem = problem or f"The {called} is not a clear number. Write it like 1250 or 1250.50."
    if m["category"] not in CATEGORIES or m["type"] not in TYPES or m["status"] not in STATUSES or m["unit"] not in UNITS:
        problem = "Choose the category, type, status and unit from the lists."
    if not m["description"]:
        problem = "Describe the measure."
    if not problem and m["status"] == REJECTED and not m["reason"]:
        problem = "Say why it was rejected. The guideline of the Energy Commission asks for the reason."
    if not problem and m["status"] == COMPLETED and not re.fullmatch(r"20\d\d-(0[1-9]|1[0-2])", m["completed"]):
        problem = "Choose the month in which it was completed."
    if m["status"] in STATUSES:  # what belongs to another status is not kept
        m["reason"] = m["reason"] if m["status"] == REJECTED else ""
        m["completed"], m["measured"] = (m["completed"], m["measured"]) if m["status"] == COMPLETED else ("", 0)
    return m, problem


def prices(e: dict, currency: str) -> dict[str, Decimal]:
    """{unit: what one unit cost on average} on the bills of a report. It holds every charge of the bill, also the fixed ones."""
    out = {}
    for unit in UNITS:
        some = [b for b in e["bills"] if b["unit"] == unit and b["cost"] is not None and b["currency"] == currency]
        used, paid = sum((b["use"] for b in some), Decimal(0)), sum((b["cost"] for b in some), Decimal(0))
        if used > 0 and paid > 0:
            out[unit] = paid / used
    return out


def figures(m: dict, price: dict[str, Decimal], grid: str, year: int) -> dict:
    """One stored measure with its numbers. A money saving that nobody typed is estimated from the bills, and marked so."""
    cost, quantity, money = (parse_money(m[k]) for k in ("cost", "quantity", "money"))
    gj = co2 = None
    if quantity is not None:
        if m["unit"] == "kWh":
            gj, co2 = quantity * energy.GJ_PER_KWH, quantity * energy.grid_factor(grid, year)[1] / 1000
        else:
            _, factor, carbon = energy.THERMAL[m["unit"]]
            gj = quantity * factor
            co2 = gj * carbon if carbon is not None else None
    estimated = money is None and quantity is not None and m["unit"] in price
    if estimated:
        money = quantity * price[m["unit"]]
    return {**m, "cost": cost, "quantity": quantity, "money": money, "gj": gj, "co2": co2, "estimated": estimated, "price": price.get(m["unit"]) if estimated else None,
            "kind": UNITS[m["unit"]], "payback": cost / money if cost is not None and money else None}


def total(some: list[dict]) -> dict:
    """Several measures together. The payback counts only the measures that have both a cost and a money saving."""
    add = lambda name, rows=some: sum((m[name] for m in rows if m[name] is not None), Decimal(0))
    both = [m for m in some if m["payback"] is not None]
    return {"count": len(some), "gj": add("gj"), "co2": add("co2"), "cost": add("cost"), "money": add("money"), "estimated": any(m["estimated"] for m in some),
            "payback": add("cost", both) / add("money", both) if both else None, "both": len(both),
            "missing": sum(m["cost"] is None or m["money"] is None or m["gj"] is None for m in some)}


def look(measures: list[dict], report_of, grid: str, currency: str) -> dict:
    """Everything the pages show. report_of(folder) gives the newest twelve months of one place, from energy.report()."""
    places = {place: report_of(place) for place in {m["folder_id"] for m in measures}}
    rows, warnings = [], []
    for m in measures:
        e = places[m["folder_id"]]
        rows.append(figures(m, prices(e, currency), grid, int(e["last"][:4]) if e["months"] else 9999))
    rows.sort(key=lambda m: (STATUSES.index(m["status"]), m["payback"] is None, m["payback"] or 0, m["id"]))  # the quickest payback first
    todo = [m for m in rows if m["status"] in (PROPOSED, RUNNING)]
    for place, e in places.items():
        for kind in e.get("kinds", ()):
            saved = sum((m["gj"] for m in todo if m["folder_id"] == place and m["kind"] == kind["name"] and m["gj"] is not None), Decimal(0))
            if e["full"] and saved >= kind["gj"]:
                name = next(m["folder"] for m in rows if m["folder_id"] == place)
                warnings.append(f"{name + ': ' if name else ''}The measures that are planned save {saved:,.0f} GJ of {kind['name'].lower()} a year, but the bills of 12 months show a use of only {kind['gj']:,.0f} GJ. Check the energy saved.")
    done = [m for m in rows if m["status"] == COMPLETED]
    return {"rows": rows, "todo": total(todo), "done": total(done), "completed": done, "warnings": warnings, "estimated": [m for m in rows if m["estimated"]], "currency": currency,
            "no_carbon": sorted({m["kind"].lower() for m in rows if m["gj"] is not None and m["co2"] is None})}


def years(value: Decimal | None) -> str:
    """A payback in words."""
    if value is None:
        return "Not known"
    if not value:
        return "At once"
    return "Under 0.1 years" if value < Decimal("0.1") else f"{value:,.1f} years"
