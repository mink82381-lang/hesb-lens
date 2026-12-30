"""Questions about all receipts. The list of questions runs without the AI here; tools/try_questions.py asks the real one."""
import sys
from datetime import date
from decimal import Decimal

import pytest
from conftest import ROOT, SAMPLES
from fake_ollama import RECEIPT
from test_app import add, client  # noqa: F401  (client is a fixture)

from hesb_lens import periods
from hesb_lens.ai import LocalAI
from hesb_lens.asking import answer, plan_for

sys.path.insert(0, str(ROOT / "tools"))
from try_questions import DOCS, NEW, QUESTIONS, TODAY  # noqa: E402

D = date


@pytest.mark.parametrize("text, spans", [
    ("spending last month", [(D(2026, 11, 1), D(2026, 11, 30))]), ("in the last 3 months", [(D(2026, 9, 27), D(2026, 12, 26))]),
    ("belanja bulan lepas", [(D(2026, 11, 1), D(2026, 11, 30))]), ("dua minggu lepas", [(D(2026, 12, 13), D(2026, 12, 26))]),
    ("this week", [(D(2026, 12, 21), D(2026, 12, 27))]), ("in January", [(D(2026, 1, 1), D(2026, 1, 31))]),
    ("since 1 December 2026", [(D(2026, 12, 1), None)]), ("before October 2026", [(None, D(2026, 9, 30))]), ("after 2025", [(D(2026, 1, 1), None)]),
    ("between October and November", [(D(2026, 10, 1), D(2026, 11, 30))]), ("compare January and March 2025", [(D(2025, 1, 1), D(2025, 1, 31)), (D(2025, 3, 1), D(2025, 3, 31))]),
    ("on 12/12/2026", [(D(2026, 12, 12), D(2026, 12, 12))]), ("yesterday", [(D(2026, 12, 25), D(2026, 12, 25))]), ("last year", [(D(2025, 1, 1), D(2025, 12, 31))]),
    ("receipts above RM 2000", []), ("what may I buy", []), ("in May", [(D(2026, 5, 1), D(2026, 5, 31))]), ("total", [])])
def test_periods(text, spans):
    assert periods.find(text, TODAY)[0] == spans


def ask(question, docs=DOCS, **more):
    plan, _ = plan_for(question, docs, TODAY, **more)
    return answer(plan, docs, waiting=4)


def test_the_words_alone_never_give_a_wrong_amount():
    """Without the AI a question may stay unanswered, but an amount must be the right one."""
    unsure = 0
    for question, wanted in [*QUESTIONS, *NEW]:
        a = ask(question)
        text = " ".join([a["text"], *a.get("understood", []), *(f"{b['name']} {b['text']}" for b in a.get("bars", []))])
        if not a["ok"]:
            unsure += 1
        else:
            assert all(w in text for w in wanted), (question, text)
    assert unsure <= 14


def test_unknown_words_get_no_amount_until_the_person_leaves_them_out():
    a = ask("How much did we burn on fuel in December 2026?")
    assert not a["ok"] and a["unclear"] == "burn" and "80" not in a["text"]
    assert "80.00" in ask("How much did we burn on fuel in December 2026?", ignore="burn")["text"]
    for q in ("How much was spent without food?", "How many litres of petrol did we buy?", "How much did we pay in cash?", "Spending next month"):
        assert not ask(q)["ok"], q


def test_the_ai_explains_one_word_and_never_an_amount(settings, ollama):
    ollama.replies = [{"means": "products: Household"}, {"fits": "yes"}, None]
    a = ask("How much on cleaning products?", ai=LocalAI(settings))
    assert "18.50" in a["text"] and any("cleaning" in n and "Household" in n for n in a["notes"])
    assert len(ollama.requests) == 2 and "58.40" not in str(ollama.requests) and "images" not in ollama.requests[0]["messages"][1]
    ollama.replies = [{"means": "a person"}]
    assert not ask("How much did Ali spend?", ai=LocalAI(settings))["ok"]
    ask("How much at Mydin?", ai=LocalAI(settings))
    assert len(ollama.requests) == 3  # clear words do not need the AI


def test_a_kind_that_does_not_really_fit_gives_no_amount(settings, ollama):
    for means in ("products: Food", "receipts: Groceries"):
        ollama.replies = [{"means": means}, {"fits": "no"}, None]
        a = ask("How much did we spend on toys?", ai=LocalAI(settings))
        assert not a["ok"] and a["unclear"] == "toys" and "MYR" not in a["text"]


def test_a_kind_of_shop_is_no_shop_name():
    assert ask("How much did we spend on books?")["unclear"] == "books"  # not everything from Popular Book Co
    assert "96.00" in ask("What did we pay at Popular Book?")["text"]


def test_travel_is_a_kind_of_spending():
    assert "145.00 on 2 receipts" in ask("How much did we spend on travel this year?")["text"] and "145.00" in ask("Berapa belanja perjalanan tahun ini?")["text"]


def test_receipts_of_a_similar_kind_are_mentioned(settings, ollama):
    medicine = [{"means": "products: Medicine and health"}, {"fits": "yes"}]
    ollama.replies = [*medicine, *medicine, None]
    a = ask("How much did we spend on medicine?", ai=LocalAI(settings))
    assert a["text"] == "No approved receipt matches this. But 1 receipt in the category Medical has a total of MYR 120.00." and [r["doc"] for r in a["rows"]] == [8]
    assert "120.00" not in ask("How much did we spend on medicine in December 2026?", ai=LocalAI(settings))["text"]
    a = ask("How much for food in November 2026?", [d for d in DOCS if d["id"] == 8])
    assert a["text"] == "No approved receipt matches this." and not a["rows"]
    a = ask("How much on petrol?", [{**DOCS[2], "category": "Other"}])
    assert "But items in the group Fuel and transport cost MYR 80.00, on 1 receipt" in a["text"]


def test_items_currencies_and_missing_amounts():
    a = ask("How much did we pay for milk?")
    assert "15.80" in a["text"] and any("Pulled milk tea" in n for n in a["notes"])
    foreign = [*DOCS, {**DOCS[0], "id": 11, "currency": "SGD"}]
    a = ask("How much at Mydin?", foreign)
    assert "MYR 99.70 and SGD 58.40" in a["text"] and any("currency" in n for n in a["notes"])
    unread = [*DOCS, {**DOCS[0], "id": 12, "fields": {**DOCS[0]["fields"], "total": {"value": "", "status": "Not found"}}}]
    a = ask("How much at Mydin?", unread)
    assert "99.70" in a["text"] and any("could not be read" in n for n in a["notes"])
    assert sum(Decimal(r["amount"].split()[1].replace(",", "")) for r in ask("How much did we spend in total?")["rows"]) == Decimal("928.85")


def test_nothing_stored_yet():
    for question, _ in [*QUESTIONS, *NEW]:
        assert answer(plan_for(question, [], TODAY)[0], [])["text"]


def test_page(client, ollama):  # noqa: F811
    ollama.replies = [RECEIPT]
    add(client)
    client.worker.step()
    assert "Ask HESB Lens" in client.get("/ask").text
    say = lambda q, **more: client.post("/ask", data={"question": q, **more})
    assert "No approved receipt" in say("How much did we spend?").text
    client.store.approve_ready()
    html = say("How much did we spend in November 2026?").text
    assert "MYR 27.35 on 1 receipt" in html and 'href="/documents/1"' in html and " style=" not in html and "<html" not in html
    assert "<script>" not in say("<script>alert(1)</script>").text
    assert say("  ").status_code == 400
    ollama.replies = [500]
    assert "could not help" in say("How much for gizmos?").text and not client.worker.busy.locked()
    before = len(ollama.requests)
    (SAMPLES / "cafe-photo.jpg").exists() and add(client, "cafe-photo.jpg")
    assert "reading receipts now" in say("How much for gizmos?").text and len(ollama.requests) == before
