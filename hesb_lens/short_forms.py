"""Understand handwritten Malay short forms, and what the page says around an item. No AI is used here.

A laundry once wrote "2 psg b.kurung" (2 sets of baju kurung) beside the printed words "Basuh dan kering" (wash and dry).
The AI saw only the short form and the company name, and made it "2 packs of Baking Flour".
"""
import re
import tomllib
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from rapidfuzz import fuzz

from .evidence import key
from .repair import list_entry, malay

TOP = 8  # lines at the top of a page where a shop says what it does
PAIRS = re.compile(r"shoe|sock|slipper|glove", re.I)


@cache
def _file() -> dict:
    listed = tomllib.loads((Path(__file__).parent / "malay_short.toml").read_text(encoding="utf-8"))
    return {part: {k.upper(): v for k, v in listed.get(part, {}).items()} for part in ("words", "units", "extras", "laundry", "trades")}


@cache
def _local() -> dict:
    return tomllib.loads((Path(__file__).parent / "malay_local.toml").read_text(encoding="utf-8"))


@cache
def names() -> dict[str, str]:
    """Whole item names with their English: the word list and everyday Malay."""
    return {**{k.upper(): v for k, v in _local()["names"].items()}, **malay()}


@cache
def every_word() -> dict[str, str]:
    """The names, and single words such as JAHIT."""
    return {**{k.upper(): v for k, v in _local()["single"].items()}, **names()}


def _one_of(entries) -> str:
    return "|".join(re.escape(k) for k in sorted(entries, key=len, reverse=True))


@dataclass
class Name:
    """An item name in full Malay. count and unit come from words such as '2 psg'. sizes are kept as written."""
    text: str
    count: str = ""
    unit: str = ""      # in English: sets, packs, ...
    changed: bool = False
    short: bool = False  # it had a Malay short form, not only a clear count such as 10 PKT


@cache
def in_full(name: str) -> Name:
    """'- 2 psg b.kurung' -> 2, sets, BAJU KURUNG."""
    text = re.sub(r"(?<=[^\W\d_])\s*[./]\s*(?=[^\W\d_])", " ", name.upper())  # B.KURUNG, S/PANJANG
    text = re.sub(r"\s+", " ", re.sub(r"(?<=[^\W\d_])\.(?=\s|$)", "", text)).strip(" -–*•.,")
    count = unit = ""
    m = re.search(rf"(?<![\w.,])(\d{{1,3}})\s*({_one_of(_file()['units'])})\b(?!\s*\d)", text)
    if m:
        count, unit = m[1], _file()["units"][m[2]]
        text = re.sub(r"\s+", " ", text[:m.start()] + " " + text[m.end():]).strip(" -–*•.,")
    full = re.sub(rf"\b(?:{_one_of(_file()['words'])})\b", lambda w: _file()["words"][w[0]], text)
    if not m:  # without a number in front it is not a counting word
        full = re.sub(r"\bP(?:SG|SNG)\b", "PASANG", full)
    return Name(full, count, unit, bool(m) or full != text, full != text or bool(m) and m[2] in {"PSG", "PSNG", "HLAI", "HLI", "BJI", "BKS", "BGKS"})


def _whole(entry: str) -> str:
    """The English of an entry on the word list, also with extras: TEH AIS KURANG MANIS -> iced milk tea, less sweet."""
    if entry in names():
        return names()[entry]
    extras, more = _file()["extras"], []
    rest = re.sub(rf"\b(?:{_one_of(extras)})\b", lambda m: more.append(extras[m[0]]) or " ", entry)
    rest = " ".join(rest.split())
    return ", ".join([names()[rest], *more]) if more and rest in names() else ""


def listed(name: str) -> str:
    """The English name when, written in full, the whole name is on the Malay word list."""
    full = in_full(name)
    english = _whole(list_entry(full.text))
    if not english:
        return ""
    sizes = " ".join(w for w in full.text.split() if re.search(r"\d", w))
    if not full.count and re.match(r"[1-9]\d?\s+[^\W\d]", full.text):  # '1 slr pjg'
        first, _, sizes = sizes.partition(" ")
        return " ".join(filter(None, [first, "x", english, sizes]))
    if not full.count:
        return " ".join(filter(None, [english[:1].upper() + english[1:], sizes]))
    unit = "pairs" if full.unit == "sets" and PAIRS.search(english) else full.unit
    if full.count == "1":
        unit = {"boxes": "box", "whole": "whole"}.get(unit, unit.removesuffix("s"))
    return " ".join(filter(None, [full.count, unit, "" if unit == "whole" else "of", english, sizes]))


def in_front(name: str, lines: list[dict]) -> str:
    """The printed words in front of a handwritten item on the same row: 'Basuh dan kering 2 psg b.kurung' -> 'Basuh dan kering'."""
    wanted, best = key(name), (74.9, "")
    if len(wanted) < 5:
        return ""
    for line in lines:
        words = line["text"].split()
        for start in range(1, len(words)):
            front = " ".join(words[:start])
            if len(re.sub(r"[\W\d_]", "", front)) < 4:
                continue
            for end in range(start + 1, min(len(words), start + 8) + 1):
                score = fuzz.ratio(wanted, key(" ".join(words[start:end])))
                if score > best[0]:
                    best = (score, front)
    return best[1].strip(" .:-")


def laundry(front: str) -> str:
    """What a laundry did, when the printed words in front of the item say it."""
    return _file()["laundry"].get(re.sub(r"\s+", " ", front.upper()).strip(), "")


def trades(lines: list[dict]) -> list[str]:
    """What the top of the page says that the shop does."""
    top = " ".join(line["text"] for line in lines[:TOP]).upper()
    return list(dict.fromkeys(what for word, what in _file()["trades"].items() if re.search(rf"\b{re.escape(word)}\b", top)))
