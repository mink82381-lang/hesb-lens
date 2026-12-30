"""Score the English names of handwritten Malay short forms, with the real AI. All shops and items here are invented.

    .venv\\Scripts\\python tools\\try_short_forms.py [PROGRAM FOLDER] [part of a title]

Every item is asked as "needs review", like real handwriting. A wrong name is worse than no name, so both are counted.
The "unlisted" short forms are deliberately not in malay_short.toml: they show what happens with a word nobody added.
"""
import inspect
import sys
from pathlib import Path

sys.path.insert(0, str(Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)))

from hesb_lens.ai import LocalAI  # noqa: E402
from hesb_lens.config import load  # noqa: E402
from hesb_lens.understand import explain  # noqa: E402

FEES, CLOTHES = "Services and fees", "Clothing"
LAUNDRY = ("CONTOH JAYA", "MENYEDIAKAN PERKHIDMATAN DOBI KEK & BISKUT", "Perkara Kuantiti Basuh Gosok Kadar Jumlah", "Baju kurung / Baju Melayu")
# (title, seller, printed lines, category that is right, [(item, words that must be in the English name, right groups)])
CASES = [
    ("laundry", "Contoh Jaya Enterprise", (*LAUNDRY, "Basuh dan kering 2 psg 6.kurnng"), "Other",
     [("- 2 psg b.kurung", "baju kurung", f"{FEES}/{CLOTHES}")]),
    ("laundry", "Contoh Jaya Enterprise", (*LAUNDRY, "Gosok 3 hlai b. melayu 15.00", "Cadar 2 pcs", "Basuh 1 slr pjg 4.00"), "Other",
     [("3 hlai b. melayu", "baju melayu/men", f"{FEES}/{CLOTHES}"), ("1 slr pjg", "trousers/pants", f"{FEES}/{CLOTHES}"), ("cadar 2 pcs", "sheet", f"{FEES}/Household")]),
    ("food stall", "Warung Contoh", (), "Food and drinks",
     [("2 bks nsi grg aym", "chicken fried rice/fried rice", "Food"), ("1 t. ais", "tea", "Drinks"), ("n.lemak tlr", "coconut rice", "Food"),
      ("mee grg 2 bks", "fried noodle", "Food"), ("3 ekor ikan bakar", "fish", "Food")]),
    ("groceries", "Kedai Contoh", (), "Groceries",
     [("2 pkt gula", "sugar", "Food"), ("1 btl kicap mns", "soy", "Food"), ("bwg mrh 1kg", "onion/shallot", "Food"), ("2 ktk tisu", "tissue", "Household/Personal care")]),
    ("hardware", "Perniagaan Contoh", (), "Repairs and hardware",
     [("upah psg kipas", "install/labour/fitting", FEES), ("cat ptih 5L", "white", "Hardware and tools"), ("1 psg ksut", "shoe", CLOTHES)]),
    ("local food", "Gerai Contoh", (), "Food and drinks",
     [("ayam goreng berempah", "spice", "Food"), ("nasi putih tambah", "rice", "Food"), ("sayur campur", "vegetable", "Food"), ("ikan sambal petai", "fish", "Food"),
      ("teh ais krg manis", "less", "Drinks"), ("sup gear box", "bone/shank/beef", "Food"), ("telur dadar bungkus", "omelet", "Food"), ("ulam campur", "herb/vegetable/salad", "Food")]),
    ("local services", "Contoh Servis", (), "",
     [("tampal tiub", "patch/tube/punctur", FEES), ("tukar minyak hitam", "oil", FEES), ("ptg rambut budak", "hair", FEES), ("jahit tepi kain", "sew/hem/stitch", FEES),
      ("sewa kerusi 50", "chair", FEES), ("alter seluar", "alter/trouser/pants", FEES), ("cuci karpet", "carpet", FEES), ("upah angkat brg", "goods/carry/lift/labour", FEES)]),
    ("unlisted", "Contoh Trading", (), "",
     [("2 psg xbrg", "", ""), ("s.tgn getah", "glove", ""), ("3 bj lmpu", "lamp/bulb/light", "")]),
]


def main() -> None:
    ai, right, wrong, empty, group_ok, groups, marked, silent = LocalAI(load()), 0, 0, 0, 0, 0, 0, 0
    ai.status()
    takes_lines = "lines" in inspect.signature(explain).parameters  # so that an older version can be scored too
    only = sys.argv[2] if len(sys.argv) > 2 else ""  # for example: local
    for title, seller, lines, category, items in (c for c in CASES if only in c[0]):
        more = {"lines": [{"text": t} for t in lines]} if takes_lines else {}
        names = [i[0] for i in items]
        found = explain(ai, "receipt", seller, names, names, **more)
        print(f"{title}: category {found.category or 'empty'}{'' if not category or found.category == category else ' (WRONG)'}")
        for name, words, want in items:
            english, group = found.items.get(name, ("", ""))
            why = getattr(found, "doubts", {}).get(name, "")
            marked += bool(why)
            silent += bool(english and not why and not (words and any(w in english.lower() for w in words.split("/"))))
            good = bool(english) and bool(words) and any(w in english.lower() for w in words.split("/"))
            right, wrong, empty = right + good, wrong + bool(english and not good), empty + (not english)
            if want:
                groups, group_ok = groups + 1, group_ok + (group in want.split("/"))
            print(f"  {'ok   ' if good else 'WRONG' if english else 'empty'} {name}: {english or '(no English name)'} | {group}{' | ' + why if why else ''}")
    print(f"English right {right}, wrong {wrong}, empty {empty}. Wrong and not marked {silent}, marked {marked}. Group {group_ok} of {groups}.")


if __name__ == "__main__":
    main()
