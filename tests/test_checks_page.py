"""The receipt detective and the company rules."""
import io

import pytest
from conftest import SAMPLES, lines
from fake_ollama import RECEIPT
from PIL import Image
from test_app import add, client  # noqa: F401  (client is a fixture)

from hesb_lens import company_rules
from hesb_lens.detective import copies, odd, prints, same_paper
from hesb_lens.worker import Worker

PAPER = ["KEDAI CONTOH SDN BHD", "CO REG 123456-A", "TEL 04-7301234", "05400 ALOR SETAR", "INV KR-004512", "14/11/2026 10:42:17", "BERAS 13.00", "SUSU 7.90", "TOTAL 20.90"]


def doc(n, paper=PAPER, **more):
    return {"id": n, "seller": "KEDAI CONTOH SDN BHD", "date": "2026-11-14", "total": "20.90", "number": "", "currency": "MYR", "added_at": "2026-12-26T10:00:00",
            "doc_type": "receipt", "folder_id": 0, "items": [], "prints": prints(lines(*paper)), **more}


def test_the_same_paper_with_a_changed_total():
    changed = [t.replace("20.90", "80.90") for t in PAPER]
    found = copies([doc(1), doc(2, changed, total="80.90")])
    assert list(found) == [2] and found[2][0].other == 1 and "MYR 80.90 here and MYR 20.90 there" in found[2][0].text


def test_another_visit_to_the_same_shop_is_no_copy():
    later = [t.replace("10:42:17", "18:05:44").replace("KR-004512", "KR-004519") for t in PAPER]
    assert not copies([doc(1), doc(2, later, date="2026-11-20")])
    assert not same_paper(prints(lines(*PAPER)), prints(lines("10:42:17", "OTHER 998877", "TOTAL 5.00")))
    assert prints(lines("2:15 PM"))["times"] == prints(lines("14:15"))["times"] and not prints(lines("RM 12.34", "2026"))["times"]


def test_same_facts_without_a_time():
    assert "seller, date and total" in copies([doc(1, []), doc(2, [])])[2][0].text
    assert "receipt number" in copies([doc(1, [], number="KR-004512"), doc(2, [], number="KR-004512", total="9.00")])[2][0].text


def test_future_dates_and_unusual_totals():
    usual = [doc(n, [], total=t, date=f"2026-11-0{n}") for n, t in enumerate(("10.00", "12.00", "11.00", "13.00"), 1)]
    assert not odd(usual)
    assert "much more than usual" in odd([*usual, doc(5, [], total="90.00")])[5][0].text
    assert not odd([*usual[:3], doc(5, [], total="90.00")])  # too few to know what is usual
    assert "after the day" in odd([doc(1, date="2027-01-02")])[1][0].text and not odd([doc(1, date="2026-12-26")]) and not odd([doc(1, date="")])


@pytest.mark.parametrize("kind, value, good, bad", [
    ("most", "RM 20", {"total": "20.00"}, {"total": "20.01"}), ("weekend", "", {"date": "2026-11-13"}, {"date": "2026-11-14"}),
    ("words", "Cigarettes, beer", {"items": [{"description": "SUSU", "english": "Milk", "grp": "Drinks"}]}, {"items": [{"description": "ROKOK", "english": "Cigarette", "grp": "Other"}]}),
    ("group", "Clothing", {"items": [{"description": "SUSU", "english": "Milk", "grp": "Drinks"}]}, {"items": [{"description": "BAJU", "english": "Shirt", "grp": "Clothing"}]}),
    ("age", "42", {}, {"date": "2026-11-13"})])
def test_rules(kind, value, good, bad):
    stored, problem = company_rules.clean(kind, value)
    rule = {"id": 7, "folder_id": 3, "kind": kind, "value": stored}
    assert not problem and company_rules.words_for(rule)
    assert not company_rules.check([rule], [doc(1, folder_id=3, **good)]) and company_rules.check([rule], [doc(1, folder_id=3, **bad)])[1][0].key == "rule-7"
    assert not company_rules.check([rule], [doc(1, folder_id=4, **bad)]) and company_rules.check([{**rule, "folder_id": -1}], [doc(1, folder_id=4, **bad)])
    assert not company_rules.broken(rule, doc(1, date="", total=""))


def test_page(client, ollama):  # noqa: F811
    ollama.replies = [RECEIPT]
    add(client)
    client.worker.step()
    assert "Nothing odd was found" in client.get("/checks").text and client.store.document(1)["state"] == "ready"
    assert "Type the highest total" in client.post("/rules", data={"kind": "most", "value": "lots"}).text and not client.store.rules()
    client.post("/rules", data={"kind": "most", "value": "20"})
    client.post("/rules", data={"kind": "most", "value": "20.00"})  # the same rule again
    folder, _ = client.store.save_folder("Staff meals")
    client.post("/rules", data={"kind": "words", "value": "soap", "folder": folder})
    assert len(client.store.rules()) == 2
    html = client.get("/checks").text
    assert "The total is MYR 27.35" in html and "It has" not in html
    client.store.move([1], folder)
    assert "The total is MYR 27.35" in client.get("/documents/1").text
    assert client.store.document(1)["state"] == "ready"  # a warning, not a review
    rule = client.store.rules()[0]["id"]
    client.post("/checks/1/fine", data={"warning": f"rule-{rule}"})
    assert "The total is MYR 27.35" not in client.get("/checks").text
    client.store.delete_folder(folder)
    assert [r["kind"] for r in client.store.rules()] == ["most"]
    client.post(f"/rules/{rule}/delete")
    assert not client.store.rules()


def test_a_second_photo_is_found_in_the_app(client, ollama):  # noqa: F811
    ollama.replies = [RECEIPT, {**RECEIPT, "number": "KR-009999"}]
    add(client)
    client.worker.step()
    picture = Image.open(SAMPLES / "receipt.png").convert("RGB")
    small, data = picture.resize((picture.width * 9 // 10, picture.height * 9 // 10)), io.BytesIO()
    small.save(data, "JPEG", quality=70)
    client.post("/upload", files={"files": ("again.jpg", data.getvalue())})
    while client.worker.step():
        pass
    with client.store.connect() as c:
        c.execute("UPDATE documents SET prints=''")  # as if an older version had read them
    found = client.store.warnings()
    assert [d["id"] for d, _ in found] == [2] and found[0][1][0].other == 1
    assert "May be the same paper as receipt 1" in client.get("/checks").text
    client.store.delete(1)
    assert not client.store.warnings()


def test_the_reader_and_a_question_take_turns(client, monkeypatch):  # noqa: F811
    held = []
    monkeypatch.setattr(Worker, "step", lambda self: held.append(self.busy.locked()) or setattr(self, "_stopping", True) or False)
    client.worker.wake.set()
    client.worker.run()
    assert held == [True] and not client.worker.busy.locked()
