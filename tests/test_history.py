"""The history of every document, and the energy warnings."""
import io
import sqlite3
from datetime import datetime

import pytest
from conftest import SAMPLES
from fake_ollama import BILL, BILL_DETAILS, CAFE, RECEIPT
from openpyxl import load_workbook
from test_app import add, client, form  # noqa: F401  (client is a fixture)
from test_energy import bill, store_bills, truths

from hesb_lens import energy
from hesb_lens.db import Store


def steps(store, doc_id=1):
    return [e["step"] for e in store.document(doc_id)["history"]]


def rows(event):
    return {r["what"]: (r["before"], r["after"]) for r in event["rows"]}


@pytest.fixture
def one_bill(client, ollama):  # noqa: F811
    ollama.replies = [BILL, BILL_DETAILS]
    add(client, "electricity-bill.png")
    while client.worker.step():
        pass
    return client


def test_a_bill_from_the_first_to_the_last_step(one_bill, ollama):
    store = one_bill.store
    first = store.document(1)["history"]
    assert [e["step"] for e in first][:2] == ["added", "read"] and first[0]["note"] == "electricity-bill.png" and first[1]["who"] == "HESB Lens"
    read = rows(first[1])
    assert read["Type"] == ("", "Utility bill") and read["Total"] == ("", store.document(1)["fields"]["total"]["value"]) and "with the AI" in first[1]["note"] and "Version" in first[1]["note"]
    form(one_bill, 1, usage_kwh="321", action="save")
    assert rows(store.document(1)["history"][-1]) == {"Energy used (kWh)": ("312", "321")}
    form(one_bill, 1)
    assert steps(store)[-2:] == ["corrected", "approved"]
    form(one_bill, 1, action="save")
    assert steps(store)[-1] == "reopened"
    form(one_bill, 1)
    ollama.replies = [BILL, BILL_DETAILS]
    one_bill.post("/documents/1/read-again")
    one_bill.post("/documents/1/read-again")  # it is waiting already
    assert steps(store)[-2:] == ["approved", "again"] and "approved before" in store.document(1)["history"][-1]["note"]
    while one_bill.worker.step():
        pass
    again = [e for e in store.document(1)["history"] if e["step"] == "read"][-1]
    assert rows(again) == {"Energy used (kWh)": ("321", "312")} and "Only what changed" in again["note"]  # the correction that was lost can still be seen
    page = one_bill.get("/documents/1").text
    assert "312 changed to 321" in page and "321 changed to 312" in page and "Approval taken back" in page
    assert "312 changed to 321" in one_bill.get("/report?doc=1").text


def test_the_history_of_a_deleted_bill_stays(one_bill, ollama):
    store = one_bill.store
    form(one_bill, 1, usage_kwh="321")
    one_bill.post("/documents/1/delete")
    gone = store.deleted()
    assert len(gone) == 1 and gone[0][-1]["step"] == "deleted" and rows(gone[0][-1])["Energy used (kWh)"] == ("321", "") and gone[0][-1]["note"] == "It was approved."
    assert "electricity-bill.png" in one_bill.get("/history").text and "No longer here" in one_bill.get("/history?step=deleted").text
    ollama.replies = [RECEIPT]
    add(one_bill)  # gets the number of the deleted bill
    assert store.document(1)["name"] == "receipt.png" and steps(store) == ["added"]
    book = load_workbook(io.BytesIO(one_bill.get("/export.xlsx").content))["History"]
    found = [dict(zip([c.value for c in book[1]], [c.value for c in r])) for r in book.iter_rows(min_row=2)]
    assert {r["File"] for r in found} == {"electricity-bill.png"} and isinstance(found[0]["When"], datetime) and "HistoryTable" in book.tables
    assert ("Corrected", "Energy used (kWh)", "312", "321") in [(r["Step"], r["Field"], r["Before"], r["After"]) for r in found]
    add(one_bill, "electricity-bill.png")  # the same file again
    assert steps(store, 2)[-2:] == ["deleted", "added"] and not store.deleted()


def test_a_deleted_receipt_leaves_no_values(client, ollama):  # noqa: F811
    ollama.replies = [RECEIPT]
    add(client)
    client.worker.step()
    form(client, 1, number="PRIVATE-77")
    client.post("/documents/1/delete")
    with client.store.connect() as c:
        kept = [tuple(r) for r in c.execute("SELECT what, before, after, note FROM history")]
    assert set(kept) == {("", "", "", ""), ("", "", "", "It was approved.")} and [e["step"] for e in client.store.deleted()[0]][-1] == "deleted"
    assert "Name removed" in str(list(load_workbook(io.BytesIO(client.get("/export.xlsx").content))["History"].values)) and "Document 1" in client.get("/history").text


def test_a_bill_that_was_called_a_receipt_keeps_its_history(one_bill):
    form(one_bill, 1, doc_type="receipt")
    one_bill.post("/documents/1/delete")
    assert rows(one_bill.store.deleted()[0][-1])["Energy used (kWh)"] == ("312", "")


def test_approving_without_opening_is_said(client, ollama):  # noqa: F811
    ollama.replies = [RECEIPT, CAFE, CAFE]
    add(client), add(client, "cafe-photo.jpg")
    while client.worker.step():
        pass
    client.post("/documents/approve-ready")
    assert "not opened" in client.store.document(1)["history"][-1]["note"]
    form(client, 2)
    last = client.store.document(2)["history"][-1]
    assert last["note"] == "" and [(r["what"], r["note"]) for r in last["rows"]] == [("Total", "Accepted, the page did not prove it")]
    assert "second" in steps(client.store, 2)


def test_folders_in_the_history(client):  # noqa: F811
    store = client.store
    store_bills(store, [bill(1, "2025-01-01", "2025-01-31", "100"), bill(2, "2025-01-01", "2025-01-31", "100", account="7")])
    a, _ = store.save_folder("Factory A")
    b, _ = store.save_folder("Factory B")
    store.move([1, 2], a), store.move([1], a), store.move([2], b)
    assert steps(store) == ["added", "moved"] and rows(store.document(2)["history"][-1]) == {"Folder": ("Factory A", "Factory B")}
    store.delete(2)
    assert not store.deleted(a) and len(store.deleted(b)) == 1 and len(store.newest_history(b)[0]) == 4 and store.newest_history(b)[1] == 4
    store.delete_folder(a)
    assert rows(store.document(1)["history"][-1]) == {"Folder": ("Factory A", "No folder")} and len(store.newest_history(0)[0]) == 3
    client.get(f"/folders/{b}/open")
    assert "1.png" not in client.get("/history").text and "2.png" in client.get("/history").text


def test_documents_from_an_older_version_get_what_is_known(one_bill, settings):
    form(one_bill, 1, usage_kwh="321")
    with sqlite3.connect(one_bill.store.path) as c:
        c.execute("DROP TABLE history")
    store = Store(settings.data_dir)
    events = store.document(1)["history"]
    assert [e["step"] for e in events] == ["added", "read", "corrected", "approved"] and "before version 7.22" in events[1]["note"]
    assert "Energy used (kWh)" not in rows(events[1]) and rows(events[2])["Energy used (kWh)"] == ("312", "321")  # what a person typed was not read
    assert len(Store(settings.data_dir).document(1)["history"]) == 4  # only once


def test_the_older_final_type_is_written_in_words(one_bill, settings):
    form(one_bill, 1, doc_type="invoice")
    with sqlite3.connect(one_bill.store.path) as c:
        c.execute("DROP TABLE history")
    store = Store(settings.data_dir)
    assert rows(store.document(1)["history"][2])["Type"] == ("Utility bill", "Invoice")
    store.delete(1)
    assert store.deleted()[0][-1]["rows"]


def months(*uses, **more):
    return [bill(n, f"2025-{n:02d}-01", f"2025-{n:02d}-28", str(use), **more) for n, use in enumerate(uses, 1)]


def test_a_month_above_or_below_normal():
    said = lambda *uses: {w["id"]: w["text"] for w in energy.report(months(*uses), "Sabah")["unusual"]}
    assert said(1000, 1000, 1300, 1000).keys() == {3} and "Mar 2025 is 30% above normal: 1,300 kWh, and 1,000 kWh is normal" in said(1000, 1000, 1300, 1000)[3]
    assert not said(1000, 1000, 1299, 1000) and "30% below" in said(1000, 1000, 700, 1000)[3] and "Check the number" not in said(1000, 1000, 700, 1000)[3]
    assert not said(1000, 1000, 5000)  # two other bills do not say what is normal
    assert "5.0 times" in said(1000, 1000, 5000, 1000)[3] and "Check the number" in said(1000, 1000, 400, 1000)[3]
    assert not said(0, 0, 0, 5) and not said()
    long = [*months(1000, 1000, 1000), bill(4, "2025-04-01", "2025-05-05", "1250")]  # 35 days instead of 28
    assert not energy.report(long, "Sabah")["unusual"]


def test_close_to_the_limit():
    gj = lambda total, n=12: months(*[round(total / n / 0.0036)] * n)
    level = lambda docs: (energy.limit_warning(docs) or {}).get("level")
    assert level(gj(17200)) is None and level(gj(17300)) == "near" and level(gj(21590)) == "near" and level(gj(21601)) == "over" and energy.limit_warning([]) is None
    pace = energy.limit_warning(gj(6000, 3))
    assert pace["level"] == "near" and "May reach" in pace["text"] and "estimate" in pace["text"] and level(gj(6000, 2)) is None and level(gj(3000, 3)) is None
    past = [*gj(22000), *[bill(n + 20, f"2026-{n:02d}-01", f"2026-{n:02d}-28", "10") for n in range(1, 13)]]
    assert "was reached in the 12 months up to Dec 2025" in energy.limit_warning(past)["text"]


def test_the_warnings_in_the_app(client):  # noqa: F811
    store = client.store
    a, _ = store.save_folder("Factory A")
    store.save_folder("Office")
    store_bills(store, [*truths("electricity-factory"), *({**d, "id": d["id"] + 20} for d in truths("electricity-office"))])
    store.move(list(range(1, 13)), a)
    assert [(w["folder"], w["level"]) for w in store.limit_warnings()] == [("Factory A", "over")] and not store.limit_warnings(0)
    with store.connect() as c:
        c.execute("UPDATE fields SET value='1100000' WHERE document_id=3 AND name='usage_kwh'")
    for url in ("/checks", "/energy", "/documents/3", "/energy/report"):
        assert "Mar 2025 is" in client.get(url).text and "above normal" in client.get(url).text, url
    assert "Factory A" in client.get("/checks").text and "At or above the EECA limit" in client.get("/checks").text and "At or above" in client.get("/energy").text
    key = "energy-1100000"
    assert str(client.post("/checks/3/fine", data={"warning": key, "back": "energy"}).url).endswith("/energy")
    assert "Mar 2025 is" not in client.get("/checks").text and "Mar 2025 is" not in client.get("/energy").text and "marked this as fine on" in client.get("/energy/report").text
    assert steps(store, 3)[-1] == "fine" and "Mar 2025 is" in store.document(3)["history"][-1]["note"]
    form(client, 3, usage_kwh="1200000")
    assert "Mar 2025 is" in client.get("/checks").text  # another number is another warning
    client.post("/checks/3/fine", data={"warning": "rubbish"})
    assert steps(store, 3)[-1] == "approved"
    book = load_workbook(io.BytesIO(client.get("/export.xlsx").content))["Energy by bill"]
    head = [c.value for c in book[1]]
    assert any(abs(r[head.index("Above or below normal")] - 0.63) < 0.01 for r in book.iter_rows(min_row=2, values_only=True) if r[0] == 3)


def test_the_printed_report_has_the_history(client):  # noqa: F811
    store_bills(client.store, truths("electricity-factory"))
    form(client, 2, usage_kwh="650000")
    client.post("/documents/12/delete")
    text = client.get("/energy/report").text
    assert "History of these bills" in text and "649314 changed to 650000" in text and "Bills that were deleted" in text and "Document 12, 12.png" in text and "737340 kWh" in text
    assert "Document 12, 12.png" not in client.get("/energy/report?last=2025-06").text
