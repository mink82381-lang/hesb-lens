"""The whole way: upload, read, review, approve, Excel. The AI is a pretend one."""
import io
import json

import pytest
from conftest import ROOT, SAMPLES
from fake_ollama import BILL, BILL_DETAILS, CAFE, RECEIPT
from fastapi.testclient import TestClient
from openpyxl import load_workbook

from hesb_lens.web.app import create_app


@pytest.fixture
def client(settings):
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.store, c.worker = app.state.store, app.state.worker
    return c


def add(client, name="receipt.png"):
    return client.post("/upload", files={"files": (name, (SAMPLES / name).read_bytes())}).json()


def form(client, doc_id, **changes):
    d = client.store.document(doc_id)
    data = {k: f["value"] for k, f in d["fields"].items()} | {"doc_type": d["doc_type"], "currency": d["currency"], "category": d["category"], "action": "approve"}
    for k in ("id", "description", "english", "group", "quantity", "unit_price", "amount"):
        data[f"item_{k}"] = [str(i["grp" if k == "group" else k]) for i in d["items"]]
    return client.post(f"/documents/{doc_id}", data=data | changes, follow_redirects=False)


def test_zip_to_excel(client, ollama):
    ollama.replies = [RECEIPT, CAFE, BILL, BILL_DETAILS, CAFE]  # the doubtful one is read twice, after the others
    r = client.post("/upload", files={"files": ("samples.zip", (SAMPLES / "samples.zip").read_bytes())}).json()
    assert r == {"added": 3, "skipped": []}
    assert [client.worker.step() for _ in range(3)] == [True, True, True] and not client.store.next_queued()
    assert client.store.second_waiting() == 1 and client.worker.step() and not client.store.second_waiting()
    good, cafe, bill = (client.store.document(i) for i in (1, 2, 3))
    assert good["state"] == "ready" and all(i["status"] == "Verified" for i in good["items"]), good
    assert cafe["state"] == "review" and cafe["fields"]["total"]["status"] == "Needs review" and cafe["fields"]["total"]["value"] == "25.25" and "25.52" in cafe["fields"]["total"]["reason"]
    assert [k for k, f in cafe["fields"].items() if f["status"] != "Verified"] == ["total"]
    assert bill["fields"]["total"]["status"] == "Verified" and bill["fields"]["usage_kwh"]["value"] == "312"
    assert bill["state"] == "ready", bill["fields"]

    for url in ("/", "/documents", "/documents?state=review&q=selera", "/documents/1", "/documents/2", "/documents/3", "/reports"):
        assert client.get(url).status_code == 200, url
    assert client.get("/documents/1/page/0.jpg").headers["content-type"] == "image/jpeg"

    assert form(client, 2, number="20872", category="Food and drinks").status_code == 303
    client.post("/documents/approve-ready")
    assert client.store.counts()["approved"] == 3
    fixed = client.store.document(2)
    assert fixed["fields"]["total"] | {} and fixed["fields"]["total"]["status"] == "Confirmed" and fixed["fields"]["total"]["proposed"] == "25.52"
    assert ("Document number", "20871", "20872") in [(x["what"], x["before"], x["after"]) for x in fixed["corrections"]]

    book = load_workbook(io.BytesIO(client.get("/export.xlsx").content))
    assert book.sheetnames == ["Summary", "Documents", "Items", "Utility bills", "Energy by month", "Energy by bill", "Corrections", "History"]
    rows = list(book["Documents"].values)
    assert [r[rows[0].index("Total")] for r in rows[1:]] == [27.35, 25.25, 187.85]
    assert book["Items"].max_row == 8


def test_real_qwen_reply(client, ollama):
    """The exact reply of qwen3.5:4b on Ollama 0.40.25, with JSON inside the text answers and the rounding given as tax."""
    ollama.replies = [(ROOT / "tests" / "real_reply_qwen35_4b.json").read_text()]
    add(client), client.worker.step()
    d = client.store.document(1)
    assert (d["fields"]["total"]["value"], d["fields"]["subtotal"]["value"]) == ("27.35", "27.37")
    assert d["fields"]["tax"]["value"] == "" and "rounding" in d["fields"]["tax"]["reason"] and d["fields"]["tax"]["proposed"] == "-0.02"
    assert [(i["quantity"], i["unit_price"], i["amount"]) for i in d["items"]] == [
        ("2", "6.50", "13.00"), ("1", "7.90", "7.90"), ("1", "4.20", "4.20"), ("1", "2.27", "2.27")]
    assert all(i["status"] == "Verified" for i in d["items"]) and d["state"] == "ready"


def test_saving_without_changes_changes_nothing(client, ollama):
    ollama.replies = [RECEIPT]
    add(client), client.worker.step()
    before = client.store.document(1)
    # The page shows dates as day/month/year, and sends them back that way.
    form(client, 1, date="14/11/2026", action="save")
    after = client.store.document(1)
    assert after["fields"] == before["fields"] and after["state"] == "ready" and not after["corrections"]


def test_same_file_twice_and_possible_duplicate(client, ollama):
    ollama.replies = [RECEIPT]
    assert add(client)["added"] == 1 and add(client)["added"] == 0
    client.post("/upload", files={"files": ("again.png", (SAMPLES / "receipt.png").read_bytes() + b"\0")})
    while client.worker.step():
        pass
    assert "Possible duplicate" in client.get("/documents/2").text


def test_seller_memory(client, ollama):
    ollama.replies = [RECEIPT]
    add(client), client.worker.step()
    form(client, 1, seller="Kedai Runcit Contoh", category="Groceries")
    client.post("/upload", files={"files": ("b.png", (SAMPLES / "receipt.png").read_bytes() + b"\0")}), client.worker.step()
    d = client.store.document(2)
    assert d["fields"]["seller"]["value"] == "Kedai Runcit Contoh" and d["category"] == "Groceries"
    form(client, 2, seller="Totally Different Trading")  # a wrong line was read: must not be learned
    assert client.store.alias(RECEIPT["seller"]) == "Kedai Runcit Contoh"


def test_waits_for_ollama_instead_of_guessing(client, ollama, settings):
    ollama.models = []
    add(client)
    assert client.worker.step() is False and client.store.counts()["queued"] == 1
    client.post("/ai", data={"use": "off"})
    assert client.worker.step() is True
    d = client.store.document(1)
    assert d["state"] == "review" and not d["used_ai"] and not any(f["status"] == "Verified" for f in d["fields"].values())


def test_ai_failure_falls_back_and_model_loss_requeues(client, ollama):
    ollama.replies = ["nonsense"]
    add(client), client.worker.step()
    d = client.store.document(1)
    assert d["state"] == "review" and d["fields"]["total"]["value"] == "27.35" and any("not valid JSON" in n for n in d["notes"])
    ollama.replies = [404]
    client.post("/documents/1/read-again")
    client.worker.step()
    assert client.store.counts()["queued"] == 1


def test_restart_continues_unfinished_reading(client, settings):
    add(client)
    client.store.next_queued()
    assert create_app(settings, start_worker=False).state.store.counts()["queued"] == 1


def test_dangerous_text_is_harmless(client, ollama):
    bad = {**RECEIPT, "seller": '=HYPERLINK("http://x","y")<script>alert(1)</script>', "items": [{"description": "=1+1", "quantity": "1", "unit_price": "", "amount": "2.27"}]}
    ollama.replies = [bad]
    add(client), client.worker.step()
    for url in ("/", "/documents", "/documents/1"):
        assert "<script>alert" not in client.get(url).text
    book = load_workbook(io.BytesIO(client.get("/export.xlsx?all=1").content))
    assert not [c for ws in book for row in ws.iter_rows() for c in row if c.data_type == "f"]


def test_other_websites_are_blocked(client):
    add(client)
    assert client.post("/documents/1/delete", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/documents/1/delete", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.get("/", headers={"Host": "evil.example"}).status_code == 400
    assert client.store.document(1)
    client.post("/documents/1/delete")
    assert client.store.document(1) is None and client.get("/documents/1").status_code == 404 and not client.store.dir(1).exists()


def test_questions(client, ollama):
    ollama.replies = [RECEIPT]
    add(client), client.worker.step()
    ollama.replies = [{"printed": True, "answer": "50.00", "quote": "CASH 50.00"}]
    r = client.post("/documents/1/ask", data={"question": "How much cash?"}).json()
    assert r["supported"] and client.store.document(1)["reading"]["lines"][r["lines"][0]]["text"] == "CASH 50.00"
    ollama.replies = [{"printed": True, "answer": "Ahmad", "quote": "CASHIER AHMAD"}]
    assert client.post("/documents/1/ask", data={"question": "Who?"}).json()["supported"] is False
    ollama.replies = [{"printed": False, "answer": "", "quote": ""}]
    assert client.post("/documents/1/ask", data={"question": "Table?"}).json()["found"] is False


def test_item_scores():
    from hesb_lens.evaluate import match_items, summarise_items
    item = lambda d, q, a, s="Verified": {"description": d, "quantity": q, "unit_price": "", "amount": a, "status": s}
    truth = [item("O.C. WHITE", "3", "6.39"), item("WHOLEMEAL", "-1", "-2.78"), item("KOPI (B)", "1", "2.20"), item("TEH", "", "1.80")]
    got = [item("OC WHITE", "3", "6.39"), item("WHOLEMEAL", "1", "2.78"), item("DISCOUNT", "", "0.50", "Needs review"), item("KOPI(B)", "1", "2.20")]
    s = summarise_items(match_items(truth, got))
    assert (s["printed_items"], s["right"], s["wrong_amount"], s["missed"], s["extra"]) == (4, 2, 1, 1, 1)
    assert (s["quantity_right"], s["quantity_checked"], s["verified_but_wrong"]) == (2, 3, 1)


def test_evaluation_and_final_lock(tmp_path, ollama, settings, monkeypatch, capsys):
    from hesb_lens import evaluate
    monkeypatch.setattr(evaluate, "ROOT", tmp_path)
    monkeypatch.setattr(evaluate, "load", lambda: settings.model_copy())
    images, labels = tmp_path / "img", tmp_path / "key"
    images.mkdir(), labels.mkdir()
    (images / "a.png").write_bytes((SAMPLES / "receipt.png").read_bytes())
    (labels / "a.json").write_text(json.dumps({"company": "KEDAI RUNCIT CONTOH SDN BHD", "date": "14/11/2026", "address": "", "total": "27.35"}))
    ollama.replies = [RECEIPT]
    assert evaluate.main([str(images), str(labels), "--final"]) == 0
    calls = len(ollama.requests)
    assert evaluate.main([str(images), str(labels), "--final"]) == 0 and len(ollama.requests) == calls  # finished work is kept
    settings.max_answer_tokens = 99
    assert evaluate.main([str(images), str(labels), "--final"]) == 1 and "blocked" in capsys.readouterr().out


def test_start_notices_an_older_version_that_is_still_open(client, monkeypatch):
    import httpx
    from hesb_lens import __main__ as start
    from hesb_lens import __version__
    assert client.get("/status").json()["version"] == __version__
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={"counts": {}}))
    assert start.running("http://127.0.0.1:1") == {"version": "", "folder": ""}
    assert "older" in start.other_problem({"version": "", "folder": ""}) and "Another program" in start.other_problem({})


def test_start_tells_two_copies_apart(client):
    """Two copies have different bills, so one must not open the other."""
    from hesb_lens import __main__ as start
    here = client.get("/status").json()
    assert start.other_problem(here) == ""
    assert "older" in start.other_problem(here | {"version": "7.27.1"})
    text = start.other_problem(here | {"folder": "D:\\Other"})
    assert "Another copy" in text and "D:\\Other" in text and here["folder"] in text


def test_a_second_click_brings_the_window_to_the_front(client):
    seen = []
    assert client.post("/window").json() == {"shown": False, "closing": False}  # open in the browser: there is no window
    client.app.state.show = lambda: seen.append(1)
    assert client.post("/window").json() == {"shown": True, "closing": False} and seen == [1]
    assert client.post("/window", headers={"Origin": "http://example.com"}).status_code == 403 and seen == [1]
    client.app.state.closing = True  # the window is gone, HESB Lens is still tidying up
    assert client.post("/window").json() == {"shown": False, "closing": True} and seen == [1]


def test_the_server_beside_the_window_starts_and_stops(settings):
    import httpx
    import socket
    from hesb_lens.__main__ import Server, running, taken
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        settings.port = s.getsockname()[1]
    server = Server(settings)
    server.start()
    assert server.ready() and running(f"http://127.0.0.1:{settings.port}")["folder"]
    assert httpx.get(f"http://127.0.0.1:{settings.port}/", trust_env=False).status_code == 200
    server.stop()
    assert not server.is_alive() and not taken(settings.port) and not server.problem


def test_a_start_that_fails_says_why(settings):
    from hesb_lens.__main__ import Server
    settings.data_dir.parent.mkdir(exist_ok=True)
    settings.data_dir.write_text("a file where the folder should be")
    server = Server(settings)
    server.start()
    assert not server.ready() and server.problem


def test_only_pages_of_hesb_lens_open_in_its_window():
    from hesb_lens.window import same_site
    home = "http://127.0.0.1:8765"
    assert same_site(home + "/documents/1/page/0.jpg", home) and not same_site("http://127.0.0.1:87650/", home) and not same_site("https://example.com/", home)


def test_a_file_uploaded_twice_leads_to_its_document(client, ollama):
    ollama.replies = [RECEIPT]
    send = lambda: client.post("/upload", files={"files": ("clinic.png", next(SAMPLES.glob("*.png")).read_bytes())}).json()
    assert send()["added"] == 1
    again = send()
    assert again["added"] == 0 and again["skipped"][0]["id"] == 1 and "Read again" in again["skipped"][0]["reason"]
