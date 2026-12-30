"""Extra questions before a seller or an address may be called Verified.

evidence.check_text accepts an answer that is at least 90% the same as the printed text. That is not enough on its own:
"PANDAR TUN RAZAK" is 93% BANDAR TUN RAZAK, and "PETRONAS ABIE" is 100% printed, as a part of STESEN MINYAK PETRONAS ABIE.
These rules move such an answer from Verified to Needs review, with a reason. When the page itself shows the better answer,
it is offered in its place, but it stays in Needs review: only a person, or a second look of the AI, can settle it.
"""
import re
import unicodedata

from rapidfuzz import fuzz

from .evidence import key
from .repair import COMMON

WORD = re.compile(r"[^\W\d_]+")
COMPANY_END = re.compile(r"\bS\s?DN\b|\bBHD\b|\bBERHAD\b|\bS/B\b|\bENTERPRISE\b|\bTRADING\b|\bPLT\b", re.I)
PLACE = frozenset("JALAN JLN LORONG LRG TAMAN TMN KAMPUNG KG BANDAR BDR LOT NO UNIT PERSIARAN LEBUH SEKSYEN KAWASAN BATU TINGKAT "
                  "GROUND FLOOR LEVEL BLOCK BLOK PT JOHOR SELANGOR PENANG KUALA LUMPUR".split())
START = re.compile(r"\s*\W*(?:NO\b|LOT\b|UNIT\b|SUITE\b|BLOCK\b|BLK\b|PT\b|[A-Z]{0,2}-?\d)", re.I)
KIND = re.compile(r"\W*(?:RESTAURANT|RESTORAN|KEDAI(?:\s+MAKAN)?|KLINIK|FARMASI|PHARMACY|STESEN\s+MINYAK|HOTEL|CAFE|KAFE)\W*", re.I)
NOT_NAME = re.compile(r"DIMILIKI|OWNED|OPERATED|\bBY\b|COMPANY|WELCOME|SELAMAT|\bREG|\bROC\b|\bGST\b|\bSST\b|\bCO\b\W*\bNO\b|INVOICE|RECEIPT|\bBILL?\b|\bCOPY\b|SALINAN|\bTEL", re.I)
POSTCODE = re.compile(r"(?<![\w-])\d{5}(?![\w-])")
NUMBER_LABEL = re.compile(r"\b(?:GST|SST|REG|INV|INVOICE|BILL|NO|TEL|FAX)\b", re.I)
REG_NUMBER = re.compile(r"[(\[][^)\]]*\d{4}[^)\]]*[)\]]?")
SHOP = re.compile(r"SHOP|STATIONERY|PHARMACY|FARMASI|KLINIK|CLINIC|HARDWARE|BAKERY|RESTAURANT|RESTORAN|CAFE|KAFE|KOPITIAM|SUPERMARKET|SUPERSTORE|"
                  r"MINIMARKET|HOTEL|\bMART\b|\bSTORE\b|KEDAI|PETRONAS|SHELL|PETRON\b|CALTEX|BHPETROL", re.I)
BRANCH = re.compile(r"\s*\([^)\d]{4,}\)\s*")
ALIKE = str.maketrans("0158L", "OISBI")

# Why another printed text is offered in place of the answer.
RAN_ON = "The name ran on into the next printed line."
LONGER = "The printed name is longer"
LINE_ABOVE = "The line above belongs to this name."
NAME_FIRST = "It began with a name, not with the address."


def fold(text: str) -> str:
    """Letters that a text reader mixes up count as the same: 0 and O, 1, I and L, 5 and S, 8 and B, É and E."""
    plain = unicodedata.normalize("NFKD", str(text))
    return key("".join(c for c in plain if not unicodedata.combining(c))).translate(ALIKE)


def _words(text: str) -> list[str]:
    return [w.upper() for w in WORD.findall(text)]


def misread_word(value: str, readings: list[list[dict]]) -> tuple[str, str]:
    """(word of the answer that is printed nowhere, the one known word on the page most like it), or ("", "")."""
    printed = ["".join(fold(line["text"]) for line in lines) for lines in readings]
    known = {w for lines in readings for line in lines for w in _words(line["text"]) if w in COMMON}
    for word in _words(value):
        if len(word) < 4 or word in COMMON or any(fold(word) in p for p in printed):
            continue
        near = [w for w in known if len(w) == len(word) and fuzz.ratio(w, word) >= 75]
        return word, near[0] if len(near) == 1 else ""
    return "", ""


def _outside(line: str, wanted: str, where: int) -> str:
    """The real words of a printed line in front of and behind the answer. A registration number is not a word."""
    end, seen, out = where + len(wanted), 0, []
    for word in REG_NUMBER.sub(" ", line).split():
        size = len(fold(word))
        if (seen + size <= where or seen >= end) and re.search(r"[^\W\d_]{2}", word):
            out.append(word)
        seen += size
    return " ".join(out)


def _seller(value: str, lines: list[dict], used: tuple) -> tuple[str, str]:
    texts, wanted = [lines[i]["text"].strip() for i in used], fold(value)
    if len(texts) > 1 and COMPANY_END.search(" ".join(texts[:-1])) and not COMPANY_END.search(texts[-1]) and texts[-1][0] not in "([":
        last = next(n for n, t in enumerate(texts) if COMPANY_END.search(t))
        return RAN_ON, " ".join(texts[:last + 1])
    if len(texts) > 1:
        rest = " ".join(texts[1:])
        own = set(_words(rest)) - {"SDN", "BHD", "BERHAD", "CO", "M", "KL", "ENTERPRISE", "TRADING", "PLT"}
        twice = _words(texts[0])[:2] == _words(rest)[:2] and len(_words(rest)) > 2 and COMPANY_END.search(rest)  # OLD TOWN WHITE COFFEE, OLD TOWN KOPITIAM SDN BHD
        if fold(texts[0]) in fold(rest) or twice or (SHOP.search(texts[0]) and not KIND.fullmatch(texts[0]) and COMPANY_END.search(rest) and own):
            return "Two printed names were joined.", rest
    if len(texts) == 1:
        number = REG_NUMBER.search(texts[0])  # "SYARIKAT SESCO BERHAD (672931-A) sarawakenergy": what stands behind the registration number is a logo
        if number and COMPANY_END.search(texts[0][:number.start()]) and wanted in fold(texts[0][:number.start()]):
            texts[0] = texts[0][:number.start()].strip()
        where = fold(texts[0]).find(wanted)
        extra = _outside(texts[0], wanted, where) if where >= 0 else ""
        if extra and not NOT_NAME.search(extra):
            return f"{LONGER}.", REG_NUMBER.sub(" ", texts[0]).strip(" ,.-")
    if above := _beside(lines, used[0], -1):
        if KIND.fullmatch(above) and not wanted.startswith(fold(above)):
            return LINE_ABOVE, f"{above.strip()} {value}"
    if below := _beside(lines, used[-1], 1):
        if BRANCH.fullmatch(below) and PLACE & set(_words(below)) and fold(below) not in wanted:
            return "The line below belongs to this name.", f"{value} {below.strip()}"
    return "", ""


def _beside(lines: list[dict], at: int, step: int) -> str:
    """The printed line above (-1) or below (1), on the same page."""
    other = at + step
    return lines[other]["text"] if 0 <= other < len(lines) and lines[other]["page"] == lines[at]["page"] else ""


def _address(value: str, lines: list[dict], used: tuple) -> tuple[str, str]:
    first, words = lines[used[0]]["text"], _words(value)
    if (len(used) > 1 and START.match(lines[used[1]]["text"]) and not START.match(value) and words and words[0] not in PLACE
            and fold(value).startswith(fold(first)) and fold(first)):
        left, cut = len(fold(first)), 0
        while len(fold(value[:cut])) < left:
            cut += 1
        return NAME_FIRST, value[cut:].strip(" ,.-")
    if not POSTCODE.search(value):
        for i in (*used, used[-1] + 1):
            text = lines[i]["text"] if i < len(lines) else ""
            found = POSTCODE.search(text)
            if found and not NUMBER_LABEL.search(text[:found.start()]):
                at_end = i > used[-1] and not text[:found.start()].strip()
                return f"The postcode {found[0]} is printed next to it, but was missing.", f"{value.strip(' ,')} {found[0]}" if at_end else ""
    return "", ""


def doubt(field: str, value: str, lines: list[dict], used: tuple, again) -> tuple[str, str]:
    """(why a Verified seller or address must still be seen by a person, a better answer from the page or "").

    ("", "") when nothing is wrong. again: gives the second reading of the printed text. It takes time, so it is
    only called when a word is in doubt."""
    if not used:
        return "", ""
    problem = (_seller if field == "seller" else _address)(value, lines, used)
    if problem[0]:
        return problem
    if misread_word(value, [lines])[0]:
        word, near = misread_word(value, [lines, again()])
        if word:
            better = re.sub(rf"\b{re.escape(word)}\b", near if value.isupper() else near.title(), value, flags=re.I) if near else ""
            return f'The word "{word}" is not printed like that.', better
    return "", ""


def other_name(seller: str, lines: list[dict], used: tuple) -> str:
    """The shop name printed above the company name, when the answer is the company. Both are true, so this is only a note."""
    if not used or not COMPANY_END.search(seller):
        return ""
    for i in range(min(used[0], 4)):
        text = lines[i]["text"].strip(" *.,-")
        if (SHOP.search(text) and not NOT_NAME.search(text) and not START.match(text)
                and not PLACE & set(_words(text)) and not fold(text) in fold(seller) and lines[i]["page"] == lines[used[0]]["page"]):
            return text
    return ""


HEADING = re.compile(r"TAX\s*INV|INVOIS|RESIT|THANK|TERIMA|VISIT|REFUND|EXCHANG|GOODS|PLEASE|WWW|HTTP|@|OPEN|HOTLINE|CASH\s*(?:BILL|SALE)|OFFICIAL|TABLE|ORDER|BILL|DATE|PAX|GUEST", re.I)


# A line counts as the name on the shop sign only when it says so itself: with a kind of shop, or a chain that everybody knows.
# In 7.8 the AI chose among all lines near the top, and 11 of its 18 choices were people, malls, streets or "MasterCard".
SIGN = re.compile(r"\bSHOP\b|STATIONERY|PHARMACY|FARMASI|\bKLINIK\b|\bCLINIC\b|HARDWARE|BAKERY|RESTAURANT|RESTORAN|\bCAF[EÉ]\b|\bKAFE\b|KOPITIAM|SUPERMARKET|"
                  r"SUPERSTORE|HYPERMARKET|MINI\s*MARKET|\bHOTEL\b|\bMART\b|\bSTORE\b|\bKEDAI\b|\bPASARAYA\b|\bBISTRO\b|\bBOOKSTORE\b|SHOP$|"
                  r"\bPETRONAS\b|\bSHELL\b|\bPETRON\b|\bCALTEX\b|\bBHPETROL\b|\bIKEA\b|\bWATSONS\b|\bGUARDIAN\b|7-?ELEVEN|\bKFC\b|MCDONALD|\bTESCO\b|\bAEON\b|"
                  r"\bLOTUS'?S\b|\bGIANT\b|\bMYDIN\b|\bECONSAVE\b|\bSTARBUCKS\b|OLD ?TOWN|\bNANDO'?S\b|\bDAISO\b|\bMR\.? ?D\.?I\.?Y", re.I)
NOT_SIGN = re.compile(r"SHOP(?:PING|\s*(?:NO|LOT)\b|\s*\W?\d)|\bAT\b|\bYOUR?\b|\bOUR\b|\bFROM\b|\bCARD\b|\bPOINTS?\b|\bMEMBER|\bCASHIER|\bSTORE\s*(?:NO|ID|CODE|:)", re.I)

UNIT = re.compile(r"[A-Z]{1,3}[-.]?\d", re.I)  # G4. TESCO: a unit in a mall


def shop_sign(lines: list[dict], seller: str) -> str:
    """The name on the shop sign, when it is printed near the top and is another name than the seller. Otherwise ""."""
    return next((text for text in _other_names(lines, seller) if SIGN.search(text) and not NOT_SIGN.search(text) and not UNIT.match(text)), "")


FUEL = re.compile(r"\W*(PETRONAS|SHELL|PETRON|CALTEX|BHPETROL)\b\W*", re.I)


def station(seller: str, lines: list[dict]) -> str:
    """A fuel brand is on the sign of many stations, so it does not say who sold the fuel.

    'PETRONAS' -> 'STESEN MINYAK PETRONAS ABIE', and 'PETRONAS Roshan Jaan Enterprise' -> 'Roshan Jaan Enterprise', when it is printed like that."""
    brand = FUEL.match(seller)
    if not brand:
        return seller
    top = []
    for line in lines[:6]:
        text = re.sub(r"\s+", " ", line["text"]).strip(" *.,-")
        if line["page"] or START.match(text) or PLACE & set(_words(text)):
            break  # the address begins here
        top.append(text)
    rest = seller[brand.end():]
    if rest:
        alone = any(fold(t) == fold(brand[1]) for t in top)
        return next((t for t in top if alone and fold(t) == fold(rest)), seller)
    return next((t for t in top if len(re.sub(r"[\W\d_]", "", t)) >= len(brand[1]) + 3 and not NOT_NAME.search(t) and not HEADING.search(t)
                 and (re.search(rf"\b{brand[1]}\b", t, re.I) or COMPANY_END.search(t))), seller)


def _other_names(lines: list[dict], seller: str) -> list[str]:
    """Printed lines near the top that are not the seller, a heading or an address."""
    out, own = [], fold(seller)
    for line in lines[:7]:
        text = re.sub(r"\s+", " ", line["text"]).strip(" *.,-:=~")
        if line["page"] or not own:
            break
        if START.match(text) and re.search(r"\d", text[:12]) and PLACE & set(_words(text)):
            break  # the address begins here
        letters = re.sub(r"[\W\d_]", "", text)
        if (len(letters) < 4 or text[0] in "([" or not letters.isascii() or sum(c.isdigit() for c in text) > 3 or NOT_NAME.search(text) or HEADING.search(text)
                or PLACE & set(_words(text)[:1]) or COMPANY_END.search(text)):
            continue
        mine = fold(text)
        if mine in own or own in mine or fuzz.partial_ratio(mine, own) >= 80:
            continue
        out.append(text)
    return out
