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
          "account_number": "Account number", "period_start": "Period start", "period_end": "Period end",
          "usage_kwh": "Energy used (kWh)", "previous_balance": "Previous balance",
          "current_charges": "Current charges", "due_date": "Due date"}
DATES = {"date", "period_start", "period_end", "due_date"}
MONEY_FIELDS = {"subtotal", "tax", "total", "previous_balance", "current_charges"}

SUBTOTAL_LABEL = re.compile(r"SUB\s*-?\s*TOTAL|EXCL|BEFORE|JUMLAH KECIL|SUB\s*-?JUMLAH|SEBELUM|TAXABLE|AMOUNT|T[O0]TAL")
TAX_LABEL = re.compile(r"G\.?S\.?T|\bTAX|SST|CUKAI|SERVICE")
PREVIOUS_LABEL = re.compile(r"PREVIOUS|ARREARS|TERDAHULU|TUNGGAKAN|BROUGHT FORWARD|OUTSTANDING")
CURRENT_LABEL = re.compile(r"CURRENT|SEMASA|THIS MONTH|BULAN INI")
DUE_LABEL = re.compile(r"DUE|SEBELUM|BEFORE|BY\b|TARIKH AKHIR")
PERIOD_LABEL = re.compile(r"PERIOD|TEMPOH|FROM|DARI|\bTO\b|HINGGA|\s-\s")
KWH = re.compile(r"KWH|KW\.?J|USAGE|PENGGUNAAN|CONSUMPTION")


def normalise(name: str, value: str, day_first: bool) -> str:
    """One exact form for each date and amount. Anything unclear is kept as it was read."""
    value = (value or "").strip()
    if name in DATES:
        d = parse_date(value, day_first)
        return d.isoformat() if d else value
    if name in MONEY_FIELDS:
        m = parse_money(value)
        return money_text(m) if m is not None else value
    if name == "usage_kwh":
        m = parse_money(re.sub(r"(?i)kwh", "", value))
        return quantity_text(m) if m is not None else value
    return value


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
    """Join the answers of several pages: heading from the first, totals from the last."""
    out = {"doc_type": pages[0]["doc_type"], "items": [i for p in pages for i in p["items"]]}
    for name in (*FIELDS, "currency"):
        order = reversed(pages) if name in MONEY_FIELDS else pages
        out[name] = next((p[name] for p in order if p.get(name)), "")
    return out


def is_rounding(value: str, lines: list[dict]) -> bool:
    """The AI sometimes gives the rounding amount as the tax."""
    amount = parse_money(value)
    where = evidence._printed(amount, lines) if amount is not None else ()
    texts = [lines[i]["text"].upper() for i in where]
    return bool(texts) and all(ROUNDING.search(t) and not TAX_LABEL.search(t) for t in texts)


def check_usage(value: str, lines: list[dict]) -> Finding:
    wanted = parse_money(value)
    if not value:
        return Finding(MISSING, "Nothing was found for this field.")
    if wanted is None:
        return Finding(REVIEW, "This is not a clear number.")
    seen = None
    for i, line in enumerate(lines):
        numbers = [parse_money(n) for n in re.findall(r"(?<![\d.,])\d[\d,]*(?:\.\d+)?", line["text"])]
        if wanted in numbers:
            if KWH.search(line["text"].upper()):
                return Finding(VERIFIED, "Printed next to the matching label.", (i,))
            seen = i if seen is None else seen
    if seen is not None:
        return Finding(REVIEW, "Printed on the page, but without a clear label.", (seen,))
    return Finding(REVIEW, "This number was not found in the printed text.")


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
        if name == "date" and found.status == VERIFIED and day > date.today() + timedelta(days=1):
            return Finding(REVIEW, "This date is in the future.", found.lines)
        return found
    if name == "total":
        return evidence.check_total(value, lines)
    if name == "usage_kwh":
        return check_usage(value, lines)
    label = {"subtotal": SUBTOTAL_LABEL, "tax": TAX_LABEL, "previous_balance": PREVIOUS_LABEL,
             "current_charges": CURRENT_LABEL}[name]
    return evidence.check_labelled_money(value, lines, label)


def _bill_total(fields: dict, lines: list[dict]) -> None:
    """On a bill, previous balance + current charges = amount to pay is strong proof."""
    total, previous, current = (parse_money(fields[k]["value"]) for k in ("total", "previous_balance", "current_charges"))
    if None in (total, previous, current):
        return
    proved = all(fields[k]["status"] == VERIFIED for k in ("previous_balance", "current_charges"))
    if previous + current == total:
        where = evidence._printed(total, lines)
        if proved and where and fields["total"]["status"] != VERIFIED:
            fields["total"].update(status=VERIFIED, lines=list(where[-1:]),
                                   reason="Previous balance + current charges = this amount.")
    elif fields["total"]["status"] == VERIFIED:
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


# The AI read what is printed, but the page itself leaves the question open. Reading it again does not settle that.
OPEN_QUESTIONS = (evidence.NOT_PROVEN, evidence.DAY_MONTH)


def _replaced(total: dict) -> bool:
    read = parse_money(total["proposed"] or "")
    return read is not None and read != parse_money(total["value"])


def _in_doubt(fields: dict, items: list[dict]) -> bool:
    """Is there an answer that a second look could correct?

    An amount that is printed nowhere, or a page with several dates, says that the AI may have misread more on this page,
    even when the page itself has settled that one answer."""
    if fields["date"]["reason"] == evidence.WITH_TIME or _replaced(fields["total"]) or any(UNPRINTED in fields[k]["reason"] for k in ("subtotal", "tax")):
        return True
    return any(fields[k]["status"] != VERIFIED and fields[k]["reason"] not in OPEN_QUESTIONS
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
                answers.append(ai.read_page(image))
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

    def look_again() -> list[dict]:
        """The printed text of the enlarged pages. Read only when an answer is in doubt, and only once."""
        if not second and lines and any(photos):
            progress("Looking again at the faint parts")
            for n, image in enumerate(images):
                if photos[n]:
                    second.extend({**line, "page": n} for line in ocr.read_again(image))
        return second

    names = list(FIELDS)
    if doc_type == "utility_bill":
        names += UTILITY_FIELDS
        extra = dict.fromkeys(UTILITY_FIELDS, "")
        if source == "ai":
            for n, image in enumerate(images[:3]):
                progress("The AI is reading the bill details")
                try:
                    for k, v in ai.read_utility(image).items():
                        extra[k] = extra[k] or v
                except AIFailed:
                    continue
            if not any(extra.values()):
                notes.append("The bill details could not be read. Please fill them in.")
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
                value, repaired = whole, f"{ENDING} {" ".join(proposed.split()[-2:]).rstrip(".")}. Please check it."
            if field == "tax" and (alone := without_service_charge(value, lines)):
                value, repaired = alone, f"The AI gave {proposed}, which includes the service charge. Only the tax is kept."
            found, where = check(field, value, lines, settings.day_first), None
            if value and origin == "ai" and _unproven(field, found) and look_again():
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
                why, better = strict.doubt(field, value, page, used, lambda: lines if page is second else look_again())
                if why:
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
            if value and origin == "rules" and found.status == VERIFIED:
                found = Finding(REVIEW, "Read from the text only. The image AI did not confirm it.", found.lines, found.score)
            if field == "seller" and found.status == VERIFIED and (other := rival_company(value, lines)):
                found = Finding(REVIEW, f"{RIVAL} {other}", found.lines, found.score)
            if field == "seller" and found.status == VERIFIED and (whole := longer_name(value, [lines[i] for i in found.lines])):
                found = Finding(REVIEW, f"The printed name is longer: {whole}", found.lines, found.score)
            if field == "tax" and is_rounding(value, lines):
                found = Finding(MISSING, f"No tax was found. The AI gave the rounding ({value}) here, so it was left out.")
                value = ""
            entry = {"value": value, "proposed": proposed, "status": found.status, "reason": found.reason,
                     "source": origin, "lines": list(found.lines), "score": found.score}
            if field == "seller" and value and alias and (known := alias(value)) and known != value:
                entry.update(value=known, source="memory", reason=f"{found.reason} You named this seller earlier (printed: {value}).")
            fields[field] = entry
        items, minus = [], set()
        for item in proposal["items"]:
            if doc_type != "utility_bill" and evidence.sum_line(item["description"]):
                continue  # the AI took a line of the sums for an item
            clean = {"description": item["description"], "amount": normalise("total", item["amount"], True),
                     "unit_price": normalise("total", item["unit_price"], True)}
            qty = parse_money(re.sub(r"(?i)\s*(pcs?|units?|x|kg|kwh)\.?$", "", item["quantity"]))
            clean["quantity"] = quantity_text(qty) if qty is not None else item["quantity"]
            found = evidence.check_item(clean, lines)
            if (parse_money(clean["amount"]) or 0) > 0 and (found.reason == evidence.MINUS_REASON or qty is not None and qty < 0):
                minus.add(len(items))
            if found.status == REVIEW and source == "ai" and look_again():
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
        _bill_total(fields, lines)

    text = " ".join(line["text"].upper() for line in lines)
    currency = re.sub(r"[^A-Z]", "", proposal.get("currency", "").upper())
    currency = "MYR" if currency in ("RM", "MYR", "") and (currency or re.search(r"\bRM", text)) else currency
    if len(currency) != 3:
        currency = settings.default_currency
    return {"doc_type": doc_type, "currency": currency, "fields": fields, "items": items,
            "items_note": items_note(items, fields), "first": paused, "notes": notes, "used_ai": source == "ai",
            "images": images, "lines": lines, "calls": list(ai.calls) if ai else [],
            "seconds": round(time.perf_counter() - started, 2)}


def similar_name(a: str, b: str) -> bool:
    return fuzz.partial_ratio(evidence.key(a), evidence.key(b)) >= 70 and min(len(evidence.key(a)), len(evidence.key(b))) >= 4
