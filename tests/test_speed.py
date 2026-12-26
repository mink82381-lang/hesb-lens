"""Reading a pile of receipts quickly must give the same answers as reading them one by one."""
import io
import json
import threading
import time

import pytest
from conftest import SAMPLES
from fake_ollama import CAFE, RECEIPT
from fastapi.testclient import TestClient
from PIL import Image

from hesb_lens import ocr
from hesb_lens.ai import PAGE_PROMPT, PAGE_SCHEMA, LocalAI, page_question, split_item, written_so_far
from hesb_lens.pipeline import prepare, read_document
from hesb_lens.web.app import create_app

PHOTO = SAMPLES / "cafe-photo.jpg"
BETTER = CAFE | {"total": "25.25"}


@pytest.fixture
def client(settings):
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.store, c.worker = app.state.store, app.state.worker
    return c


def add(client, *names):
    client.post("/upload", files=[("files", (n, (SAMPLES / n).read_bytes())) for n in names])


def without_time(r):
    return json.dumps({k: v for k, v in r.items() if k not in ("seconds", "images", "calls", "first")}, sort_keys=True)


def test_a_pause_before_the_second_look_changes_no_answer(settings, ollama):
    ai, data = LocalAI(settings), PHOTO.read_bytes()
    ollama.replies = [CAFE, BETTER]
    whole = read_document("a.jpg", data, settings, ai)
    ollama.replies = [CAFE, BETTER]
    one = read_document("a.jpg", b"", settings, ai, prepared=prepare("a.jpg", data, settings), pause=True)
    kept = json.loads(json.dumps(one["first"]))  # it is stored in a file between the two looks
    two = read_document("a.jpg", data, settings, ai, first=kept)
    assert one["first"] and one["fields"]["total"]["status"] == "Needs review"
    assert not two["first"] and without_time(two) == without_time(whole) and two["fields"]["total"]["value"] == "25.25"
    assert len(two["calls"]) == len(whole["calls"]) == 2


def test_first_answers_of_every_document_come_before_a_second_look(client, ollama):
    ollama.replies = [CAFE, RECEIPT, BETTER]
    add(client, "cafe-photo.jpg", "receipt.png")
    assert client.worker.step()
    assert client.worker._next[0] == 2  # the text of the next document is already being read
    cafe = client.store.document(1)
    assert cafe["state"] == "review" and cafe["again"] == 1 and cafe["fields"]["seller"]["value"] == CAFE["seller"]
    assert 'id="second"' in client.get("/documents/1").text and client.get("/status?doc=1").json()["looked"] is False
    assert client.worker.step() and client.store.document(2)["state"] == "ready"
    assert client.worker.step()
    cafe = client.store.document(1)
    assert cafe["state"] == "ready" and cafe["again"] == 0 and cafe["fields"]["total"]["value"] == "25.25"
    assert 'id="second"' not in client.get("/documents/1").text and client.get("/status?doc=1").json()["looked"] is True
    assert not (client.store.dir(1) / "first.json").exists()


@pytest.mark.parametrize("act", ["approve", "save", "hold", "delete"])
def test_a_person_is_never_overwritten_by_the_second_look(client, ollama, act):
    ollama.replies = [CAFE]
    add(client, "cafe-photo.jpg")
    client.worker.step()
    form = {"seller": "MY OWN NAME", "action": act}

    def meanwhile(body):  # the person acts while the AI is looking
        if act in ("approve", "save"):
            client.post("/documents/1", data=form)
        else:
            client.post(f"/documents/1/{act}")
        return BETTER
    ollama.replies = [meanwhile, {"category": "", "items": []}]
    client.worker.step()
    doc = client.store.document(1)
    if act == "delete":
        assert doc is None
    else:
        assert doc["fields"]["total"]["proposed"] == "25.52" and doc["fields"]["total"]["status"] != "Verified" and doc["again"] == 0
        assert doc["fields"]["seller"]["value"] == (CAFE["seller"] if act == "hold" else "MY OWN NAME")
        assert doc["state"] == ("approved" if act == "approve" else "review")


def test_an_old_page_cannot_save_over_newer_answers(client, ollama):
    ollama.replies = [CAFE, BETTER]
    add(client, "cafe-photo.jpg")
    client.worker.step()
    with client.store.connect() as c:
        c.execute("UPDATE documents SET read_at='2026-01-01T00:00:00'")
    client.worker.step()
    client.post("/documents/1", data={"total": "25.52", "action": "approve", "read_at": "2026-01-01T00:00:00"})
    doc = client.store.document(1)
    assert doc["state"] == "ready" and doc["fields"]["total"]["value"] == "25.25" and not doc["corrections"]


def test_a_failed_second_look_keeps_the_first_answers(client, ollama):
    ollama.replies = [CAFE, "nothing useful", "nothing useful"]
    add(client, "cafe-photo.jpg")
    assert client.worker.step() and client.worker.step()
    doc = client.store.document(1)
    assert doc["again"] == 0 and doc["state"] == "review" and doc["fields"]["seller"]["value"] == CAFE["seller"]


def test_a_bad_file_read_ahead_does_not_stop_the_others(client, ollama):
    ollama.replies = [RECEIPT]
    add(client, "receipt.png", "malay-grocery.png")
    (client.store.dir(2) / "original").write_bytes(b"broken")
    assert client.worker.step() and client.worker.step()
    assert client.store.document(1)["state"] == "ready" and client.store.document(2)["state"] == "failed"


def test_short_answers(settings, ollama):
    assert page_question() == (PAGE_PROMPT, PAGE_SCHEMA)
    assert split_item("KOPI | O | 2 | 1.50 | 3.00") == {"description": "KOPI | O", "quantity": "2", "unit_price": "1.50", "amount": "3.00"}
    assert split_item("ROTI") == {"description": "ROTI", "quantity": "", "unit_price": "", "amount": ""}
    settings.short_answers = settings.short_second_look = True
    short = CAFE | {"items": ["NASI LEMAK AYAM | 2 | 8.50 | 17.00", "TEH TARIK | 2 | 2.50 | 5.00", "ROTI CANAI | 1 | 1.80 | 1.80"]}
    ollama.replies = [short, {"total": 25.25}]
    r = read_document("a.jpg", PHOTO.read_bytes(), settings, LocalAI(settings))
    assert [i["amount"] for i in r["items"]] == ["17.00", "5.00", "1.80"] and all(i["status"] == "Verified" for i in r["items"])
    assert r["fields"]["total"]["value"] == "25.25" and r["fields"]["seller"]["status"] == "Verified"
    assert list(ollama.requests[1]["format"]["properties"]) == ["total"]  # only what was in doubt
    asked = ollama.requests[1]["messages"][1]["content"]
    assert "total: the final amount" in asked and "seller:" not in asked and "items:" not in asked


def test_early_answers_are_shown_while_the_ai_writes(client, ollama):
    ollama.replies = [RECEIPT, CAFE]
    add(client, "receipt.png", "cafe-photo.jpg")
    assert client.get("/status").json()["first"] == {} and 'id="early"' in client.get("/documents/2").text
    seen, written = [], client.worker._written
    client.worker._written = lambda *a: (written(*a), seen.append(client.get("/status").json()["first"]["1"]))
    assert client.worker.step()
    assert seen[0] == "" or "MYR" in seen[0]
    assert any(x.startswith("KEDAI RUNCIT CONTOH SDN BHD") and "1 item so far" in x for x in seen)
    assert seen[-1].startswith("KEDAI RUNCIT CONTOH SDN BHD · 14/11/2026 · MYR 27.35 · ")
    client.worker._next[1].result()
    first = client.get("/status").json()["first"]
    assert client.get("/documents/1/preview.jpg").headers["content-type"] == "image/jpeg" and client.get("/documents/77/preview.jpg").status_code == 404
    assert "1" not in first and first["2"]  # the answers of 1 are ready, the text of 2 was read ahead
    assert not client.store.document(2)["fields"]  # it is only shown, never stored


def test_the_ai_starts_before_the_text_is_read(client, ollama, monkeypatch):
    """Both readers work at once, and the answers are the same as one after the other."""
    order, real = [], ocr.read_page
    begun = threading.Event()

    def slow(image):
        begun.wait(5)  # goes on only when the AI has been asked
        order.append("text")
        return real(image)
    monkeypatch.setattr("hesb_lens.pipeline.ocr.read_page", slow)
    ollama.replies = [lambda body: (order.append("ai"), begun.set(), RECEIPT)[2]]
    add(client, "receipt.png")
    assert client.worker.step() and order == ["ai", "text"]
    doc = client.store.document(1)
    alone = read_document("receipt.png", (SAMPLES / "receipt.png").read_bytes(), client.worker.settings, client.worker.ai)
    assert {k: (f["value"], f["status"]) for k, f in doc["fields"].items()} == {k: (f["value"], f["status"]) for k, f in alone["fields"].items()}
    assert len(ollama.requests) == 2 and ollama.requests[0]["stream"] and not ollama.requests[1]["stream"]


def test_a_turned_page_is_shown_to_the_ai_again(client, ollama):
    data = io.BytesIO()
    Image.open(SAMPLES / "receipt.png").convert("RGB").rotate(180).save(data, "PNG")
    ollama.replies = [CAFE, RECEIPT]  # what it said about the upside-down picture must not count
    client.post("/upload", files={"files": ("turned.png", data.getvalue())})
    assert client.worker.step() and len(ollama.requests) == 2
    assert client.store.document(1)["fields"]["seller"]["value"] == RECEIPT["seller"]
    assert len(client.store.document(1)["reading"]["ai_calls"]) == 1


def test_a_file_that_cannot_be_opened_or_an_ai_that_stops(client, ollama):
    client.post("/upload", files={"files": ("bad.pdf", b"%PDF-1.4 broken")})
    ollama.replies = [500]
    add(client, "receipt.png")
    while client.worker.step():
        pass
    states = {d["name"]: d["state"] for d in client.store.documents()[0]}
    assert states["receipt.png"] == "review" and states.get("bad.pdf", "failed") == "failed" and not client.worker.first_views


def test_unfinished_answers():
    whole = json.dumps(RECEIPT | {"total": 27.35}, indent=2)
    assert written_so_far("") == {} and written_so_far(whole[:60]) == {}
    assert written_so_far(whole)["seller"] == RECEIPT["seller"] and written_so_far(whole)["total"] == "27.35"
    assert "total" not in written_so_far('{"items": [], "subtotal": 9.5, "total": 2')


def test_the_ai_is_tried_out_before_the_first_receipt(client, ollama):
    w, ollama.replies = client.worker, [RECEIPT]
    assert not client.get("/status").json()["starting"]
    w._prepare()
    first = ollama.requests[0]
    assert ollama.loads and first["messages"][1]["images"] and first["options"]["num_predict"] == 4
    assert first["options"]["num_ctx"] == w.settings.context_tokens
    w._prepare()
    assert len(ollama.requests) == 1  # once is enough
    w._loading = time.monotonic() - 5
    assert client.get("/status").json()["starting"]
    w.without_ai = True
    assert not client.get("/status").json()["starting"]


def test_a_waiting_receipt_goes_before_the_try_out(client, ollama):
    add(client, "receipt.png")
    client.worker._prepare()
    assert ollama.loads and not ollama.requests
