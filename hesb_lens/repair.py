"""Correct misread words by comparing readings, so that a person has less to fix.

There are up to three readings of a page: the image AI, the printed text, and the printed text of an
enlarged picture. The AI's word is replaced only when it is not printed on the page and
  - a name: the printed row of the same amount has the word, and the word is on the Malay word list, or
  - a seller or address: both readings of the printed text have a very similar word that is a known Malaysian place or
    company word (see COMMON). Without that last condition a right "Danga" was once changed to a misprinted "Denga".
Digits are never repaired. The answer the AI gave is always kept next to the correction.
"""
import re
import tomllib
from functools import cache
from pathlib import Path

from rapidfuzz import fuzz

from .evidence import _printed, key
from .values import parse_money

WORD = re.compile(r"[^\W\d_]+")

# Words a Malaysian address or company name is made of. When the AI gives one of these it knows the word,
# so the printed text (which has its own reading mistakes) does not change it.
COMMON = frozenset("""
JALAN LORONG PERSIARAN LEBUH LEBUHRAYA TAMAN KAMPUNG BANDAR BANDARAYA SEKSYEN KAWASAN PERINDUSTRIAN PERUSAHAAN DESA PUSAT PERDAGANGAN BATU
BUKIT SUNGAI SUNGEI TANJUNG TANJONG PULAU KUALA PADANG PASAR PEKAN MUKIM DAERAH TINGKAT BANGUNAN WISMA MENARA PLAZA KOMPLEKS KEDAI RUMAH
GROUND FLOOR LEVEL BLOCK UNIT TOWER BUILDING STREET ROAD AVENUE SHOPPING CENTRE CENTER MALL GALLERY SQUARE PARK CITY OFFICE COMPLEX INDUSTRIAL
JOHOR BAHRU KEDAH KELANTAN MELAKA MALACCA NEGERI SEMBILAN PAHANG PERAK PERLIS PULAU PINANG PENANG SABAH SARAWAK SELANGOR TERENGGANU WILAYAH
PERSEKUTUAN LABUAN PUTRAJAYA CYBERJAYA MALAYSIA DARUL EHSAN AMAN TAKZIM IMAN NAIM RIDZUAN MAKMUR KHUSUS LUMPUR ALOR SETAR SHAH ALAM PETALING JAYA
SUBANG KLANG KAJANG CHERAS AMPANG PUCHONG SERDANG KEMBANGAN RAWANG SEPANG GOMBAK BANGI SEREMBAN IPOH TAIPING KUANTAN KLUANG MUAR SEGAMAT
PONTIAN KULAI SKUDAI SENAI MASAI GUDANG PASIR TEBRAU TAMPOI KULIM PETANI LANGKAWI JITRA CHANGLUN BUTTERWORTH GEORGE TOWN BAYAN LEPAS
KINABALU SANDAKAN TAWAU KUCHING MIRI SIBU BINTULU DAMANSARA KEPONG SENTUL SETAPAK BANGSAR BRICKFIELDS PINANG TUANKU SULTAN ABDUL RAHMAN
DANGA PERMAI INDAH JAYA MAJU BARU LAMA UTAMA SENTOSA HARMONI BAHAGIA MUHIBBAH PERDANA PUTRA PUTRI PUTERI MEWAH RIA SERI SURIA BESTARI
MAWAR MELATI MELUR KENANGA CEMPAKA ANGGERIK DAHLIA TERATAI KEMBOJA SEROJA BUNGA RAYA ORKID ENGGANG MERPATI KENARI RAJAWALI HELANG MERAK MERBOK
TIONG NURI KANCIL RUSA GAJAH HARIMAU MERANTI CENGAL KEMPAS KERUING JATI RUMBIA NIPAH KELAPA DURIAN RAMBUTAN MANGGIS CIKU NANGKA LANGGAR
ENTERPRISE TRADING RESTORAN RESTAURANT HARDWARE STATIONERY SUPPLY SUPERMARKET MARKET HYPERMARKET PHARMACY FARMASI BERHAD MARKETING HOLDINGS SERVICES
""".split())


@cache
def malay() -> dict[str, str]:
    listed = tomllib.loads((Path(__file__).parent / "malay_words.toml").read_text(encoding="utf-8"))
    return {k.upper(): str(v) for k, v in listed.items()}


@cache
def _known() -> frozenset:
    return frozenset(w for phrase in malay() for w in WORD.findall(phrase) if len(w) >= 2)


def words(text: str) -> list[str]:
    return WORD.findall(text.upper())


def list_entry(text: str) -> str:
    """The name without its sizes and counts, written like the word list: 'Beras Wangi 5KG' -> 'BERAS WANGI'."""
    return " ".join(words(re.sub(r"\S*\d\S*", " ", text)))


def on_the_list(text: str) -> bool:
    """The letters of this name are exactly one entry of the word list."""
    return list_entry(text) in malay()


def _names_beside(amount, lines) -> list[str]:
    """The words in front of the first number on every row that carries this amount."""
    out = []
    for i in _printed(amount, lines):
        name = re.split(r"\s+(?=\W*\d)", lines[i]["text"], maxsplit=1)[0]
        if len(key(name)) >= 4 and WORD.search(name):
            out.append(name.strip(" .,:;-*"))
    return out


def item_name(name: str, amount: str, readings: list[list[dict]]) -> tuple[str, bool]:
    """(better name, printed). ("", False) when there is nothing safe to correct.

    printed: every changed word stands in the printed text exactly like that."""
    value, old = parse_money(amount), words(name)
    if value is None or not old or on_the_list(name) or re.search(r"\d", name):
        return "", False
    known = _known()
    beside = [n for lines in readings for n in _names_beside(value, lines) if fuzz.ratio(key(name), key(n)) >= 60]
    for printed in beside:
        if on_the_list(printed):
            return list_entry(printed).title(), True
    for printed in beside:
        there = words(printed)
        if len(there) != len(old):
            continue
        new, sure = [], True
        for a, b in zip(old, there):
            if a in known or a == b:
                new.append(a)
            elif b in known and fuzz.ratio(a, b) >= 60:
                new.append(b)
            else:  # both readings are wrong in another letter, but close to the same listed word
                near = {w for w in known if len(w) >= 4 and fuzz.ratio(a, w) >= 75 and fuzz.ratio(b, w) >= 75}
                if len(near) != 1:
                    break
                new.append(near.pop())
                sure = False
        else:
            if new != old and all(w in known for w in new):
                return " ".join(new).title(), sure
    return "", False


def text(value: str, first: list[dict], second: list[dict]) -> str:
    """The seller or address with misread place words corrected from both readings of the printed text."""
    joined = [key(" ".join(line["text"] for line in lines[:14])) for lines in (first, second)]
    printed = {w for lines in (first, second) for line in lines[:14] for w in words(line["text"]) if len(w) >= 4}

    def better(m) -> str:
        word = m[0].upper()
        if len(word) < 4 or word in COMMON or any(word in j for j in joined):
            return m[0]
        near = [w for w in printed if w in COMMON and len(w) == len(word) and fuzz.ratio(w, word) >= 75 and all(w in j for j in joined)]
        if len(near) != 1:
            return m[0]
        return near[0] if m[0].isupper() else near[0].title()
    return WORD.sub(better, value)
