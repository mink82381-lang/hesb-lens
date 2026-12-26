"""English names, groups, summaries and reports. The AI is a pretend one, so these tests say nothing about how well Qwen knows Malay."""
import io
import sqlite3

import pytest
from conftest import SAMPLES
from openpyxl import load_workbook
from test_app import add, client, form  # noqa: F401  (client is a fixture)

from hesb_lens.ai import LocalAI
from hesb_lens.db import Store
from hesb_lens.pipeline import read_document
from hesb_lens.understand import _words, explain, hints, safe_english, summary

ROWS = [("BERAS TEMPATAN 5KG", "1", "26.00"), ("GULA PASIR 1KG", "2", "5.70"), ("TELUR AYAM GRED A", "1", "12.90"),
        ("MINYAK MASAK 1KG", "2", "13.80"), ("SABUN BASUH PINGGAN", "1", "4.53"), ("UBAT GIGI", "1", "7.90")]
MALAY = {"doc_type": "receipt", "seller": "PASAR MINI CONTOH JAYA ENTERPRISE", "address": "45, JALAN CONTOH 7, TAMAN CONTOH, 05150 ALOR SETAR, KEDAH",
         "date": "08/12/2026", "number": "PJ-20418", "currency": "MYR", "subtotal": 70.83, "tax": None, "total": 70.85,
         "items": [{"description": d, "quantity": q, "unit_price": None, "amount": a} for d, q, a in ROWS]}
ENGLISH = {"category": "Groceries", "items": [
    {"number": 1, "english": "Local rice 5kg", "group": "Food"}, {"number": 2, "english": "White sugar 1kg", "group": "Food"},
    {"number": 3, "english": "Chicken eggs, grade A", "group": "Food"}, {"number": 4, "english": "Cooking oil 1kg", "group": "Food"},
    {"number": 5, "english": "Dishwashing soap", "group": "Household"}, {"number": 6, "english": "Toothpaste", "group": "Personal care"}]}


@pytest.fixture
def malay(client, ollama):  # noqa: F811
    ollama.replies = [MALAY, ENGLISH]
    add(client, "malay-grocery.png")
    client.worker.step()
    return client


def test_malay_receipts_are_checked_like_english_ones(settings, ollama):
    ollama.replies = [MALAY]
    r = read_document("a.png", (SAMPLES / "malay-grocery.png").read_bytes(), settings, LocalAI(settings))
    assert {k: r["fields"][k]["status"] for k in ("seller", "date", "number", "subtotal", "total")} == dict.fromkeys(
        ("seller", "date", "number", "subtotal", "total"), "Verified"), r["fields"]
    assert all(i["status"] == "Verified" for i in r["items"])
    plain = read_document("b.png", (SAMPLES / "malay-stationery.png").read_bytes(), settings, None)["fields"]
    assert (plain["date"]["value"], plain["number"]["value"]) == ("2026-12-10", "AT-7731")
    assert plain["total"]["value"] != "71.70"  # JUMLAH KECIL is the subtotal, never the total


def test_english_names_groups_and_summary(malay, ollama):
    before = malay.store.document(1)
    assert before["state"] == "ready" and "being" not in before["notes"]
    assert malay.worker.step() is True and malay.worker.step() is False
    d = malay.store.document(1)
    assert [i["english"] for i in d["items"]][:2] == ["Local rice 5kg", "White sugar 1KG"] and d["items"][5]["grp"] == "Personal care"
    assert d["fields"] == before["fields"] and [i["amount"] for i in d["items"]] == [i["amount"] for i in before["items"]]
    assert d["category"] == "Groceries" and d["explained"] == 1
    asked = ollama.requests[-1]["messages"][1]
    assert "images" not in asked and "5. SABUN BASUH PINGGAN" in asked["content"]
    text = summary(d)
    assert "MYR 70.85" in text and "8 December 2026" in text and "largest group is Food, MYR 58.40" in text and "check" not in text
    assert "Local rice 5kg" in malay.get("/documents/1").text and malay.get("/documents?q=toothpaste").text.count("/documents/1") == 1


def test_translation_never_changes_numbers():
    assert safe_english("GULA PASIR 1KG", "White sugar 1 kg") == "White sugar 1 kg"
    assert safe_english("GULA PASIR 1KG", "White sugar 2kg") == "" and safe_english("GULA PASIR 1KG", "White sugar") == ""
    assert safe_english("COCA-COLA", "Coca Cola") == "" and safe_english("TEH", None) == "" and safe_english("TEH", "x" * 200) == ""


def test_bad_or_missing_explanations(settings, ollama):
    ollama.replies = [{"category": "Bananas", "items": [{"number": 1, "english": "Tea", "group": "Magic"}, {"number": 2, "english": "Rice", "group": "food"}]}]
    found = explain(LocalAI(settings), "receipt", "", ["TEH", "NASI", "NASI"])
    assert found.items == {"NASI": ("Rice", "Food")} and found.category == "" and "1 of 2" in found.problem
    ollama.replies = ["nonsense"]
    assert explain(LocalAI(settings), "receipt", "", ["TEH"]).problem
    count = len(ollama.requests)
    assert not explain(LocalAI(settings), "receipt", "", []).problem and len(ollama.requests) == count
    ollama.replies = [lambda body: {"category": "Other", "items": [{"number": n, "english": "Thing", "group": "Other"}
                                    for n in range(1, body["messages"][1]["content"].count("BENDA") + 1)]}]
    explain(LocalAI(settings), "receipt", "", [f"BENDA {chr(65 + n % 26)}{chr(65 + n // 26)}" for n in range(60)])
    assert len(ollama.requests) == count + 3


def test_failure_keeps_the_reading_and_can_be_repeated(malay, ollama):
    ollama.replies = ["nonsense"]
    malay.worker.step()
    d = malay.store.document(1)
    assert d["state"] == "ready" and d["explained"] == -1 and malay.worker.step() is False  # no endless retries
    assert "Try again" in malay.get("/documents/1").text
    ollama.replies = [ENGLISH]
    malay.post("/documents/1/explain"), malay.worker.step()
    assert malay.store.document(1)["explained"] == 1


def test_a_persons_words_are_kept(malay, ollama):
    form(malay, 1, category="Canteen", item_english=["My rice", "", "", "", "", ""], action="save")
    malay.worker.step()
    d = malay.store.document(1)
    assert d["items"][0]["english"] == "My rice" and d["items"][0]["grp"] == "Food" and d["category"] == "Canteen"
    names = [i["description"] for i in d["items"]]
    form(malay, 1, item_description=["GARAM", *names[1:]], action="save")
    d = malay.store.document(1)
    assert d["explained"] == 0 and (d["items"][0]["english"], d["items"][0]["grp"]) == ("", "") and d["items"][1]["grp"] == "Food"
    ollama.replies = [{"category": "Groceries", "items": [{"number": 1, "english": "Salt", "group": "Food"}]}]
    malay.worker.step()
    assert malay.store.document(1)["items"][0]["english"] == "Salt" and malay.store.document(1)["category"] == "Canteen"


def test_ai_category_is_not_learned_until_a_person_chooses_it(malay):
    malay.worker.step()
    malay.post("/documents/approve-ready")
    with malay.store.connect() as c:
        assert not c.execute("SELECT * FROM sellers").fetchall()


def test_report_and_excel_for_a_period(malay):
    malay.worker.step()
    assert "Open draft report to print" in malay.get("/reports").text and "MYR 70.85" in malay.get("/report?all=1").text
    assert "No documents" in malay.get("/report").text and "not approved" in malay.get("/report?doc=1").text
    form(malay, 1)
    page = malay.get("/report?start=2026-12-01&end=2026-12-31").text
    for words in ("MYR 70.85", "SABUN BASUH PINGGAN", "Dishwashing soap", "Household", "Prepared by", "01/12/2026 to 31/12/2026"):
        assert words in page, words
    assert "No documents" in malay.get("/report?start=2027-01-01").text and malay.get("/reports?start=bad&end=2026-12-31").status_code == 200
    assert malay.get("/report?doc=99").status_code == 404
    book = load_workbook(io.BytesIO(malay.get("/export.xlsx?start=2026-12-01").content))
    rows = list(book["Items"].values)
    assert rows[1][3:6] == ("BERAS TEMPATAN 5KG", "Local rice 5kg", "Food") and rows[1][8] == 26
    assert ("Not in the items (tax, discount, rounding, missing amounts)", 0, "MYR", 0.02) in [r[:4] for r in book["Summary"].values]
    assert ("Food", 4, "MYR", 58.4) in [r[:4] for r in book["Summary"].values]
    assert load_workbook(io.BytesIO(malay.get("/export.xlsx?start=2027-01-01").content))["Items"].max_row == 1


def test_older_database_is_upgraded(tmp_path):
    store = Store(tmp_path)
    store.add("a.png", "x", b"x")
    c = sqlite3.connect(store.path)
    for table, name in (("items", "english"), ("items", "grp"), ("documents", "explained"), ("documents", "category_by")):
        c.execute(f"ALTER TABLE {table} DROP COLUMN {name}")
    c.execute("UPDATE documents SET state='approved'")
    c.commit(), c.close()
    assert Store(tmp_path).next_unexplained()["id"] == 1 and Store(tmp_path).document(1)["name"] == "a.png"


def test_a_skipped_item_never_shifts_the_names(settings, ollama):
    """The real AI once left out one of 12 items and gave each later item the name of its neighbour."""
    right = {"SYAMPU": "Shampoo", "SUSU": "Milk", "TEH": "Tea"}

    def reply(body):
        names = [n for n in right if f". {n}\n" in body["messages"][1]["content"]]
        if len(names) == 3:
            names.remove("SYAMPU")
        return {"category": "Groceries", "items": [{"number": n, "english": right[x], "group": "Other"} for n, x in enumerate(names, 1)]}

    ollama.replies = [reply]
    found = explain(LocalAI(settings), "receipt", "", list(right))
    assert {k: v[0] for k, v in found.items.items()} == right and len(found.calls) == 3 and not found.problem


def test_word_list_hints():
    assert hints(["GULA MELAKA 500G", "GAM UHU", "GAMBIR", "PEMADAM"]) == {"GULA MELAKA": "palm sugar", "GAM": "glue", "PEMADAM": "eraser"}
    assert all(word == word.upper() and english for word, english in _words())
