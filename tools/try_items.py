"""Score the English names and groups of the real AI on item names with known answers.

    .venv\\Scripts\\python tools\\try_items.py

Items marked "first" were used to choose the way of asking. The "new" ones were written later and
were unknown to the prompt and the word list in the first run (21 of 25 names, 25 of 25 groups).
4 misses were added to the word list afterwards, so only that first run is independent.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from hesb_lens.ai import LocalAI  # noqa: E402
from hesb_lens.config import load  # noqa: E402
from hesb_lens.understand import explain, hints  # noqa: E402

OFFICE, TOOLS, TRAVEL, HEALTH, FEES = "Office and stationery", "Hardware and tools", "Fuel and transport", "Medicine and health", "Services and fees"
FIRST = {
    "PASAR MINI": [("BERAS TEMPATAN 5KG", "rice", "Food"), ("GULA PASIR 1KG", "sugar", "Food"), ("TELUR AYAM GRED A", "egg", "Food"),
                   ("SABUN BASUH PINGGAN", "dish", "Household"), ("UBAT GIGI", "toothpaste", "Personal care"), ("SYAMPU 340ML", "shampoo", "Personal care"),
                   ("SUSU PEKAT MANIS", "condensed", "Drinks/Food"), ("IKAN BILIS 200G", "anchov", "Food"), ("BAWANG MERAH 1KG", "onion/shallot", "Food"),
                   ("SERBUK PENCUCI 2KG", "detergent/washing", "Household"), ("PENYAPU", "broom", "Household"), ("TEH O AIS", "tea", "Drinks")],
    "KEDAI ALAT TULIS": [("KERTAS A4 80GSM", "paper", OFFICE), ("PEN MATA BULAT BIRU", "pen", OFFICE), ("GAM", "glue", OFFICE),
                         ("PEMADAM", "eraser", OFFICE), ("DISKAUN AHLI", "discount", "Discount or adjustment")],
    "KEDAI HARDWARE": [("CAT PUTIH 5L", "paint", TOOLS), ("PAKU 2 INCI", "nail", TOOLS), ("PAIP PVC 20MM", "pipe", TOOLS), ("BATERI AA", "batter", "Electronics"),
                       ("MENTOL LED 9W", "bulb", f"Electronics/Household/{TOOLS}"), ("UPAH PASANG", "install", FEES)],
    "RESTORAN": [("NASI GORENG KAMPUNG", "rice", "Food"), ("MEE GORENG MAMAK", "noodle", "Food"), ("KOPI O PANAS", "coffee", "Drinks"),
                 ("AYAM PENYET", "chicken", "Food"), ("BUNGKUS", "take/pack/wrap", FEES), ("SIRAP BANDUNG", "rose/syrup", "Drinks")],
    "SHOP": [("V-POWER 97", "power", TRAVEL), ("PETROL RON95", "ron95", TRAVEL), ("NEOBUN PLASTER 10PCS", "plaster", HEALTH),
             ("LAMINATING FILM A4 SIZE", "film", OFFICE), ("COKE", "coke/cola", "Drinks"), ("PANADOL 10S", "panadol", HEALTH),
             ("T-SHIRT BLACK M", "shirt", "Clothing"), ("PARKING FEE", "parking", f"{TRAVEL}/{FEES}")]}
NEW = {
    "KEDAI RUNCIT": [("ROTI PUTIH", "bread", "Food"), ("MENTEGA 250G", "butter", "Food"), ("DAGING LEMBU 1KG", "beef", "Food"), ("LOBAK MERAH", "carrot", "Food"),
                     ("JUS OREN 1L", "orange", "Drinks"), ("PENCUCI LANTAI 1L", "floor", "Household"), ("SABUN MANDI", "bath/body/soap", "Personal care"),
                     ("BISKUT KERING", "biscuit/cracker", "Food"), ("MADU 500G", "honey", "Food")],
    "KEDAI BUKU": [("BUKU LATIHAN", "exercise/work", OFFICE), ("PENSEL 2B", "pencil", OFFICE), ("BEG SEKOLAH", "bag", f"Clothing/{OFFICE}"), ("KAD HARI JADI", "birthday", f"{OFFICE}/Other")],
    "WARUNG": [("SUP EKOR", "tail/ox", "Food"), ("TELUR DADAR", "omelet", "Food"), ("AIR SUAM", "warm/water", "Drinks"), ("ROTI BAKAR", "toast", "Food"), ("IKAN BAKAR", "fish", "Food")],
    "KEDAI SERBANEKA": [("TIKET BAS", "bus", TRAVEL), ("UBAT DEMAM", "fever", HEALTH), ("STOKING HITAM", "sock/stocking", "Clothing"), ("CAJ PENGHANTARAN", "deliver", FEES),
                        ("PENGECAS TELEFON", "charger", "Electronics"), ("TALI PINGGANG", "belt", "Clothing"), ("GERGAJI", "saw", TOOLS)]}


def main() -> None:
    ai, seconds = LocalAI(load()), 0.0
    for title, sets in (("first", FIRST), ("new", NEW)):
        names = groups = total = doubts = 0
        for seller, items in sets.items():
            found = explain(ai, "receipt", seller, [i[0] for i in items])
            seconds += sum(c["seconds"] for c in found.calls)
            for name, words, right in items:
                english, group = found.items.get(name, ("", ""))
                a = any(w in (english or name).lower() for w in words.split("/"))
                b = group in right.split("/")
                if name in found.doubts:
                    doubts += 1
                    print(f"  DOUBT {name}: {english} | {found.doubts[name]}")
                names, groups, total = names + a, groups + b, total + 1
                if not (a and b):
                    print(f"  {name}: {english or '(same)'} | {group or 'no group'}{' (word list)' if hints([name]) else ''}")
        print(f"{title}: English {names} of {total}, group {groups} of {total}, meaning in doubt {doubts}")
    print(f"{seconds:.1f} s")


if __name__ == "__main__":
    main()
