"""Twelve months of energy from the stored bills: use, energy in GJ, carbon, and energy for each unit made (SEC).

Nothing here asks the AI. Every figure is added up by the program from bills, and names the bill it comes from.

Where the rules come from:
- GP/ST/No.44/2024 (Pind. 1/2026), Appendix A: the GJ factors and the limit of 21,600 GJ in twelve consecutive months.
- Guidelines on Energy Efficiency and Conservation Report, 4.1.6: monthly SEC = energy / production, total SEC = sum of energy / sum of production.
- GP/ST/No.46/2024, 5.2.4(b): at least twelve months of the most recent energy use, from utility bills.
- Energy Commission, Grid Emission Factor in Malaysia 2022-2024 (provisional), in tCO2e for each MWh.
- Simplified ESG Disclosure Guide (SEDG): carbon of natural gas and LPG for each GJ. It does not say on which heating value.
  No published factor was found for bought steam and chilled water, so their energy counts and their carbon is left out, and said so.
- GP/ST/No.48/2024 (Pind. 1/2026): energy per square metre = energy of twelve months / gross floor area, and the stars of office buildings.
"""
import re
from calendar import monthrange
from collections import defaultdict
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from statistics import median

from .evidence import key
from .pipeline import thermal
from .values import parse_money

SCHEMA = """
CREATE TABLE IF NOT EXISTS production (
  folder_id INTEGER NOT NULL, month TEXT NOT NULL, quantity TEXT NOT NULL, PRIMARY KEY (folder_id, month));
CREATE TABLE IF NOT EXISTS production_unit (folder_id INTEGER PRIMARY KEY, unit TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS building (folder_id INTEGER PRIMARY KEY, area TEXT NOT NULL, kind TEXT NOT NULL);
"""
ALL = -1  # production of "All folders" together
LIMIT_GJ = Decimal(21600)
GJ_PER_KWH = Decimal("0.0036")
GRID = {"Peninsular Malaysia": {2022: Decimal("0.769"), 2023: Decimal("0.760"), 2024: Decimal("0.740")},
        "Sabah": {2022: Decimal("0.531"), 2023: Decimal("0.545"), 2024: Decimal("0.539")},
        "Sarawak": {2022: Decimal("0.199"), 2023: Decimal("0.206"), 2024: Decimal("0.199")}}
# unit on the bill: (kind of energy, GJ for one unit, tCO2e for one GJ). Steam: saturated at 10 bar.
THERMAL = {"MMBtu": ("Natural gas", Decimal("1.055"), Decimal("0.0562")), "kg": ("LPG", Decimal("0.045544"), Decimal("0.0632")),
           "tonne": ("Steam", Decimal("2.7771"), None), "RTh": ("Chilled water", Decimal("0.01266"), None)}
ODD = 2                  # a bill this many times above or below normal may also have a wrong number
JUMP = Decimal("0.3")    # a bill this far above or below normal gets a warning
ENOUGH, AROUND = 3, 366  # normal needs at least 3 other bills of the account that start within a year of this one
NEAR = Decimal("0.8")    # from this part of the limit on, a place is close to it

BUILDINGS = {"office": "Office building", "cooled": "Office building with chilled water supply", "other": "Other building"}
# The most GJ for each square metre in twelve months for 5, 4, 3 and 2 stars. Above the last one it is 1 star. There is no table for other buildings.
STARS = {"office": tuple(map(Decimal, ("0.324", "0.396", "0.576", "0.720"))), "cooled": tuple(map(Decimal, ("0.684", "0.864", "1.224", "1.512")))}
LABEL_AREA = 8000  # the label of the Act is for offices from this many square metres on


def grid_factor(grid: str, year: int) -> tuple[int, Decimal]:
    """(year of the factor, tCO2e per MWh). A year without a published factor takes the nearest one that has."""
    known = GRID.get(grid, GRID["Peninsular Malaysia"])
    near = min(max(year, min(known)), max(known))
    return near, known[near]


def number(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7]) - 1


def month_text(n: int) -> str:
    return f"{n // 12}-{n % 12 + 1:02d}"


def month_name(month: str) -> str:
    return date.fromisoformat(month + "-01").strftime("%b %Y")


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _bill(doc: dict) -> dict:
    value = lambda name: doc["fields"].get(name, {}).get("value", "")
    start, end, day = (_day(value(k)) for k in ("period_start", "period_end", "date"))
    if start and end and not 0 <= (end - start).days <= 400:
        start = end = None
    charges = parse_money(value("current_charges"))
    kwh, (heat, heat_unit) = parse_money(value("usage_kwh")), thermal(value("thermal_usage"))
    kind, gj, carbon = THERMAL.get(heat_unit, ("", None, None))
    electric = kwh is not None or not value("thermal_usage")
    return {"id": doc["id"], "name": doc["name"], "seller": value("seller"), "account": value("account_number"), "number": value("number"),
            "tariff": value("tariff"), "start": start, "end": end, "date": day, "kwh": kwh if electric else Decimal(0),
            "both": kwh is not None and heat is not None, "kind": "Electricity" if electric else kind, "unit": "kWh" if electric else heat_unit, "use": kwh if electric else heat,
            "gj_factor": GJ_PER_KWH if electric else gj, "heat_carbon": None if electric else carbon, "currency": doc["currency"],
            "demand": parse_money(value("maximum_demand")), "cost": charges if charges is not None else parse_money(value("total"))}


def _months(bills: list[dict]) -> None:
    """Give every bill of one account its month: the one in the middle of its period.

    When the meter is read in the middle of the month, two periods can have their middle in the same month while the month
    before has none (16 Feb to 15 Mar, 16 Mar to 15 Apr). The earlier one then belongs to that empty month."""
    bills.sort(key=lambda b: (b["start"], b["end"]))
    for n, b in enumerate(bills):
        middle = b["start"] + (b["end"] - b["start"]) / 2
        b["month"] = f"{middle:%Y-%m}"
        if n and bills[n - 1]["month"] == b["month"]:
            before = bills[n - 1]
            free = month_text(number(before["month"]) - 1)
            if before["start"].strftime("%Y-%m") == free and (n == 1 or bills[n - 2]["month"] < free):
                before["month"] = free


def collect(docs: list[dict]) -> tuple[list[dict], list[tuple[str, int]]]:
    """(the energy bills that count, [(what is wrong, document)]). Reads only what is stored."""
    good, problems, accounts = [], [], defaultdict(list)
    for doc in docs:
        if doc["doc_type"] != "utility_bill":
            continue
        b = _bill(doc)
        if b["both"]:
            problems.append(("shows electricity and also gas, steam or cooling. Clear the one that is wrong. It is not counted.", b["id"]))
        elif b["unit"] == "m3":
            problems.append(("gives gas in m3 only, so it is not counted. Enter the MMBtu of the bill.", b["id"]))
        elif b["use"] is None or b["use"] < 0 or b["gj_factor"] is None:
            problems.append(("has no energy use in kWh, MMBtu, kg, tonne or RTh, so it is not counted.", b["id"]))
        elif not b["start"] or not b["end"]:
            problems.append(("has no clear billing period, so it is not counted.", b["id"]))
        else:
            b["gj"] = b["use"] * b["gj_factor"]
            accounts[b["kind"], key(b["account"]) or f"{key(b['seller'])} without an account number"].append(b)
    for bills in accounts.values():
        seen, kept = {}, []
        for b in sorted(bills, key=lambda b: b["id"]):
            if (b["start"], b["end"]) in seen:
                problems.append((f"is for the same account and period as document {seen[b['start'], b['end']]}, so it is counted once.", b["id"]))
            else:
                seen[b["start"], b["end"]] = b["id"]
                kept.append(b)
        _months(kept)
        for before, b in zip(kept, kept[1:]):
            days = (b["start"] - before["end"]).days
            if days < 0:
                problems.append((f"overlaps the period of document {before['id']} by {1 - days} days. Check both periods.", b["id"]))
            elif days > 2 and number(b["month"]) - number(before["month"]) < 2:
                problems.append((f"starts {days - 1} days after the bill before it ends (document {before['id']}).", b["id"]))
        for b in kept:
            b["normal"], b["change"] = _normal(b, kept)
        good += kept
    return good, problems


def _days(b: dict) -> int:
    return (b["end"] - b["start"]).days + 1


def _normal(b: dict, others: list[dict]) -> tuple[Decimal | None, Decimal | None]:
    """(what this account normally uses in as many days, how far this bill is from it: 0.3 is 30% more).

    Normal is the middle one of the other bills, for each day, so a long or a short bill is not unusual only because of its days."""
    each_day = [o["use"] / _days(o) for o in others if o is not b and abs((o["start"] - b["start"]).days) <= AROUND]
    normal = median(each_day) * _days(b) if len(each_day) >= ENOUGH else None
    return (normal, round(b["use"] / normal - 1, 6)) if normal else (None, None)


def by_place(docs: list[dict]) -> list[dict]:
    """The energy bills that count, looked at folder by folder: normal is what is normal in that place."""
    places = defaultdict(list)
    for d in docs:
        places[d.get("folder_id", 0)].append(d)
    return [b for some in places.values() for b in collect(some)[0]]


def unusual(bills: list[dict]) -> list[dict]:
    """The bills far above or below normal, with the words for it. bills: from by_place()."""
    out = []
    for b in sorted(bills, key=lambda b: (b["month"], b["id"])):
        if b["change"] is None or abs(b["change"]) < JUMP:
            continue
        up = b["change"] > 0
        size = f"{b['use'] / b['normal']:.1f} times the normal use" if b["change"] >= 1 else f"{int(abs(b['change']) * 100)}% {'above' if up else 'below'} normal"
        text = f"{month_name(b['month'])} is {size}: {b['use']:,.0f} {b['unit']}, and {b['normal']:,.0f} {b['unit']} is normal for {_days(b)} days ({b['kind'].lower()}{', account ' + b['account'] if b['account'] else ''})."
        if b["use"] > ODD * b["normal"] or b["use"] * ODD < b["normal"]:
            text += " Check the number on the bill first."
        out.append({"id": b["id"], "month": b["month"], "up": up, "text": text, "kind": f"energy-{b['use'].normalize():f}"[:50]})
    return out


def limit_warning(docs: list[dict]) -> dict | None:
    """Whether one place is over the limit of the Act, or close to it. docs: the approved documents of that place.

    Every run of twelve consecutive months counts, not only the newest one. With less than twelve months the pace is used, and said so."""
    gj = defaultdict(Decimal)
    for b in collect(docs)[0]:
        gj[b["month"]] += b["gj"]
    if not gj:
        return None
    runs = {m: [gj[x] for n in range(number(m) - 11, number(m) + 1) if (x := month_text(n)) in gj] for m in sorted(gj)}
    last = max(runs)
    top = max(runs, key=lambda m: (sum(runs[m]), m))
    now, most, found = sum(runs[last]), sum(runs[top]), len(runs[last])
    figure = lambda value: f"{value:,.0f} of {LIMIT_GJ:,.0f} GJ"
    if now >= LIMIT_GJ:
        return {"level": "over", "text": f"At or above the EECA limit of {LIMIT_GJ:,.0f} GJ: {now:,.0f} GJ in the 12 months up to {month_name(last)}."}
    if most >= LIMIT_GJ:
        return {"level": "over", "text": f"The EECA limit of {LIMIT_GJ:,.0f} GJ was reached in the 12 months up to {month_name(top)}, with {most:,.0f} GJ. The newest 12 months have {now:,.0f} GJ."}
    if now >= NEAR * LIMIT_GJ:
        return {"level": "near", "text": f"Close to the EECA limit: {figure(now)} ({int(now / LIMIT_GJ * 100)}%) in the 12 months up to {month_name(last)}. {LIMIT_GJ - now:,.0f} GJ are left."}
    pace = now / found * 12
    if ENOUGH <= found < 12 and pace >= NEAR * LIMIT_GJ:
        return {"level": "near", "text": f"May {'reach' if pace >= LIMIT_GJ else 'come close to'} the EECA limit: the {found} months with a bill have {now:,.0f} GJ. At this pace 12 months are about {pace:,.0f} GJ, and the limit is {LIMIT_GJ:,.0f} GJ. This is an estimate."}
    return None


def used_in_a_year(docs: list[dict], last: str = "") -> dict | None:
    """What one place used in the twelve months up to `last`, or up to its newest bill, beside the limit. For the bars on the pages."""
    gj = defaultdict(Decimal)
    for b in collect(docs)[0]:
        gj[b["month"]] += b["gj"]
    end = number(last or max(gj, default="0000-01"))
    some = [value for m, value in gj.items() if end - 12 < number(m) <= end]
    if not some:
        return None
    use = sum(some)
    return {"gj": use, "percent": float(use / LIMIT_GJ * 100), "level": "over" if use >= LIMIT_GJ else "near" if use >= NEAR * LIMIT_GJ else "",
            "found": len(some), "last": month_text(end), "until": month_name(month_text(end))}


def _who(b: dict) -> tuple[str, str]:
    return b["kind"], key(b["account"])


def _whole(b: dict) -> bool:
    return (b["end"] - b["start"]).days >= monthrange(*map(int, b["month"].split("-")))[1] - 7


def report(docs: list[dict], grid: str, production: dict[str, Decimal] | None = None, last: str = "") -> dict:
    """The twelve months that end with `last`, or with the newest bill."""
    bills, problems = collect(docs)
    production = production or {}
    have = sorted({b["month"] for b in bills})
    out = {"unusual": [], "bills": [], "problems": problems, "months": [], "have": have, "grid": grid if grid in GRID else "Peninsular Malaysia", "limit": LIMIT_GJ}
    if not have:
        return out
    end = number(last) if last in have else number(have[-1])
    names = [month_text(n) for n in range(end - 11, end + 1)]
    chosen = [b for b in bills if b["month"] in names]
    accounts = {}
    for b in chosen:
        a = accounts.setdefault(_who(b), {"account": b["account"], "kind": b["kind"], "seller": b["seller"], "tariff": "", "months": set()})
        a["months"].add(b["month"])
        a["tariff"] = b["tariff"] or a["tariff"]
    rows = []
    for m in names:
        mine = [b for b in chosen if b["month"] == m]
        kwh = sum((b["kwh"] for b in mine), Decimal(0))
        year, factor = grid_factor(out["grid"], int(m[:4]))
        heat = sum((b["gj"] for b in mine if b["kind"] != "Electricity"), Decimal(0))
        gj, made = kwh * GJ_PER_KWH + heat, production.get(m)
        for b in mine:
            b["factor"], b["factor_year"] = (factor, year) if b["kind"] == "Electricity" else (None, None)
            b["co2"] = b["kwh"] * factor / 1000 if b["kind"] == "Electricity" else None if b["heat_carbon"] is None else b["gj"] * b["heat_carbon"]
        demand = [b["demand"] for b in mine if b["demand"] is not None]
        rows.append({"key": m, "name": month_name(m), "bills": mine, "kwh": kwh, "gj": gj, "heat": heat, "co2": sum((b["co2"] for b in mine if b["co2"] is not None), Decimal(0)), "factor": factor, "factor_year": year,
                     "cost": sum((b["cost"] for b in mine if b["cost"] is not None), Decimal(0)), "demand": max(demand) if demand else None,
                     "made": made, "sec": gj / made if mine and made else None})
    for a in accounts.values():
        a["missing"] = [month_name(m) for m in names if m not in a["months"]]
    total = lambda k: sum((r[k] for r in rows), Decimal(0))
    measured = [r for r in rows if r["sec"] is not None]
    made = sum((r["made"] for r in measured), Decimal(0))
    gj, full = total("gj"), all(not a["missing"] for a in accounts.values())
    for b in chosen:  # a bill of a few days fills its month only in part
        if not _whole(b) and sum(x["month"] == b["month"] and _who(x) == _who(b) for x in chosen) == 1:
            problems.append((f"covers only {(b['end'] - b['start']).days + 1} days of {month_name(b['month'])}.", b["id"]))
            full = False
    top = max(r["gj"] for r in rows) or Decimal(1)
    for r in rows:
        r["height"] = round(r["gj"] / top * 118)
        r["heat_height"] = round(r["heat"] / top * 118)
    kinds = [{"name": name, "unit": unit, "use": sum((b["use"] for b in mine), Decimal(0)), "gj": sum((b["gj"] for b in mine), Decimal(0)), "factor": mine[0]["gj_factor"],
              "carbon": mine[0]["heat_carbon"], "no_carbon": mine[0]["co2"] is None}
             for name, unit in (("Electricity", "kWh"), *((k[0], u) for u, k in THERMAL.items())) if (mine := [b for b in chosen if b["kind"] == name])]
    for k in kinds:
        k["co2"] = None if k["no_carbon"] else sum((b["co2"] for b in chosen if b["kind"] == k["name"]), Decimal(0))
    elsewhere = {b["id"] for b in bills} - {b["id"] for b in chosen}
    demands = [r["demand"] for r in rows if r["demand"] is not None]
    here = {b["id"]: b for b in by_place(docs)}
    for b in chosen:
        b["normal"], b["change"] = (here[b["id"]]["normal"], here[b["id"]]["change"]) if b["id"] in here else (None, None)
    strange = unusual(chosen)
    for r in rows:
        r["odd"] = [w for w in strange if w["month"] == r["key"]]
    return {**out, "unusual": strange, "months": rows, "made": made or None, "demand": max(demands) if demands else None,
            "open": [(text, doc) for text, doc in problems if doc not in elsewhere],  # without what belongs only to other months
            "bills": chosen, "accounts": sorted(accounts.values(), key=lambda a: a["account"]), "first": names[0], "last": names[-1],
            "kwh": total("kwh"), "heat": total("heat"), "kinds": kinds, "gj": gj, "co2": total("co2"), "cost": total("cost"), "currencies": sorted({b["currency"] for b in chosen}),
            "found": sum(bool(r["bills"]) for r in rows), "full": full, "sec": sum((r["gj"] for r in measured), Decimal(0)) / made if made else None, "sec_months": len(measured),
            "share": min(100, float(gj / LIMIT_GJ * 100)), "reached": gj >= LIMIT_GJ,
            "older_factor": sorted({r["factor_year"] for r in rows if r["kwh"] and str(r["factor_year"]) != r["key"][:4]})}


def intensity(e: dict, area: Decimal, kind: str) -> dict | None:
    """Energy for each square metre in the twelve months of a report, and the stars of an office when the twelve months are complete."""
    if not e["months"] or area <= 0:
        return None
    use, steps = e["gj"] / area, STARS.get(kind)
    out = {"gj": use, "kwh": use / GJ_PER_KWH, "area": area, "kind": kind, "name": BUILDINGS[kind], "found": e["found"], "full": e["full"], "until": e["months"][-1]["name"],
           "months": {m["key"]: m["gj"] / area / GJ_PER_KWH for m in e["months"] if m["bills"]}, "stars": 0, "less": None, "small": kind != "other" and area < LABEL_AREA,
           "wrong_kind": kind != "other" and (kind == "cooled") != any(k["name"] == "Chilled water" for k in e["kinds"])}
    if steps and e["full"]:
        out["stars"] = 5 - sum(use > most for most in steps)
        if out["stars"] < 5:  # what must be saved in a year for one star more
            out["less"] = (use - steps[4 - out["stars"]]) * area / GJ_PER_KWH
    return out


def two_places(value: Decimal) -> str:
    """1,234.57. A half goes up, as in the worked example of the Energy Commission (18,237.785 GJ of gas is 18,237.79)."""
    return f"{value.quantize(Decimal('0.01'), ROUND_HALF_UP):,}"


def few_digits(value) -> str:
    """A number of any size with four digits that matter: 0.01234, 1.234, 1,234."""
    if value is None:
        return ""
    value = Decimal(value)
    if not value:
        return "0"
    return f"{value:,.{max(0, 3 - value.adjusted())}f}"


def clean_quantity(text: str) -> tuple[str, bool]:
    """(what is stored, whether it can be used). Empty means that the month has no figure."""
    text = re.sub(r"\s", "", text)
    if not text:
        return "", True
    value = parse_money(text)
    return (format(value.normalize(), "f"), True) if value is not None and value >= 0 else ("", False)
