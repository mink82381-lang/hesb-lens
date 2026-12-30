"""Read one document: pages -> printed text -> AI proposals -> checked answers."""
import re
import time
from datetime import date, timedelta
from decimal import Decimal

from rapidfuzz import fuzz

from . import evidence, ingest, ocr, proof, repair, rules, strict
from .ai import UTILITY_FIELDS, AIFailed, LocalAI
from .config import Settings
from .evidence import CORRECTED, ENDING, MISSING, REVIEW, RIVAL, UNPRINTED, VERIFIED, Finding
from .proof import KEY_FIELDS, needs_person
from .total_check import ROUNDING
from .values import find_dates, money_text, parse_date, parse_money, quantity_text

FIELDS = ("seller", "address", "date", "number", "subtotal", "tax", "total")
LABELS = {"seller": "Seller", "address": "Address", "date": "Date", "number": "Document number",
          "subtotal": "Subtotal", "tax": "Tax", "total": "Total",
          "account_number": "Account number", "tariff": "Tariff", "period_start": "Period start", "period_end": "Period end",
          "usage_kwh": "Energy used (kWh)", "thermal_usage": "Gas, steam or cooling used", "maximum_demand": "Maximum demand (kW)", "previous_balance": "Previous balance",
          "current_charges": "Current charges", "due_date": "Due date"}
DATES = {"date", "period_start", "period_end", "due_date"}
MONEY_FIELDS = {"subtotal", "tax", "total", "previous_balance", "current_charges"}

SUBTOTAL_LABEL = re.compile(r"SUB\s*-?\s*TOTAL|EXCL|BEFORE|JUMLAH KECIL|SUB\s*-?JUMLAH|SEBELUM|TAXABLE|AMOUNT|T[O0]TAL")
TAX_LABEL = re.compile(r"G\.?S\.?T|\bTAX|SST|CUKAI|SERVICE")
PREVIOUS_LABEL = re.compile(r"PREVIOUS|ARREARS|(?<!BIL )TERDAHULU|TUNGGAKAN|(?:BROUGHT|CARRIED) FORWARD|OUTSTANDING")
CURRENT_LABEL = re.compile(r"CURRENT|SEMASA|THIS MONTH|BULAN INI")
DUE_LABEL = re.compile(r"DUE|SEBELUM|BEFORE|BY\b|TARIKH AKHIR")
PERIOD_LABEL = re.compile(r"PERIOD|TEMPOH|FROM|DARI|\bTO\b|HINGGA|\s-\s")
KWH = re.compile(r"KWH|KW\.?J|USAGE|PENGGUNAAN|CONSUMPTION")
DEMAND = re.compile(r"(?<![A-Z])KW\b(?!\.?\s?J)|MAXIMUM DEMAND|KEHENDAK MAKSIM")
NOT_DEMAND = re.compile(r"DECLARED|DIISYTIHAR|TERTINGGI|HIGHEST EVER|CONNECTED LOAD|CONTRACT")
BILL_DATE = re.compile(r"TARIKH\s*BIL|BILL(?:ING)?\s*DATE|DATE OF BILL|TARIKH\s*INVOIS|INVOICE DATE")
MONEY_WORD = re.compile(r"(?<![A-Z])RM(?![A-Z])|\bCAJ\b|\bCHARGES?\b|AMAUN|AMOUNT|/\s*KW")
WITH_UNIT = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s*\(?\s*KWH")
TARIFF = re.compile(r"TARIF")
# Gas, steam and chilled water: each unit belongs to one kind of energy. m3 is read too, but the Energy page does not count it.
THERMAL = {"MMBtu": r"MM\s?BTU", "RTh": r"(?:RT|TR)\s?-?\s?H(?:R|OUR)?S?", "tonne": r"TONNES?|TAN|MT", "kg": r"KGS?", "m3": r"S?M3|SM³|M³"}
THERMAL_UNIT = {unit: re.compile(rf"(?<![A-Z/])(?:{words})(?![A-Z0-9])") for unit, words in THERMAL.items()}
THERMAL_WORD = {"tonne": re.compile(r"\bSTEAM|\bSTIM\b|\bWAP\b"), "kg": re.compile(r"\bLPG\b|LIQUEFIED PETROLEUM|PETROLEUM CECAIR"), "m3": re.compile(r"\bGAS\b")}
NOT_USED = re.compile(r"CONTRACT|KONTRAK|MINIMUM|DAILY|HARIAN|TAKE OR PAY|CONDENSATE|KONDENSAT|RETURNED|(?:/|\bPER)\s*(?:DAY|HARI|HOUR|JAM)\b")
PEAK, OFF_PEAK = re.compile(r"\bPEAK|PUNCAK"), re.compile(r"OFF\s*-?\s*PEAK|LUAR\s*PUNCAK")
# A bill prints more kWh numbers than the one that counts: tariff blocks, averages, meter readings and other months.
NOT_ALL = re.compile(r"\bBLOCK|\bBLOK|AVERAGE|[PF]URATA|READING|BACAAN|PREVIOUS|TERDAHULU|LAST (?:MONTH|YEAR)|BULAN LEPAS|\bFIRST\b|\bNEXT\b|PERTAMA|BERIKUTNYA|PER DAY|SEHARI"
                     r"|MELEBIHI|EXCEED|TERTAKLUK|PRORAT|\bADALAH\b|\bAFA\b|\bICPT\b|(?:/|\bPER)\s*KW")  # the last ones: a limit, a part of the month, a fuel charge, a price
SINGAPORE = re.compile(r"\bSINGAPORE\W{0,3}\d{6}(?!\d)|\bS\$\s*\d|\bSGD\b")
RINGGIT = re.compile(r"\bRM\s*\d|\bRM\b|\bMYR\b|\bSDN\b|MALAYSIA")
BILL_PERIOD = re.compile(r"TEMPOH\s*BIL|BILL(?:ING)?\s*PERIOD")
METER_ROW = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s+(\d[\d,]*(?:\.\d+)?)\s+(\d[\d,]*(?:\.\d+)?)\s*KWH")
PART_ONLY = "This looks like a part, an average or a meter reading, not the total energy used."


def normalise(name: str, value: str, day_first: bool) -> str:
    """One exact form for each date and amount. Anything unclear is kept as it was read."""
    value = (value or "").strip()
    if name in DATES:
        d = parse_date(value, day_first)
        return d.isoformat() if d else value
    if name in MONEY_FIELDS:
        m = parse_money(value)
        return money_text(m) if m is not None else value
    if name in ("usage_kwh", "maximum_demand"):
        m = parse_money(re.sub(r"(?i)kwh|kwj|kw", "", value))
        return quantity_text(m) if m is not None else value
    if name == "thermal_usage":
        amount, unit = thermal(value)
        return f"{quantity_text(amount)} {unit}" if amount is not None and unit else value
    return value


def thermal(value: str) -> tuple[Decimal | None, str]:
    """'1,520 mmbtu' -> (1520, 'MMBtu'). The unit is empty when it is not one of gas, steam or chilled water."""
    text = value.upper()
    unit = next((u for u, shape in THERMAL_UNIT.items() if shape.search(re.sub(r"(?<=\d)(?=[A-Z])", " ", text))), "")
    number = re.match(r"\s*(\d[\d,]*(?:\.\d+)?)", text)
    return parse_money(number[1]) if number else None, unit


REGISTRATION = re.compile(r"\s*[(\[]\s*(?:CO\.?\s*(?:REG|NO)[^)]*|(?:NO\.?\s*)?[A-Z]{0,3}\d{5,}[\s\-]*[A-Z0-9]{0,2})\s*[)\]]\s*$", re.I)
COMPANY = re.compile(r"\bS\s?DN\b|\bBHD\b|\bBERHAD\b", re.I)


def tidy_seller(name: str) -> str:
    """'URBAN IDEA SDN BHD (417940-M)' -> 'URBAN IDEA SDN BHD'"""
    return REGISTRATION.sub("", name).strip() or name


PHONE_AT_END = re.compile(r"[\s,;]+(?:(?:TEL|PHONE|HP|H/P|FAX)\b[\s.:]*(?:NO\b[\s.:]*)?[+(]*6?0[\d\s()-]{7,}|[+(]*6?0\d{1,2}\)?\s?-\s?\d[\d\s]{5,9})\s*$", re.I)


def tidy_address(address: str) -> str:
    """Drop a company name that was copied in front of the address, and a phone number behind it."""
    address = PHONE_AT_END.sub("", address)
    m = re.match(r"^[^,]{0,80}?\bS\s?DN\.?\s*BHD\b\.?\s*(?:\([^)]*\))?[\s,]*(?=.{15})", address, re.I)
    return address[m.end():] if m else address


ALMOST_SDN = re.compile(r"\b(?!SDN\b)(?:S[A-Z]N|SD[A-Z]|[A-Z]DN)(?=\.?\s*BHD\b)", re.I)


def fix_sdn(seller: str) -> str:
    """'EARTH SUN BHD' -> 'EARTH SDN BHD'. One letter of the company ending is often too faint to read."""
    return seller if re.search(r"\bSDN\b", seller, re.I) else ALMOST_SDN.sub("SDN", seller)


SERVICE_CHARGE = re.compile(r"SERVICE\s*(?:CHARGE|CHG)|\bSVC|S/CHARGE|CAJ PERKHIDMATAN")


def without_service_charge(value: str, lines: list[dict]) -> str:
    """The tax alone when the AI gave tax + service charge together, or "" when that is not what happened."""
    amount = parse_money(value)
    if amount is None or evidence._printed(amount, lines):
        return ""
    texts = [line["text"].upper() for line in lines]
    service = {evidence.amounts(t)[-1] for t in texts if SERVICE_CHARGE.search(t) and evidence.amounts(t)}
    taxes = {evidence.amounts(t)[-1] for t in texts if TAX_LABEL.search(t) and not SERVICE_CHARGE.search(t) and evidence.amounts(t)}
    found = {t for t in taxes for s in service if t + s == amount}
    return money_text(found.pop()) if len(found) == 1 else ""


def _unproven(field: str, found: Finding) -> bool:
    """The value was not seen on the page at all. A value that the page contradicts stays in review."""
    if found.status != REVIEW:
        return False
    if field in ("seller", "address"):
        return True
    return not found.lines or "does not prove" in found.reason or "without a clear label" in found.reason


def _same_place(used: tuple, second: list[dict], lines: list[dict]) -> tuple:
    """The first reading's lines that lie where the second reading found the answer."""
    out = []
    for i in used:
        _, top, _, bottom = second[i]["box"]
        near = [(abs((line["box"][1] + line["box"][3]) - (top + bottom)), n) for n, line in enumerate(lines) if line["page"] == second[i]["page"]]
        if near and min(near)[0] < 2 * (bottom - top):
            out.append(min(near)[1])
    return tuple(dict.fromkeys(out))


def rival_company(seller: str, lines: list[dict]) -> str:
    """A registered company printed near the top when the answer is only a shop or brand name."""
    if COMPANY.search(seller):
        return ""
    for line in lines[:8]:
        if COMPANY.search(line["text"]) and evidence.key(seller) not in evidence.key(line["text"]):
            return line["text"]
    return ""


def longer_name(seller: str, lines: list[dict]) -> str:
    """The printed company name when the answer lost its first word: 'TENAGA SDN BHD' for 'CONTOH TENAGA SDN BHD'."""
    wanted = evidence.key(seller)
    for line in lines:
        words = re.findall(r"[A-Z0-9&'.\-]+", line["text"].upper())
        for n in range(1, len(words)):
            if COMPANY.search(line["text"].upper()) and evidence.key("".join(words[n:])).startswith(wanted):
                before = " ".join(words[:n])  # "Dimiliki: BANH MI CAFE SDN BHD" only says who owns the shop
                return line["text"] if re.search(r"[A-Z]{2}", before) and not strict.NOT_NAME.search(before) else ""
    return ""


def _merge(pages: list[dict]) -> dict:
    """Join the answers of several pages: heading from the first, totals from the last.

    An electricity bill is the other way round: the amount to pay is on the first page, and the details with other sums come after it."""
    out = {"doc_type": pages[0]["doc_type"], "items": [i for p in pages for i in p["items"]]}
    for name in (*FIELDS, "currency"):
        order = reversed(pages) if name in MONEY_FIELDS and out["doc_type"] != "utility_bill" else pages
        out[name] = next((p[name] for p in order if p.get(name)), "")
    return out


def is_rounding(value: str, lines: list[dict]) -> bool:
    """The AI sometimes gives the rounding amount as the tax."""
    amount = parse_money(value)
    where = evidence._printed(amount, lines) if amount is not None else ()
    texts = [lines[i]["text"].upper() for i in where]
    return bool(texts) and all(ROUNDING.search(t) and not TAX_LABEL.search(t) for t in texts)


def _numbers(text: str) -> list[Decimal]:
    found = (parse_money(n) for n in re.findall(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?", text))
    return [n for n in found if n is not None]


def check_demand(value: str, lines: list[dict]) -> Finding:
    """The highest power of the month. The number must stand beside kW or the words maximum demand."""
    wanted = parse_money(value)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    for i, line in enumerate(lines):
        text, numbers = line["text"].upper(), _numbers(line["text"])
        if wanted is not None and wanted in numbers and DEMAND.search(text) and not NOT_DEMAND.search(text) and not _another_number(wanted, numbers):
            return Finding(VERIFIED, "Printed next to the matching label.", (i,))
    return Finding(REVIEW, "This number was not found beside a label for maximum demand.")


DEMAND_ROW = re.compile(r"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s+(\d[\d,]*(?:\.\d+)?)\s+(\d[\d,]*(?:\.\d+)?)\s*KW(?![A-Z0-9])")
DEMAND_LABEL = re.compile(r"(?:MAXIMUM DEMAND|KEHENDAK MAKSIMA?U?M?)\D{0,12}?(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s*KW(?![A-Z0-9])")


def printed_demand(lines: list[dict]) -> tuple[str, str]:
    """(maximum demand, the sum that proves it) from the text alone, for when the AI gives nothing.

    The meter row in kW prints the old reading, the new reading and their difference: 6,428 6,475 47 kW. A row that only has the words
    maximum demand gives the number without a proof. Two different numbers give nothing, because nothing says which one counts."""
    rows, labelled = {}, set()
    for line in lines:
        text = line["text"].upper()
        if NOT_DEMAND.search(text):
            continue
        for m in DEMAND_ROW.finditer(text):
            old, new, used = map(parse_money, m.groups())
            if None not in (old, new, used) and used > 0 and new - old == used:
                rows[used] = f"{m[2]} - {m[1]} = {m[3]} kW"
        labelled |= {n for m in DEMAND_LABEL.finditer(text) if (n := parse_money(m[1]))}
    if len(rows) == 1:
        (used, why), = rows.items()
        return quantity_text(used), why
    return (quantity_text(labelled.pop()), "") if not rows and len(labelled) == 1 else ("", "")


def check_tariff(value: str, lines: list[dict]) -> Finding:
    """The words of the tariff must stand beside the word tariff, or below it: other columns can lie between them."""
    wanted = evidence.key(value)
    if not wanted:
        return Finding(MISSING, "Nothing was found for this field.")
    for i, line in enumerate(lines):
        if TARIFF.search(line["text"].upper()):
            for n in range(i, min(i + 4, len(lines))):
                if lines[n]["page"] == lines[i]["page"] and wanted in evidence.key(lines[n]["text"]):
                    return Finding(VERIFIED, "Printed next to the matching label.", (n,))
    return Finding(REVIEW, "This was not found beside the word tariff.")


def printed_lines(value: str, lines: list[dict]) -> tuple:
    """The meter row that this energy stands on."""
    return tuple(i for i, line in enumerate(lines) if METER_ROW.search(line["text"].upper()) and parse_money(value) in _numbers(line["text"]))[:1]


def _another_number(wanted: Decimal, numbers: list[Decimal]) -> bool:
    """Is this number on a line with kWh something else than the energy used?

    A meter row prints the meter number, the previous reading, the new reading and their difference: only the difference is energy used.
    A charge row prints the energy, the price of one kWh and the amount: the amount is the product of the other two."""
    used = {numbers[c] for a in range(len(numbers)) for b in range(a + 1, len(numbers)) for c in range(b + 1, len(numbers))
            if numbers[a] and numbers[b] - numbers[a] == numbers[c]}
    if used:
        return wanted not in used
    # Since July 2025: "Jumlah Penggunaan Anda kWh 600 25 625", the part without service tax, the part with it, and both together.
    both = {c for a, b, c in zip(numbers, numbers[1:], numbers[2:]) if c and a + b == c}
    if both:
        return wanted not in both
    return any(abs(numbers[a] * numbers[b] - wanted) <= Decimal("0.05") for a in range(len(numbers)) for b in range(a + 1, len(numbers))
               if wanted not in (numbers[a], numbers[b]))


def printed_usage(lines: list[dict]) -> tuple[str, str]:
    """(energy used, the sum that proves it), when one meter row in kWh prints the old reading, the new one and their difference.

    Two rows can be two meters or energy sent back to the grid, so they prove nothing here."""
    rows = {}
    for line in lines:
        text = line["text"].upper()
        for m in METER_ROW.finditer(text):
            old, new, used = map(parse_money, m.groups())
            rows[m[0]] = (used, f"{m[2]} - {m[1]} = {m[3]} kWh") if None not in (old, new, used) and new - old == used else None
    if len(rows) != 1 or None in rows.values():
        return "", ""
    (used, why), = rows.values()
    return quantity_text(used), why


def check_usage(value: str, lines: list[dict]) -> Finding:
    """The energy used must be printed beside kWh, and the meter row may not say something else."""
    found, (meter, why) = _labelled_usage(value, lines), printed_usage(lines)
    if meter and found.status == VERIFIED and parse_money(value) != parse_money(meter):
        return Finding(REVIEW, f"The meter row on the page gives {why}.", found.lines)
    return found


def _parts_of_the_month(total: str, lines: list[dict]) -> bool:
    """The bill of July 2025 has two totals, before and after the new tariff. Do they add up to the meter row?"""
    wanted, known = parse_money(total), {n for line in lines for n in _numbers(line["text"])}
    parts = [n for n in known if 0 < n < wanted and _labelled_usage(str(n), lines).status == VERIFIED]
    return any(wanted - n in parts for n in parts)


def _labelled_usage(value: str, lines: list[dict]) -> Finding:
    wanted = parse_money(value)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    if wanted is None:
        return Finding(REVIEW, "This is not a clear number.")
    seen, part, times = None, None, {}
    for i, line in enumerate(lines):
        text, numbers = line["text"].upper(), _numbers(line["text"])
        time = "off" if OFF_PEAK.search(text) else "peak" if PEAK.search(text) else ""
        if time and KWH.search(text) and numbers and not NOT_ALL.search(text):
            times.setdefault(time, (numbers[0], i))
        if wanted in numbers:
            beside = [parse_money(n) for n in WITH_UNIT.findall(text)]  # "Jumlah Penggunaan Anda (8,797 kWh) RM 4,462.87": only the number beside kWh is energy
            history = len(numbers) > 3 and _another_number(Decimal(-1), numbers) is False  # "kWh 711 600 764 711 671 625": the use of six months
            energy_line = wanted in beside if beside else not MONEY_WORD.search(text) and not history
            if KWH.search(text) and energy_line and not NOT_ALL.search(text) and not time and not _another_number(wanted, numbers):
                return Finding(VERIFIED, "Printed next to the matching label.", (i,))
            part = i if part is None and KWH.search(text) else part
            seen = i if seen is None else seen
    if len(times) == 2 and sum(n for n, _ in times.values()) == wanted:
        return Finding(VERIFIED, "The peak and the off-peak energy add up to it.", tuple(i for _, i in times.values()))
    if part is not None:
        return Finding(REVIEW, PART_ONLY, (part,))
    if seen is not None:
        return Finding(REVIEW, "Printed on the page, but without a clear label.", (seen,))
    return Finding(REVIEW, "This number was not found in the printed text.")


def check_thermal(value: str, lines: list[dict]) -> Finding:
    """The quantity must stand beside its unit, and the page must name the energy when other things are sold in that unit too."""
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    wanted, unit = thermal(value)
    if wanted is None or not unit:
        return Finding(REVIEW, "Write a number and its unit: MMBtu (gas), kg (LPG), tonne (steam) or RTh (chilled water).")
    texts = [line["text"].upper() for line in lines]
    if unit in THERMAL_WORD and not any(THERMAL_WORD[unit].search(t) for t in texts):
        return Finding(REVIEW, "The page does not say which kind of energy this is.")
    beside, seen = re.compile(rf"(?<![\d.,])(\d[\d,]*(?:\.\d+)?)\s*\(?\s*(?:{THERMAL[unit]})(?![A-Z0-9])"), None
    for i, text in enumerate(texts):
        numbers = _numbers(lines[i]["text"])
        if wanted not in numbers:
            continue
        seen = i if seen is None else seen
        near = [parse_money(n) for n in beside.findall(text)]
        right = wanted in near if near else THERMAL_UNIT[unit].search(text) and not MONEY_WORD.search(text)
        if right and not NOT_ALL.search(text) and not NOT_USED.search(text) and not _another_number(wanted, numbers):
            return Finding(VERIFIED, "Printed next to its unit.", (i,))
    if seen is not None:
        return Finding(REVIEW, "Printed on the page, but not clearly as the quantity used.", (seen,))
    return Finding(REVIEW, "This number was not found in the printed text.")


def _one_energy(details: dict, lines: list[dict]) -> None:
    """A bill is for electricity or for gas, steam or chilled water. The AI sometimes fills in both places."""
    amount, unit = thermal(details["thermal_usage"])
    text = " ".join(line["text"].upper() for line in lines)
    if amount is not None and not unit:  # the AI left the unit out: take the only unit that this number is printed with
        units = [u for u in THERMAL if check_thermal(f"{amount} {u}", lines).status == VERIFIED]
        unit = units[0] if len(units) == 1 else ""
        details["thermal_usage"] = f"{amount} {unit}"
    if not unit or unit == "m3" and not THERMAL_WORD["m3"].search(text):  # kWh, or the water of a water bill
        details["thermal_usage"] = ""
    elif details["usage_kwh"]:
        electric = check_usage(normalise("usage_kwh", details["usage_kwh"], True), lines).status == VERIFIED
        proven = check_thermal(normalise("thermal_usage", details["thermal_usage"], True), lines).status == VERIFIED
        if electric != proven:
            details["thermal_usage" if electric else "usage_kwh"] = ""


def _bill_periods(lines: list[dict], day_first: bool) -> list[tuple]:
    """Every (first day, last day) beside or up to three lines below the words billing period. A bill also prints periods of payments and of prices."""
    out = []
    for i, line in enumerate(lines):
        if BILL_PERIOD.search(line["text"].upper()):
            for below in lines[i:i + 4]:
                days = find_dates(below["text"], day_first) if below["page"] == line["page"] else []
                if len(days) == 2 and days[0] <= days[1]:
                    out.append(tuple(days))
                    break
    return out


def _meter_period(lines: list[dict], day_first: bool) -> list[tuple]:
    """(first day, last day, line) from the meter row: "28.09.21 25.10.21 73,302.00 74,051.00 749.00 kWh". Only when its numbers prove each other."""
    out = []
    for i, line in enumerate(lines):
        days = find_dates(line["text"], day_first)
        if len(days) == 2 and days[0] < days[1] and any(None not in (n := list(map(parse_money, m.groups()))) and n[1] - n[0] == n[2] for m in METER_ROW.finditer(line["text"].upper())):
            out.append((*days, i))
    return out


def check(name: str, value: str, lines: list[dict], day_first: bool) -> Finding:
    if name == "seller":
        return evidence.check_text(value, lines, 3)
    if name == "address":
        return evidence.check_text(value, lines, 7, need=8)
    if name in ("number", "account_number"):
        return evidence.check_code(value, lines)
    if name in DATES:
        label = {"due_date": DUE_LABEL, "period_start": PERIOD_LABEL, "period_end": PERIOD_LABEL}.get(name)
        found, day = evidence.check_date(value, lines, day_first, label), parse_date(value, day_first)
        if name.startswith("period_") and found.status == VERIFIED and (own := _bill_periods(lines, day_first)) and day not in {p[name == "period_end"] for p in own}:
            return Finding(REVIEW, "The billing period on the page has another date.", found.lines)
        if name.startswith("period_") and found.status == REVIEW and day and not _bill_periods(lines, day_first) and len(rows := _meter_period(lines, day_first)) == 1 and rows[0][name == "period_end"] == day:
            return Finding(VERIFIED, "Printed in the meter row, with the readings of the first and the last day.", (rows[0][2],))
        if name == "due_date" and found.status == REVIEW and day and any(  # the paper bill: the words pay before stand at the top of a small table, the date in its last row
                day in find_dates(line["text"], day_first) and "JUMLAH BIL" in line["text"].upper() and any("BAYAR SEBELUM" in up["text"].upper() for up in lines[max(0, i - 5):i])
                for i, line in enumerate(lines)):
            return Finding(VERIFIED, "Printed in the row of the total, below the words pay before.", found.lines)
        if name == "date" and found.status == VERIFIED and day > date.today() + timedelta(days=1):
            return Finding(REVIEW, "This date is in the future.", found.lines)
        return found
    if name == "total":
        return evidence.check_total(value, lines)
    if name == "usage_kwh":
        return check_usage(value, lines)
    if name == "thermal_usage":
        return check_thermal(value, lines)
    if name == "maximum_demand":
        return check_demand(value, lines)
    if name == "tariff":
        return check_tariff(value, lines)
    label = {"subtotal": SUBTOTAL_LABEL, "tax": TAX_LABEL, "previous_balance": PREVIOUS_LABEL,
             "current_charges": CURRENT_LABEL}[name]
    return evidence.check_labelled_money(value, lines, label)


# Companies that sell electricity or gas in Malaysia. Their full name is often only small print at the bottom of the bill.
SUPPLIERS = ("TENAGA NASIONAL BERHAD", "SABAH ELECTRICITY SDN BHD", "SYARIKAT SESCO BERHAD", "SARAWAK ENERGY BERHAD", "NUR POWER SDN BHD",
             "GAS MALAYSIA ENERGY AND SERVICES SDN BHD", "GAS MALAYSIA ENERGY & SERVICES SDN BHD")


def supplier(lines: list[dict]) -> tuple[str, tuple]:
    """(the energy company of this bill, where its name is printed), when exactly one of them is printed in full."""
    found = {name: tuple(i for i, line in enumerate(lines) if evidence.key(name) in evidence.key(line["text"])) for name in SUPPLIERS}
    found = {name: where for name, where in found.items() if where}
    return next(iter(found.items())) if len(found) == 1 else ("", ())


def _bill_seller(fields: dict, lines: list[dict]) -> None:
    """The seller of an energy bill is the energy company, not the customer whose name stands at the top."""
    name, where = supplier(lines)
    f = fields["seller"]
    if name and f["source"] == "ai":
        same = evidence.key(f["proposed"]) and evidence.key(f["proposed"]) in evidence.key(name)
        f.update(value=name, status=VERIFIED, lines=list(where[:1]),
                 reason="This energy company is printed on the bill." + ("" if same else f" The AI read: {f['proposed'] or 'nothing'}"))


def _bill_date(fields: dict, lines: list[dict], day_first: bool) -> None:
    """A bill prints many dates. The one beside, or right below, the words bill date is the date of the bill."""
    f, wanted = fields["date"], parse_date(fields["date"]["value"], day_first)
    if f["status"] != REVIEW or f["source"] != "ai" or not wanted or wanted > date.today() + timedelta(days=1):
        return
    for i, line in enumerate(lines):
        if BILL_DATE.search(line["text"].upper()):
            for n in (i, i + 1):
                days = find_dates(lines[n]["text"], day_first) if n < len(lines) and lines[n]["page"] == line["page"] else []
                if days:
                    if days == [wanted]:
                        f.update(status=VERIFIED, reason="Printed next to the matching label.", lines=[n])
                    break


def _bill_total(fields: dict, lines: list[dict]) -> None:
    """On a bill, previous balance + current charges = amount to pay is strong proof."""
    total, previous, current = (parse_money(fields[k]["value"]) for k in ("total", "previous_balance", "current_charges"))
    if None in (total, previous, current):
        return
    # Real bills print the sum as three boxes below their labels: 164.30 + 33.05 + 0.00. A minus can push one of them to the next row.
    parts = sorted((previous, current, abs(total - previous - current)))
    for row in range(len(lines) if abs(total - previous - current) < Decimal("0.03") else 0):
        for last in (row, row + 1):
            boxes = [a for line in lines[row:last + 1] for a in evidence.amounts(line["text"])]
            if (sorted(boxes) == parts and evidence._printed(total, lines[:row] + lines[last + 1:])
                    and any(PREVIOUS_LABEL.search(line["text"].upper()) for line in lines[max(0, row - 4):row])):
                for k in ("previous_balance", "current_charges", "total"):
                    if fields[k]["status"] == REVIEW and fields[k]["source"] == "ai":
                        fields[k].update(status=VERIFIED, lines=[row], reason="Previous balance, current charges and rounding stand together and add up to the total.")
    proved = all(fields[k]["status"] == VERIFIED for k in ("previous_balance", "current_charges"))
    if previous + current == total or (total % proof.SEN == 0 and abs(previous + current - total) < Decimal("0.03")):  # rounded to 5 sen
        where = evidence._printed(total, lines)
        if proved and where and fields["total"]["status"] != VERIFIED:
            fields["total"].update(status=VERIFIED, lines=list(where[-1:]),
                                   reason="Previous balance + current charges = this amount.")
    elif fields["total"]["status"] == VERIFIED and total not in proof.printed_sums(lines):  # a payment can stand between the two
        fields["total"].update(status=REVIEW, reason=f"Previous balance + current charges = {previous + current:.2f}, not this amount.")


def _targets(fields: dict) -> list[Decimal]:
    """The amounts of the document that its items may add up to. The last one is the document's own total."""
    known = {k: parse_money(fields[k]["value"]) for k in ("current_charges", "subtotal", "tax", "total") if k in fields}
    targets = [known.get(k) for k in ("current_charges", "subtotal")]
    if known.get("total") is not None:
        if known.get("tax"):
            targets.append(known["total"] - known["tax"])  # item prices without tax
        targets.append(known["total"])
    return [t for t in targets if t is not None]


def items_note(items: list[dict], fields: dict) -> str:
    """A warning when the item amounts do not add up to the subtotal or total."""
    amounts, targets = [parse_money(i["amount"]) for i in items], _targets(fields)
    if not amounts or None in amounts or not targets:
        return ""
    total = sum(amounts, Decimal(0))
    if total in targets:
        return ""
    return f"The items add up to {total:.2f}, but the document says {targets[-1]:.2f}. An item, discount or tax may be missing."


def _returned_items(items: list[dict], fields: dict, minus: set[int]) -> list[dict]:
    """Give returned items their minus sign back, only when the items add up to the document with it.
    minus: the numbers of the items with a minus sign in their quantity or on their printed line."""
    if not minus or not items_note(items, fields):
        return items
    changed = [{**i, "amount": money_text(-parse_money(i["amount"])), "status": REVIEW,
                "reason": "A minus sign is printed on this line, and the items add up with it."}
               if n in minus else i for n, i in enumerate(items)]
    return items if items_note(changed, fields) else changed


# The AI read what is printed, but the page itself leaves the question open, or the printed text has given the answer already.
# Reading it again does not settle that: in 5 practice receipts with only these reasons the second look never changed an answer.
OPEN_QUESTIONS = (evidence.NOT_PROVEN, evidence.DAY_MONTH, RIVAL, strict.RAN_ON, strict.LONGER, strict.LINE_ABOVE, strict.NAME_FIRST)


def _in_doubt(fields: dict, items: list[dict]) -> bool:
    """Is there an answer that a second look could correct?

    An amount that is printed nowhere, or a page with several dates, says that the AI may have misread more on this page,
    even when the page itself has settled that one answer."""
    if fields["date"]["reason"] == evidence.WITH_TIME or any(UNPRINTED in fields[k]["reason"] for k in ("subtotal", "tax")):
        return True
    return any(fields[k]["status"] != VERIFIED and not fields[k]["reason"].startswith(OPEN_QUESTIONS)
               for k in ("seller", "address", "date", "total")) or bool(items_note(items, fields))


WORDS = re.compile(r"[A-Z]{4,}")


def _misread(value: str, instead_of: str, printed: set[str]) -> bool:
    """Does this answer have a word that is not printed, where the other answer has one that is?"""
    a, b = set(WORDS.findall(value.upper())), set(WORDS.findall(instead_of.upper()))
    return bool(a - b - printed) and bool((b - a) & printed)


def _best_of(first: dict, items: list[dict], other: dict, other_items: list[dict], printed: set[str] = frozenset()) -> tuple[dict, list[dict]]:
    """Compare two looks of the image AI at the same page. The answer that the page proves wins.

    Two different proven answers mean that one of them is a misreading, so a person decides.
    printed: the words on the page, to see a wrong letter in a name or an address."""
    fields = {}
    for name, a in first.items():
        fields[name] = a
        if name not in other:
            continue  # it was not asked again
        b = other[name]
        same = evidence.key(a["value"]) == evidence.key(b["value"])
        if name in ("seller", "address") and a["value"] and b["status"] == VERIFIED and _misread(b["value"], a["value"], printed):
            continue  # the first look read this word right
        if a["status"] != VERIFIED and b["status"] == VERIFIED:
            read = a["proposed"] or a["value"]  # the rules may have changed it since
            fields[name] = b if same and evidence.key(read) == evidence.key(a["value"]) else {
                **b, "proposed": a["proposed"], "reason": f"{b['reason']} The AI first read: {read or 'nothing'}"}
        elif a["status"] == b["status"] == VERIFIED and not same:
            x, y = evidence.key(a["value"]), evidence.key(b["value"])
            closer = max((a, b), key=lambda f: f["score"] or 0)
            if name in ("seller", "address") and abs((a["score"] or 0) - (b["score"] or 0)) >= 2:
                fields[name] = closer  # one of them is clearly nearer to the printed text
            elif x not in y and y not in x:
                fields[name] = {**a, "status": REVIEW, "reason": f"Two looks differ. The other one was: {b['value']}"}
        elif b["value"] and (not a["value"] or UNPRINTED in a["reason"] and UNPRINTED not in b["reason"]):
            fields[name] = b if not a["value"] else {**b, "proposed": a["proposed"], "reason": f"{b['reason']} The AI first read: {a['value']}"}
    if other_items and items_note(items, fields) and not items_note(other_items, fields):
        items = other_items  # these add up to the document, the first ones do not
    elif other_items and not items:
        items = other_items
    return fields, items


def first_view(prepared: dict, day_first: bool = True) -> dict:
    """The date and the total that the text rules see, to show while the AI is still reading. Never stored as an answer.

    The shop name is left out on purpose: on 174 practice pictures the rules had it right on only 113, but 137 of the 139
    totals and 159 of the 165 dates they gave were right."""
    guess = rules.guess(prepared["lines"], day_first)
    return {k: normalise(k, guess[k], day_first) for k in ("date", "total") if guess[k]}


def prepare(name: str, data: bytes, settings: Settings, progress=None, opened=None) -> dict:
    """Open the file and read its printed text. This needs no AI, so it can run while the AI is busy with another document.

    opened: called with the page pictures before their text is read, so that the AI can start at once."""
    started, notes = time.perf_counter(), []
    progress = progress or (lambda text: None)
    progress("Opening the file")
    raw_pages, count = ingest.pages(name, data, settings)
    if count > len(raw_pages):
        notes.append(f"Only the first {len(raw_pages)} of {count} pages were read.")

    if opened:
        opened([image for image, _ in raw_pages])
    images, lines = [], []
    for n, (image, rows) in enumerate(raw_pages):
        progress("Reading the text" + (f", page {n + 1}" if len(raw_pages) > 1 else ""))
        if rows is None:
            image, page_lines = ocr.read_page(image)
        else:
            page_lines = ocr.group_lines(rows)
        images.append(image)
        lines += [{**line, "page": n} for line in page_lines]
    if not lines:
        notes.append("No printed text could be read. The photo may be blurred or blank.")
    return {"images": images, "lines": lines, "notes": notes, "photos": [rows is None for _, rows in raw_pages],
            "seconds": time.perf_counter() - started}


def doubtful(fields: dict, items: list[dict]) -> set[str]:
    """What a second look should ask about."""
    want = {k for k in FIELDS if fields[k]["status"] != VERIFIED and (fields[k]["value"] or k in (*KEY_FIELDS, "address"))}
    if items_note(items, fields):
        want |= {"items", "subtotal", "total"}
    return want


def read_page(ai: LocalAI, image, before: list) -> dict:
    """Ask the AI about one page. before: the answers for the pages in front of it.

    The first page of a bill says who sent it, when, and what to pay. The pages after it only hold details, which the question
    about the bill asks for, so reading them as a receipt as well would cost time and change nothing."""
    first = before[0] if before else None
    if isinstance(first, dict) and first["doc_type"] == "utility_bill" and all(first.get(k) for k in ("seller", "date", "number", "total")):
        return {**dict.fromkeys((*FIELDS, "currency"), ""), "doc_type": "utility_bill", "items": []}
    return ai.read_page(image)


def read_document(name: str, data: bytes, settings: Settings, ai: LocalAI | None, alias=None, progress=None,
                  prepared: dict | None = None, first: dict | None = None, pause: bool = False, early: list | None = None) -> dict:
    """Returns everything known about the document. `ai=None` means read without the image AI.

    alias(seller) may return the name the person chose for this seller before.
    prepared: what prepare() returned for this file, when it was read ahead.
    pause: stop before the second look of the AI and return what is known, with "first" set. Call again with
    that `first` to continue. The answers are the same as without a pause.
    early: [(picture, answer or AIFailed)] that the AI gave while the text was still being read. An answer counts only
    when the picture is still the same one. A page that had to be turned is shown to the AI again, the right way up.
    """
    progress = progress or (lambda text: None)
    prepared = prepared or prepare(name, data, settings, progress)
    started = time.perf_counter() - prepared["seconds"]
    images, lines, photos = prepared["images"], prepared["lines"], prepared["photos"]
    notes = list(first["notes"] if first else prepared["notes"])

    guess = rules.guess(lines, settings.day_first)
    proposal, source, ai_problem = None, "ai", ""
    if first:
        proposal = first["proposal"]
        ai.calls[:] = first["calls"]
    elif ai is not None:
        early = early if early and len(early) == len(images) and all(e[0] is i for e, i in zip(early, images)) else None
        if not early:
            ai.calls.clear()
        answers = []
        for n, image in enumerate(images):
            if early:
                if isinstance(early[n][1], AIFailed):
                    ai_problem = str(early[n][1])
                else:
                    answers.append(early[n][1])
                continue
            progress("The AI is reading the picture" + (f", page {n + 1}" if len(images) > 1 else ""))
            try:
                answers.append(read_page(ai, image, answers))
            except AIFailed as exc:  # one bad page must not lose the others
                ai_problem = str(exc)
        if answers:
            proposal = _merge(answers)
        if ai_problem:
            notes.append(ai_problem + (" The other pages were read." if answers else " Simple text rules were used instead."))
    else:
        notes.append("Read without the image AI, so every answer needs review.")
    if proposal is None:
        proposal, source = {**guess, "currency": "", "tax": "", "items": []}, "rules"
    doc_type = proposal["doc_type"]

    second: list[dict] = []
    may_look_again = doc_type != "utility_bill"

    def look_again() -> list[dict]:
        """The printed text of the enlarged pages. Read only when an answer is in doubt, and only once."""
        if may_look_again and not second and lines and any(photos):
            progress("Looking again at the faint parts")
            for n, image in enumerate(images):
                if photos[n]:
                    second.extend({**line, "page": n} for line in ocr.read_again(image))
        return second

    names = list(FIELDS)
    if doc_type == "utility_bill":
        names += UTILITY_FIELDS
        extra = dict.fromkeys(UTILITY_FIELDS, "")
        guess["maximum_demand"], demand_proof = printed_demand(lines)
        guess["usage_kwh"], usage_proof = printed_usage(lines)
        if source == "ai":
            for n, image in enumerate(images[:3]):
                progress("The AI is reading the bill details")
                try:
                    details = ai.read_utility(image)
                except AIFailed:
                    continue
                for k, v in details.items():  # two pages can give two numbers: the one that the print proves wins
                    proven = lambda x: bool(x) and check(k, normalise(k, x, settings.day_first), lines, settings.day_first).status == VERIFIED
                    if v and (not extra[k] or proven(v) and not proven(extra[k])):
                        extra[k] = v
                used = extra["thermal_usage" if extra["thermal_usage"] and not extra["usage_kwh"] else "usage_kwh"]
                if used and all(check(k, normalise(k, extra[k], settings.day_first), lines, settings.day_first).status == VERIFIED for k in UTILITY_FIELDS
                                if (k not in ("usage_kwh", "thermal_usage") or extra[k]) and not (k == "maximum_demand" and demand_proof)):
                    break  # the page proves every detail, so the next page has nothing to add
            if not any(extra.values()):
                notes.append("The bill details could not be read. Please fill them in.")
            _one_energy(extra, lines)
        proposal.update(extra)

    def answers_from(proposal: dict, want=None) -> tuple[dict, list[dict]]:
        """Every proposed answer, checked against the page. want: only these."""
        fields = {}
        for field in names if want is None else [n for n in names if n in want]:
            progress("Checking the answers")
            value, origin = normalise(field, proposal.get(field, ""), settings.day_first), source
            if not value and source == "ai" and guess.get(field):
                value, origin = normalise(field, guess[field], settings.day_first), "rules"
            value = tidy_seller(value) if field == "seller" else tidy_address(value) if field == "address" else value
            proposed, repaired = value, ""
            if field == "seller" and (whole := fix_sdn(value)) != value:
                value, repaired = whole, f"{ENDING} {" ".join(proposed.split()[-2:]).rstrip(".")}."
            if field == "seller" and origin == "ai" and (whole := strict.station(value, lines)) != value:
                value, repaired = whole, f"{CORRECTED} The AI read: {proposed}"
            if field == "tax" and (alone := without_service_charge(value, lines)):
                value, repaired = alone, f"The AI gave {proposed}, which includes the service charge. Only the tax is kept."
            found, where = check(field, value, lines, settings.day_first), None
            again_for = look_again if doc_type != "utility_bill" or field not in ("address", "subtotal", "tax") else lambda: []
            if value and origin == "ai" and _unproven(field, found) and again_for():
                if field in ("seller", "address") and (better := repair.text(value, lines, second)) != value:
                    value, repaired = better, repaired or f"{CORRECTED} The AI read: {proposed}"
                    found = check(field, value, lines, settings.day_first)
                if _unproven(field, found):
                    again = check(field, value, second, settings.day_first)
                    if again.status == VERIFIED:
                        found = Finding(VERIFIED, again.reason, _same_place(again.lines, second, lines), again.score)
                        where = (second, again.lines)
            if found.status == VERIFIED and origin == "ai" and field in ("seller", "address") and not repaired and not (field == "seller" and alias and alias(value)):
                page, used = where or (lines, found.lines)
                why, better = strict.doubt(field, value, page, used, lambda: lines if page is second else again_for() or lines)
                if why:
                    better = strict.station(better, page) if better and field == "seller" else better
                    value = better or value
                    repaired = why + (f" {CORRECTED} The AI read: {proposed}" if better else "")
                elif field == "seller" and (other := strict.other_name(value, page, used)):
                    found = Finding(VERIFIED, f"{found.reason} Another name is printed above it: {other}", found.lines, found.score)
            if field == "total" and value and origin == "ai" and UNPRINTED in found.reason and (seen := evidence.page_total(lines)) is not None:
                # On 174 practice pictures the page check never gave a total when the right one could not be read.
                value = money_text(seen)
                repaired = f"{proof.PAGE_GIVES} The AI read {proposed}, which is not printed."
                found = check(field, value, lines, settings.day_first)
            if repaired:
                found = Finding(REVIEW, repaired, found.lines, found.score)
            if field == "maximum_demand" and demand_proof and (origin == "rules" or value != guess["maximum_demand"] or found.status != VERIFIED):
                value = guess["maximum_demand"]  # a subtraction printed on the page is stronger than what the AI took
                found = check(field, value, lines, settings.day_first)
                said = "nothing" if origin == "rules" else proposed
                found = Finding(found.status, f"The meter row on the page gives {demand_proof}. The AI read: {said}", found.lines, found.score)
            elif field == "usage_kwh" and usage_proof and value != guess["usage_kwh"]:
                labelled = _labelled_usage(value, lines).status == VERIFIED and not _parts_of_the_month(guess["usage_kwh"], lines)
                value = guess["usage_kwh"]
                found = Finding(REVIEW if labelled else VERIFIED, f"The meter row on the page gives {usage_proof}. The AI read: {proposed}", printed_lines(value, lines), found.score)
            elif field == "usage_kwh" and usage_proof and origin == "rules" and found.status == VERIFIED:
                found = Finding(VERIFIED, f"The AI gave nothing. The meter row on the page gives {usage_proof}.", found.lines, found.score)
            elif value and origin == "rules" and found.status == VERIFIED:
                found = Finding(REVIEW, "Read from the text only. The image AI did not confirm it.", found.lines, found.score)
            if field == "seller" and found.status == VERIFIED and (other := rival_company(value, lines)):
                found = Finding(REVIEW, f"{RIVAL} {other}", found.lines, found.score)
            if field == "seller" and found.status == VERIFIED and (whole := longer_name(value, [lines[i] for i in found.lines])):
                found = Finding(REVIEW, f"{strict.LONGER}: {whole}", found.lines, found.score)
            if field == "tax" and is_rounding(value, lines):
                found = Finding(MISSING, f"No tax was found. The AI gave the rounding ({value}) here, so it was left out.")
                value = ""
            entry = {"value": value, "proposed": proposed, "status": found.status, "reason": found.reason,
                     "source": origin, "lines": list(found.lines), "score": found.score}
            if field == "seller" and value and alias and (known := alias(value)) and known != value:
                entry.update(value=known, source="memory", reason=f"{found.reason} You named this seller earlier (printed: {value}).")
            fields[field] = entry
        items, minus = [], set()
        names_below = evidence.names_below(proposal["items"], lines) if doc_type != "utility_bill" else {}
        for n, item in enumerate(proposal["items"]):
            item = {**item, "description": names_below.get(n, item["description"])}
            if doc_type != "utility_bill" and evidence.sum_line(item["description"]):
                continue  # the AI took a line of the sums for an item
            clean = {"description": item["description"], "amount": normalise("total", item["amount"], True),
                     "unit_price": normalise("total", item["unit_price"], True)}
            qty = parse_money(re.sub(r"(?i)\s*(pcs?|units?|x|kg|kwh)\.?$", "", item["quantity"]))
            clean["quantity"] = quantity_text(qty) if qty is not None else item["quantity"]
            found = evidence.check_item(clean, lines)
            if (parse_money(clean["amount"]) or 0) > 0 and (found.reason == evidence.MINUS_REASON or qty is not None and qty < 0):
                minus.add(len(items))
            # The lines of a bill are parts of its charges. Nothing stops for them, and a photo of two pages takes seconds to read again.
            if found.status == REVIEW and source == "ai" and doc_type != "utility_bill" and look_again():
                again = evidence.check_item(clean, second)
                if again.status == VERIFIED:
                    found = Finding(VERIFIED, again.reason, _same_place(again.lines, second, lines), again.score)
                else:
                    better, printed = repair.item_name(clean["description"], clean["amount"], [lines, second])
                    if better:
                        note = f"The AI read: {clean['description']}. Corrected with the printed text and the Malay word list."
                        clean["description"] = better
                        checks = [evidence.check_item(clean, lines), evidence.check_item(clean, second)]
                        proven = printed and any(c.status == VERIFIED for c in checks)
                        found = Finding(VERIFIED if proven else REVIEW, note, found.lines, found.score)
            items.append({**clean, "status": found.status, "reason": found.reason, "lines": list(found.lines)})
        for n, at in evidence.shifted(items, lines).items():
            items[n].update(status=REVIEW, reason=evidence.SHIFTED, lines=[at])
        items = _returned_items(items, fields, minus)
        proof.settle_total(fields, items, lines)
        return fields, items

    fields, items = answers_from(proposal)
    paused = None
    if not (source == "ai" and settings.second_ai_look and doc_type != "utility_bill" and lines and len(images) <= 3 and _in_doubt(fields, items)):
        pass
    elif pause:
        paused = {"proposal": proposal, "notes": list(notes), "calls": list(ai.calls)}
    else:
        want = doubtful(fields, items) if settings.short_second_look else None
        progress("The AI is looking a second time")
        try:
            others = _merge([ai.read_page(image, other_size=True, want=want) for image in images])
        except AIFailed:
            others = None
        if others:
            # Only the normal reading counts: the enlarged one often has the same wrong letter as the AI's second look.
            fields, items = _best_of(fields, items, *answers_from(others, want), {w for line in lines for w in WORDS.findall(line["text"].upper())})
            proof.settle_total(fields, items, lines)
    if doc_type == "utility_bill":
        def settle_bill():
            _bill_seller(fields, lines)
            _bill_date(fields, lines, settings.day_first)
            _bill_total(fields, lines)
        settle_bill()
        # The numbers of a bill prove each other, so the slow second reading of the print is only for what is still open after that.
        if any(_unproven(k, Finding(f["status"], f["reason"], tuple(f["lines"]))) for k, f in fields.items() if k not in ("address", "subtotal", "tax") and f["source"] == "ai"):
            may_look_again = True
            if look_again():
                fields, items = answers_from(proposal)
                settle_bill()
    elif not paused:
        proof.settle_small(fields, items)

    text = " ".join(line["text"].upper() for line in lines)
    currency = re.sub(r"[^A-Z]", "", proposal.get("currency", "").upper())
    currency = "MYR" if currency in ("RM", "MYR", "") and (currency or re.search(r"\bRM", text)) else currency
    if currency in ("", "MYR") and SINGAPORE.search(text) and not RINGGIT.search(text):
        currency = "SGD"  # a till in Singapore often prints no currency, and then the AI says MYR
    if len(currency) != 3:
        currency = settings.default_currency
    return {"doc_type": doc_type, "currency": currency, "fields": fields, "items": items,
            "items_note": items_note(items, fields), "first": paused, "notes": notes, "used_ai": source == "ai",
            "images": images, "lines": lines, "calls": list(ai.calls) if ai else [],
            "seconds": round(time.perf_counter() - started, 2)}


def similar_name(a: str, b: str) -> bool:
    return fuzz.partial_ratio(evidence.key(a), evidence.key(b)) >= 70 and min(len(evidence.key(a)), len(evidence.key(b))) >= 4
