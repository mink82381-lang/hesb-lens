"""The live test: the score belongs to the answers as the system gave them, whatever happens later."""
import sqlite3

import pytest
from conftest import SAMPLES
from fastapi.testclient import TestClient

from hesb_lens import trials
from hesb_lens.db import Store
from hesb_lens.web.app import create_app


def reading(seller="ABC HO TRADING", total="31.00", status="Verified", first=None):
    f = lambda v, s=status: {"value": v, "proposed": v, "status": s, "reason": "", "source": "ai", "lines": []}
    return {"images": [], "lines": [], "calls": [], "first": first, "doc_type": "receipt", "currency": "MYR", "used_ai": True, "notes": [], "items_note": "",
            "seconds": 7.5, "items": [], "fields": {"seller": f(seller), "date": f("2019-01-09"), "address": f("", "Not found"), "total": f(total, "Needs review")}}


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def add(store, name="a", **more):
    doc = store.add(name, name, b"x")
    store.save_reading(doc, reading(**more))
    return doc


def only(store):
    return trials.results(store)[0]


def test_receipts_join_only_while_a_test_is_open(store):
    add(store, "before")
    t = trials.start(store, " Examiners ", "7")
    assert trials.start(store, "again", "7") == t  # one test at a time
    add(store, "during")
    trials.end(store, t)
    add(store, "after")
    found = only(store)
    assert found["name"] == "Examiners" and [r["name"] for r in found["receipts"]] == ["during"]


def test_the_score_counts_silent_and_warned_mistakes(store):
    t = trials.start(store, "", "7")
    add(store)
    r = only(store)["receipts"][0]
    assert {k: a["status"] for k, a in r["answers"].items()} == {"seller": "Verified", "date": "Verified", "address": "Not found", "total": "Needs review"}
    for field, verdict in (("seller", "wrong"), ("date", "right"), ("address", "skip"), ("total", "wrong")):
        assert trials.judge(store, r["id"], field, verdict)
    s = only(store)["score"]
    assert (s["right"], s["judged"], s["silent"], s["warned"], s["waiting"], s["percent"], s["seconds"]) == (1, 3, 1, 1, 0, 33.3, 7.5)
    assert s["fields"]["address"] == (0, 0) and s["fields"]["date"] == (1, 1)
    assert trials.judge(store, r["id"], "total", "")  # taken back
    assert only(store)["score"]["waiting"] == 1
    assert not trials.judge(store, r["id"], "total", "perfect") and not trials.judge(store, 99, "total", "right")
    trials.end(store, t)
    assert not trials.judge(store, r["id"], "total", "right")  # finished


def test_a_correction_or_a_second_reading_does_not_change_the_answers(store):
    trials.start(store, "", "7")
    doc = add(store)
    store.save_person(doc, {"seller": "THE RIGHT SHOP", "total": "13.00"}, [], "receipt", "MYR", "", True, True)
    store.requeue(doc)
    store.save_reading(doc, reading(seller="ANOTHER"))
    a = only(store)["receipts"][0]["answers"]
    assert (a["seller"]["value"], a["total"]["value"], a["total"]["status"]) == ("ABC HO TRADING", "31.00", "Needs review")


def test_answers_wait_for_the_second_look_unless_a_person_takes_over(store):
    trials.start(store, "", "7")
    doc = add(store, first={"x": 1})
    trials.settle(store)
    assert only(store)["receipts"][0]["answers"] == {}
    store.save_reading(doc, reading(total="32.00"), second=True)
    assert only(store)["receipts"][0]["answers"]["total"]["value"] == "32.00"
    other = add(store, "b", first={"x": 1})
    store.save_person(other, {"total": "1.00"}, [], "receipt", "MYR", "", False, True)
    assert only(store)["receipts"][0]["answers"]["total"]["value"] == "31.00"


def test_deleting_a_receipt_removes_its_answers_but_not_the_judgement(store):
    trials.start(store, "", "7")
    doc = add(store)
    trials.judge(store, only(store)["receipts"][0]["id"], "seller", "right")
    store.delete(doc)
    again = add(store, "b", seller="B")  # SQLite gives it the same number
    assert again == doc
    new, old = only(store)["receipts"]
    assert old["document_id"] is None and {a["value"] for a in old["answers"].values()} == {""} and old["answers"]["seller"]["verdict"] == "right"
    assert new["answers"]["seller"]["value"] == "B" and only(store)["score"]["right"] == 1


def test_an_older_database_gets_the_new_tables(store):
    add(store)
    with sqlite3.connect(store.path) as c:
        for table in ("trial_answers", "trial_receipts", "trials"):
            c.execute(f"DROP TABLE {table}")
    store = Store(store.folder)
    assert store.counts()["review"] == 1 and trials.results(store) == []


def test_the_pages(settings):
    app = create_app(settings, start_worker=False)
    c, store = TestClient(app, base_url="http://127.0.0.1:8765"), app.state.store
    assert "Start the test" in c.get("/live-test").text
    c.post("/live-test", data={"name": "<b>Examiners"})
    assert "&lt;b&gt;Examiners" in c.get("/live-test").text
    c.post("/upload", files=[("files", ("cafe.jpg", (SAMPLES / "cafe-photo.jpg").read_bytes(), "image/jpeg"))])
    assert "Waiting to be read" in c.get("/live-test").text
    store.save_reading(1, reading())
    text = c.get("/live-test").text
    assert "MYR 31.00" in text and "09/01/2019" in text and "Nothing found" in text and text.count('data-verdict="right"') == 3
    r = trials.results(store)[0]["receipts"][0]["id"]
    assert c.post(f"/live-test/answers/{r}", data={"field": "total", "verdict": "right"}).status_code == 200
    assert c.post(f"/live-test/answers/{r}", data={"field": "total", "verdict": "x"}).status_code == 400
    assert "100.0%" in c.get("/live-test").text
    assert c.get("/live-test/1", follow_redirects=False).status_code == 303  # still open
    page = c.post("/live-test/1/finish")
    assert page.url.path == "/live-test/1" and "3 answers were not judged" in page.text
    assert "1 of 1" in c.get("/live-test").text and c.get("/live-test/9").status_code == 404
    store.delete(1)
    assert "Deleted" in c.get("/live-test/1").text
