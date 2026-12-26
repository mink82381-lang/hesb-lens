"""Build the Excel file."""
import io
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal, InvalidOperation

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo

from .db import Store
from .pipeline import DATES, LABELS, MONEY_FIELDS
from .understand import group_totals, summary

TYPES = {"receipt": "Receipt", "invoice": "Invoice", "utility_bill": "Utility bill"}
STATE_NAMES = {"queued": "Waiting", "reading": "Reading", "review": "Needs review", "ready": "Ready to approve",
               "approved": "Approved", "failed": "Could not read"}
NO_FOLDER = "No folder"
REST = "Not in the items (tax, discount, rounding, missing amounts)"
HEAD = PatternFill("solid", fgColor="1F3A3A")
FILLS = {"Needs review": PatternFill("solid", fgColor="FCE9C4"), "Not found": PatternFill("solid", fgColor="E8E8E4"),
         "Verified": PatternFill("solid", fgColor="D5EDDD"), "Confirmed": PatternFill("solid", fgColor="D5EDDD")}
MAIN = ("seller", "address", "date", "number", "subtotal", "tax", "total")
BILL = ("account_number", "period_start", "period_end", "usage_kwh", "previous_balance", "current_charges", "due_date")


def typed(name: str, value: str):
    """Real numbers and dates, so Excel can add and sort them. Unclear text stays text."""
    if not value:
        return None
    if name in DATES:
        try:
            return date.fromisoformat(value)
        except ValueError:
            return value
    if name in MONEY_FIELDS or name in ("usage_kwh", "quantity", "unit_price", "amount"):
        try:
            number = Decimal(value)
            return number if number.is_finite() else value
        except InvalidOperation:
            return value
    return value


def _put(ws, row: int, col: int, value, money=False, bold=False):
    if isinstance(value, str):
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value)
    cell = ws.cell(row, col, value)
    if isinstance(value, str):
        cell.data_type = "s"  # text from a document must never run as a formula
        cell.alignment = Alignment(vertical="top", wrap_text=len(value) > 40)
    elif isinstance(value, date):
        cell.number_format = "dd/mm/yyyy"
    elif money:
        cell.number_format = "#,##0.00"
    if bold:
        cell.font = Font(bold=True)
    return cell


def _sheet(wb, title: str, heads: list[str], widths: list[int]):
    ws = wb.create_sheet(title)
    for i, (head, width) in enumerate(zip(heads, widths), 1):
        cell = ws.cell(1, i, head)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
        ws.column_dimensions[get_column_letter(i)].width = width
    ws.freeze_panes = "A2"
    return ws


def _table(ws, name: str) -> None:
    """A named Excel table: Excel can filter it, and Power BI finds it with its column names."""
    if ws.max_row > 1:  # Excel calls a table without a row damaged
        table = Table(displayName=name + "Table", ref=ws.dimensions)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=False)
        ws.add_table(table)


def folder_of(doc: dict) -> str:
    return doc["folder"] or NO_FOLDER


def totals(docs: list[dict], group) -> dict:
    """{(group name, currency): [count, sum]} for documents with a clear total."""
    out = defaultdict(lambda: [0, Decimal(0)])
    for d in docs:
        amount = typed("total", d["fields"].get("total", {}).get("value", ""))
        if isinstance(amount, Decimal):
            entry = out[(group(d), d["currency"])]
            entry[0] += 1
            entry[1] += amount
    return dict(out)


def month_of(doc: dict) -> str:
    value = typed("date", doc["fields"].get("date", {}).get("value", ""))
    return value.strftime("%Y-%m") if isinstance(value, date) else "No date"


def item_totals(docs: list[dict]) -> dict:
    """{(item group, currency): [items, sum]}"""
    out = defaultdict(lambda: [0, Decimal(0)])
    for d in docs:
        for group, count, amount in group_totals(d["items"]):
            entry = out[(group, d["currency"])]
            entry[0] += count
            entry[1] += amount
        # The rest of the total, so that this table adds up to the same amount as the others.
        total = typed("total", d["fields"].get("total", {}).get("value", ""))
        if isinstance(total, Decimal):
            rest = total - sum((a for _, _, a in group_totals(d["items"])), Decimal(0))
            if rest:
                out[(REST, d["currency"])][1] += rest
    return {k: v for k, v in out.items() if v[0] or v[1]}


def in_period(docs: list[dict], start: str, end: str) -> tuple[list[dict], int]:
    """Documents dated inside the period, and how many had no clear date to compare."""
    if not start and not end:
        return docs, 0
    kept, undated = [], 0
    for d in docs:
        day = typed("date", d["fields"].get("date", {}).get("value", ""))
        if not isinstance(day, date):
            undated += 1
        elif (not start or day.isoformat() >= start) and (not end or day.isoformat() <= end):
            kept.append(d)
    return kept, undated


def load(store: Store, only_approved: bool, folder: int | None = None) -> list[dict]:
    states = ("approved",) if only_approved else ("approved", "ready", "review")
    ids = sorted(d["id"] for s in states for d in store.documents(s, limit=1_000_000, folder=folder)[0])
    return [store.document(i) for i in ids]


def build(store: Store, only_approved: bool = True, start: str = "", end: str = "", folder: int | None = None) -> bytes:
    docs, undated = in_period(load(store, only_approved, folder), start, end)
    wb = Workbook()
    ws = wb.active
    ws.title = "Summary"
    _put(ws, 1, 1, "HESB Lens summary").font = Font(bold=True, size=14)
    _put(ws, 2, 1, "Approved documents only" if only_approved else "All documents, including ones that nobody has approved yet")
    if start or end:
        _put(ws, 3, 1, f"Dated from {start or 'the beginning'} to {end or 'today'}" + (f". {undated} without a clear date left out" if undated else ""))
    if folder is not None:
        _put(ws, 4, 1, "Folder: " + next((f["name"] for f in store.folders() if f["id"] == folder), NO_FOLDER))
    ws.column_dimensions["A"].width = 44
    for col in "BCD":
        ws.column_dimensions[col].width = 16
    row = 6
    for title, unit, found in (("By month", "Documents", totals(docs, month_of)),
                               ("By seller", "Documents", totals(docs, lambda d: d["fields"].get("seller", {}).get("value") or "No seller")),
                               ("By category", "Documents", totals(docs, lambda d: d["category"] or "No category")),
                               *([("By folder", "Documents", totals(docs, folder_of))] if folder is None and any(d["folder_id"] for d in docs) else []),
                               ("By item group", "Items", item_totals(docs))):
        for col, head in enumerate((title, unit, "Currency", "Total"), 1):
            cell = _put(ws, row, col, head)
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
        row += 1
        for (name, currency), (count, amount) in sorted(found.items()):
            _put(ws, row, 1, name), _put(ws, row, 2, count), _put(ws, row, 3, currency), _put(ws, row, 4, amount, money=True)
            row += 1
        row += 1

    ws = _sheet(wb, "Documents", ["ID", "File", "State", "Type", "Currency", "Category", *(LABELS[f] for f in MAIN), "Answers to check", "Summary", "Shop name", "Folder"],
                [7, 26, 16, 13, 10, 18, 34, 44, 12, 20, 12, 12, 12, 30, 70, 30, 24])
    for r, d in enumerate(docs, 2):
        for c, value in enumerate((d["id"], d["name"], STATE_NAMES[d["state"]], TYPES[d["doc_type"]], d["currency"], d["category"]), 1):
            _put(ws, r, c, value)
        for c, name in enumerate(MAIN, 7):
            f = d["fields"].get(name)
            cell = _put(ws, r, c, typed(name, f["value"]) if f else None, money=name in MONEY_FIELDS)
            if f and f["status"] in ("Needs review", "Not found"):
                cell.fill = FILLS[f["status"]]
        _put(ws, r, 7 + len(MAIN), ", ".join(LABELS[k] for k, f in d["fields"].items() if f["status"] == "Needs review"))
        _put(ws, r, 8 + len(MAIN), summary(d))
        _put(ws, r, 9 + len(MAIN), d["shop"])
        _put(ws, r, 10 + len(MAIN), folder_of(d))
    _table(ws, "Documents")

    ws = _sheet(wb, "Items", ["Document ID", "Seller", "Date", "Item as printed", "Item in English", "Group", "Quantity", "Unit price", "Amount", "Currency", "Status", "Folder"],
                [12, 34, 12, 44, 44, 22, 10, 12, 12, 10, 14, 24])
    r = 2
    for d in docs:
        for item in d["items"]:
            seller, day = (d["fields"].get(k, {}).get("value", "") for k in ("seller", "date"))
            row_values = (d["id"], seller, typed("date", day), item["description"],
                          item["english"] or item["description"], item["grp"], typed("quantity", item["quantity"]),
                          typed("unit_price", item["unit_price"]), typed("amount", item["amount"]), d["currency"], item["status"])
            for c, value in enumerate(row_values, 1):
                cell = _put(ws, r, c, value, money=c in (8, 9))
            cell.fill = FILLS.get(item["status"], PatternFill())
            _put(ws, r, 12, folder_of(d))
            r += 1
    _table(ws, "Items")

    bills = [d for d in docs if d["doc_type"] == "utility_bill"]
    if bills:
        ws = _sheet(wb, "Utility bills", ["Document ID", "Seller", *(LABELS[f] for f in BILL), "Total", "Cost per kWh"],
                    [12, 34, 20, 13, 13, 18, 17, 16, 13, 12, 14])
        for r, d in enumerate(bills, 2):
            value = lambda k: typed(k, d["fields"].get(k, {}).get("value", ""))
            _put(ws, r, 1, d["id"]), _put(ws, r, 2, value("seller"))
            for c, name in enumerate(BILL, 3):
                _put(ws, r, c, value(name), money=name in MONEY_FIELDS)
            _put(ws, r, 10, value("total"), money=True)
            charges, used = value("current_charges"), value("usage_kwh")
            if isinstance(charges, Decimal) and isinstance(used, Decimal) and used > 0:
                ws.cell(r, 11, round(charges / used, 4)).number_format = "0.0000"

    ws = _sheet(wb, "Corrections", ["Document ID", "Field", "Before", "After", "When"], [12, 20, 44, 44, 20])
    r = 2
    for d in docs:
        for x in reversed(d["corrections"]):
            for c, value in enumerate((d["id"], x["what"], x["before"], x["after"], x["at"].replace("T", " ")), 1):
                _put(ws, r, c, value)
            r += 1
    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()
