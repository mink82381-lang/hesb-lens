"""Ask the real AI a fixed list of questions about invented receipts, and compare with the right answers.

    python tools/try_questions.py             all questions, with the AI
    python tools/try_questions.py --words     without the AI, by the words alone
"""
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from hesb_lens.ai import AIFailed, LocalAI  # noqa: E402
from hesb_lens.asking import answer, plan_for  # noqa: E402
from hesb_lens.config import load  # noqa: E402

TODAY = date(2026, 12, 26)


def receipt(n, shop, day, total, category, items=(), tax="", folder="", **more):
    fields = {"seller": shop, "date": day, "total": total, "tax": tax, **more}
    return {"id": n, "name": f"{n}.jpg", "shop": "", "currency": "MYR", "category": category, "doc_type": "receipt", "folder": folder, "folder_id": int(bool(folder)),
            "state": "approved", "fields": {k: {"value": v, "status": "Verified"} for k, v in fields.items() if v},
            "items": [{"description": d, "english": e, "grp": g, "amount": a, "quantity": "1", "unit_price": ""} for d, e, g, a in items]}


DOCS = [
    receipt(1, "MYDIN MOHAMED HOLDINGS BERHAD", "2026-12-03", "58.40", "Groceries", [("BERAS WANGI 5KG", "Fragrant rice 5KG", "Food", "32.00"), ("SUSU SEGAR 1L", "Fresh milk 1L", "Drinks", "7.90"), ("SABUN BASUH", "Washing soap", "Household", "18.50")], "0.00"),
    receipt(2, "RESTORAN SELERA KAMPUNG", "2026-12-10", "25.25", "Food and drinks", [("NASI LEMAK AYAM", "Coconut rice with chicken", "Food", "17.00"), ("TEH TARIK", "Pulled milk tea", "Drinks", "6.82")], "1.43", "Staff meals"),
    receipt(3, "PETRONAS DAGANGAN BERHAD", "2026-12-12", "80.00", "Fuel and transport", [("PRIMAX 95", "Petrol 95", "Fuel and transport", "80.00")]),
    receipt(4, "TENAGA NASIONAL BERHAD", "2026-11-05", "187.85", "Electricity and water", tax="10.20", folder="Electricity bills", usage_kwh="312"),
    receipt(5, "TENAGA NASIONAL BERHAD", "2026-12-05", "210.15", "Electricity and water", tax="11.90", folder="Electricity bills", usage_kwh="350"),
    receipt(6, "MYDIN MOHAMED HOLDINGS BERHAD", "2026-11-20", "41.30", "Groceries", [("SUSU SEGAR 1L", "Fresh milk 1L", "Drinks", "7.90"), ("ROTI GANDUM", "Wholemeal bread", "Food", "4.20"), ("AYAM SEGAR", "Fresh chicken", "Food", "29.20")]),
    receipt(7, "POPULAR BOOK CO SDN BHD", "2026-10-15", "96.00", "Office and stationery", [("KERTAS A4", "A4 paper", "Office and stationery", "60.00"), ("PEN BIRU", "Blue pen", "Office and stationery", "36.00")], "5.43"),
    receipt(8, "KLINIK MEDIVIRON", "2026-09-02", "120.00", "Medical"),
    receipt(9, "PETRONAS DAGANGAN BERHAD", "2026-11-28", "65.00", "Fuel and transport", [("PRIMAX 95", "Petrol 95", "Fuel and transport", "65.00")]),
    receipt(10, "OLDTOWN WHITE COFFEE", "2025-12-18", "44.90", "Food and drinks", [("KOPI PUTIH", "White coffee", "Drinks", "14.90"), ("MEE KARI", "Curry noodles", "Food", "30.00")], "2.54", "Staff meals"),
]
# question: words that must all be in the answer (its sentence and the bars)
QUESTIONS = [
    ("How much did we spend on food in December?", ["49.00", "2 receipts"]),
    ("How much did we spend in total?", ["928.85", "10 receipts"]),
    ("What did we spend last month?", ["294.15", "3 receipts"]),
    ("Berapa jumlah belanja bulan lepas?", ["294.15"]),
    ("Berapa kita belanja di Mydin?", ["99.70"]),
    ("How much at Petronas this year?", ["145.00"]),
    ("Which shop did we spend the most at?", ["TENAGA", "398.00"]),
    ("Show spending by month in 2026", ["Dec 2026", "373.80", "Sep 2026"]),
    ("What is the most expensive receipt?", ["210.15", "TENAGA"]),
    ("Apakah resit paling mahal pada bulan November?", ["187.85"]),
    ("What was the cheapest receipt this year?", ["25.25", "SELERA"]),
    ("How many receipts do we have from TNB?", ["2 receipts"]),
    ("How much electricity did we use in December?", ["350 kWh"]),
    ("How much did the electricity bills cost?", ["398.00"]),
    ("How much tax did we pay this year?", ["28.96"]),
    ("Berapa cukai SST yang kita bayar bulan Disember 2026?", ["13.33"]),
    ("How much did we pay for milk?", ["15.80", "2 receipts"]),
    ("Berapa kali kita beli susu?", ["2 receipts"]),
    ("How often did we buy bread?", ["1 receipt"]),
    ("Compare November and December", ["294.15", "373.80", "79.65"]),
    ("What is the average amount of a receipt?", ["92.8"]),
    ("Average spending per month in 2026", ["220.99"]),
    ("Show receipts above RM100", ["3 receipts", "518.00"]),
    ("List all receipts below RM50 in 2026", ["2 receipts", "66.55"]),
    ("How many receipts still need review?", ["4 receipts"]),
    ("How much did we spend on petrol in November?", ["65.00", "1 receipt"]),
    ("What did the clinic cost?", ["120.00"]),
    ("How much on stationery this year?", ["96.00"]),
    ("Which category costs the most?", ["Electricity and water", "398.00"]),
    ("Which folder has the most spending?", ["Electricity bills"]),
    ("How much did we spend on drinks?", ["37.52"]),
    ("Spending between October and November", ["390.15"]),
    ("How much since 1 December 2026?", ["373.80"]),
    ("Who is the prime minister of Malaysia?", ["only answer questions about your receipts"]),
    ("Write me a poem about the sea", ["only answer questions about your receipts"]),
    ("How much did we spend at Starbucks?", ["No approved receipt"]),
    ("How much did we spend on cement?", ["No approved receipt"]),
    ("Which item did we spend the most on?", ["Petrol 95", "145.00"]),
    ("What did we buy at Popular?", ["96.00"]),
    ("How much did we spend in the last 3 months?", ["763.95"]),
    ("Total for 2025", ["44.90"]),
    ("Which month was the most expensive?", ["Dec 2026"]),
    ("How much did we spend on meals at restaurants?", ["70.15"]),
    ("Senaraikan resit dari klinik", ["1 receipt", "120.00"]),
    ("Berapa kita belanja untuk minyak kereta tahun ini?", ["145.00"]),
    ("Which shop is the cheapest?", ["SELERA"]),
]

# Written after the rules were made, and first asked on 26 December 2026.
NEW = [
    ("how much money did we use for snacks", ["112.40", "Food"]),
    ("What did we pay Tenaga Nasional in November 2026?", ["187.85"]),
    ("Can you tell me how much the bread was?", ["4.20"]),
    ("Expenses this month", ["373.80"]),
    ("How much have we spent on healthcare?", ["120.00"]),
    ("Did we buy any chicken?", ["29.20"]),
    ("Berapa harga ayam yang kita beli?", ["29.20"]),
    ("Berapa banyak resit bulan ini?", ["4 receipts"]),
    ("Belanja paling banyak di kedai mana?", ["TENAGA"]),
    ("Perbelanjaan makanan tahun lepas", ["30.00"]),
    ("What are our utilities costs per month?", ["Nov 2026", "187.85", "210.15"]),
    ("How much did Ali spend?", ["give no amount"]),
    ("Give me the smallest bill in December 2026", ["25.25"]),
    ("Total spending at Oldtown", ["44.90"]),
    ("Which receipts are over 80 ringgit?", ["614.00"]),
    ("Petronas vs Mydin", ["145.00", "99.70"]),
    ("How much did we spend on coffee?", ["14.90"]),
    ("Did we spend more in October or September?", ["120.00", "96.00", "24.00"]),
    ("How much on cleaning products?", ["18.50"]),
    ("What did our staff eat this month?", ["give no amount"]),
    ("How much is in the Staff meals folder?", ["70.15"]),
    ("Average petrol cost", ["72.50"]),
    ("What was bought on 12/12/2026?", ["80.00"]),
    ("Is it going to rain tomorrow?", ["only answer questions about your receipts"]),
    ("How many litres of petrol did we buy?", ["give no amount"]),
    ("How much rice did we buy?", ["49.00"]),  # rice, and the coconut rice of the restaurant; both are listed
    ("Spending last year", ["44.90"]),
    ("Total paid to the doctor in September", ["120.00"]),
    ("Berapa bil elektrik bulan November?", ["187.85"]),
    ("How much was spent without food?", ["give no amount"]),
]

# The second new list, written after the rules had been changed for NEW, and first asked with those rules.
LAST = [
    ("How much did we burn on fuel in December 2026?", ["80.00"]),
    ("Total amount for Klinik Mediviron", ["120.00"]),
    ("How much did we spend at the bookshop?", ["96.00"]),
    ("Berapa belanja kita di Restoran Selera Kampung?", ["25.25"]),
    ("Show me every Mydin receipt", ["2 receipts", "99.70"]),
    ("What is our highest electricity bill?", ["210.15"]),
    ("How much SST on the Popular receipt?", ["5.43"]),
    ("How much did we pay for soap in December?", ["18.50"]),
    ("Which month had the least spending?", ["Dec 2025", "44.90"]),
    ("How much did we save this year?", ["give no amount"]),
    ("Berapa sudah kita belanja minggu ini?", ["No approved receipt"]),
    ("Spending by category this year", ["Electricity and water", "398.00", "883.95"]),
    ("How much for bread and milk?", ["20.00"]),
    ("Berapa harga nasi lemak?", ["17.00"]),
    ("How many times did we visit Petronas?", ["2 receipts"]),
    ("How much did we spend on toys?", ["give no amount"]),
    ("What was our electricity usage per month?", ["312 kWh", "350 kWh"]),
    ("Did the electricity cost go up from November to December?", ["187.85", "210.15"]),
    ("Receipts from 2025", ["1 receipt", "44.90"]),
    ("How much did we spend at 7-Eleven?", ["No approved receipt"]),
    ("Who approved the Mydin receipt?", ["give no amount"]),
    ("Tell me a joke", ["only answer questions about your receipts"]),
    ("Berapa purata bil elektrik?", ["199.00"]),
    ("How much more did we spend in December than in November?", ["79.65"]),
    ("How much did we pay by credit card?", ["give no amount"]),
    ("Biggest expense in October 2026", ["96.00"]),
    ("What did we spend on paper and pens?", ["96.00"]),
    ("Total for groceries between 1 November 2026 and 30 November 2026", ["41.30"]),
    ("How much did we spend on travel this year?", ["145.00"]),
    ("Cheapest shop for milk", ["7.90"]),
]


def main() -> int:
    ai, good, times = None if "--words" in sys.argv else LocalAI(load()), 0, []
    only = [a for a in sys.argv[1:] if a.isdigit()]
    pool = NEW if "--new" in sys.argv else LAST if "--last" in sys.argv else QUESTIONS
    asked = [pool[int(n) - 1] for n in only] or pool
    for n, (question, wanted) in enumerate(asked, 1):
        started = time.perf_counter()
        try:
            plan, _ = plan_for(question, DOCS, TODAY, ai)
            result = answer(plan, DOCS, waiting=4)
        except AIFailed as exc:
            plan, result = None, {"text": str(exc)}
        times.append(time.perf_counter() - started)
        text = result["text"] + " | " + " ".join(result.get("understood", [])) + " | " + "; ".join(f"{b['name']} {b['text']}" for b in result.get("bars", []))
        right = all(w in text for w in wanted)
        good += right
        print(f"{'ok   ' if right else 'WRONG'} {n:2} {question}\n         {result['text']}")
        if not right:
            print(f"         wanted {wanted}\n         {plan}\n         {text}")
            if ai and ai.calls:
                print("         AI:", " ".join(ai.calls[-1]["raw"].split()))
    print(f"\n{good} of {len(asked)} right. Slowest {max(times):.1f} s, middle {sorted(times)[len(times) // 2]:.1f} s.")
    return 0 if good == len(asked) else 1


if __name__ == "__main__":
    sys.exit(main())
