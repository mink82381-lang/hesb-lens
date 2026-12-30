"""Simple guesses from the printed text alone.

Used when the image AI is off or leaves a field empty. These are always "Needs review":
one reading alone is never enough to call an answer Verified.
"""
import re

from .evidence import NOT_THE_DATE, amounts
from .total_check import find_total
from .values import find_dates, money_text

COMPANY = re.compile(r"\bS\s?DN\b|\bBHD\b|BERHAD|ENTERPRISE|TRADING|RESTAURANT|RESTORAN|\bSTORE|MARKET|\bCAFE|\bPLT\b|\bLTD\b")
ADDRESS = re.compile(r"JALAN|\bJLN\b|LORONG|TAMAN|\bLOT\b|\bNO\.?\s?\d|\b\d{5}\b|PERSIARAN|SELANGOR|JOHOR|KUALA LUMPUR|KEDAH|PENANG|PERAK")
NOT_ADDRESS = re.compile(r"\bTEL|\bFAX|GST|SST|REG|INVOICE|RECEIPT|\bBILL|DATE|CASHIER|WWW|@|TOTAL")
NUMBER = re.compile(r"(?:\bNO\.?\s*(?:RESIT|INVOIS|BIL)\b|(?:RECEIPT|INVOICE|INV|BILL|DOC(?:UMENT)?|RESIT|TRANS(?:ACTION)?)\s*(?:NO|NUM(?:BER)?|#|ID)\b)\s*[.:#]*\s*([A-Z0-9][A-Z0-9/\-]{3,})")
SUBTOTAL = re.compile(r"SUB\s*-?\s*TOTAL|TOTAL\s*(?:\(?EXCL|BEFORE)")
UTILITY = re.compile(r"\bKWH\b|TENAGA NASIONAL|\bTNB\b|SYARIKAT AIR|AIR SELANGOR|METER READING|BACAAN METER|\bMMBTU\b|\bRTH\b")
INVOICE = re.compile(r"\bTAX INVOICE\b|\bINVOICE\b|\bINVOIS\b")


def guess(lines: list[dict], day_first: bool = True) -> dict:
    texts = [line["text"].upper() for line in lines]
    out = {"seller": "", "address": "", "date": "", "number": "", "subtotal": "", "total": "",
           "doc_type": "receipt"}
    whole = "\n".join(texts)
    if UTILITY.search(whole):
        out["doc_type"] = "utility_bill"
    elif INVOICE.search(whole) and not re.search(r"CASH|CHANGE|TUNAI|BAKI", whole):
        out["doc_type"] = "invoice"

    top = [i for i, t in enumerate(texts[:12]) if len(re.findall("[A-Z]", t)) >= 4]
    named = [i for i in top if COMPANY.search(texts[i])]
    if top:
        at = (named or top)[0]
        out["seller"] = lines[at]["text"]
        near = [i for i in range(at + 1, min(at + 9, len(texts)))
                if ADDRESS.search(texts[i]) and not NOT_ADDRESS.search(texts[i])]
        if near:
            block = [i for i in range(near[0], near[-1] + 1) if not NOT_ADDRESS.search(texts[i])]
            out["address"] = " ".join(lines[i]["text"] for i in block[:6])
    for text in texts:
        found = find_dates(text, day_first)
        if found and not NOT_THE_DATE.search(text):
            out["date"] = found[0].isoformat()
            break
    match = NUMBER.search(whole)
    if match:
        out["number"] = match[1]
    for text in texts:
        if SUBTOTAL.search(text) and amounts(text):
            out["subtotal"] = money_text(amounts(text)[-1])
            break
    out["total"] = money_text(find_total(texts))
    return out
