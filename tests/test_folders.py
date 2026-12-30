"""Folders: each has its own receipts, overview, reports and Excel file."""
import base64
import io
import sqlite3

import pytest
from conftest import SAMPLES
from fake_ollama import CAFE, RECEIPT
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from PIL import Image

from hesb_lens.db import Store
from hesb_lens.web.app import create_app


@pytest.fixture
def client(settings):
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.store, c.worker, c.phone = app.state.store, app.state.worker, app.state.phone
    return c


def add(client, name, folder=0):
    return client.post("/upload", files={"files": (name, (SAMPLES / name).read_bytes())}, data={"folder": folder}).json()


def by_picture(body):
    """The answer for the picture that was sent, as a real AI gives it, also when a slow computer asks twice."""
    pictures = [p for m in body.get("messages", []) for p in m.get("images", [])]
    if not pictures:
        return RECEIPT
    picture = Image.open(io.BytesIO(base64.b64decode(pictures[0])))
    shape = lambda im: im.width / im.height
    return min((RECEIPT, "receipt.png"), (CAFE, "cafe-photo.jpg"), key=lambda x: abs(shape(Image.open(SAMPLES / x[1])) - shape(picture)))[0]


@pytest.fixture
def two(client, ollama):
    """receipt.png in "Meals" and cafe-photo.jpg in "Bills", both read."""
    assert str(client.post("/folders", data={"name": "  Staff   meals "}).url).endswith("/upload")
    client.post("/folders", data={"name": "Bills"})
    client.bills, client.meals = (f["id"] for f in client.store.folders())
    ollama.replies = [by_picture]
    add(client, "receipt.png", client.meals), add(client, "cafe-photo.jpg", client.bills)
    while client.worker.step():
        pass
    return client


def test_each_folder_shows_only_its_own_receipts(two):
    assert [(f["name"], f["documents"]) for f in two.store.folders()] == [("Bills", 1), ("Staff meals", 1)]
    two.get(f"/folders/{two.meals}/open")
    pages = {url: two.get(url).text for url in ("/", "/overview", "/documents", "/upload", "/reports?x=1")}
    for url in ("/overview", "/documents", "/upload"):
        assert RECEIPT["seller"] in pages[url] and CAFE["seller"] not in pages[url], url
    assert "Staff meals" in pages["/overview"]
    two.get("/folders/all/open")
    everything = two.get("/documents").text
    assert RECEIPT["seller"] in everything and CAFE["seller"] in everything and "<th>Folder</th>" in everything
    assert two.get("/folders/0/open").status_code == 200 and "No documents here" in two.get("/documents").text


def test_approving_all_ready_receipts_stays_in_the_open_folder(two):
    with two.store.connect() as c:
        c.execute("UPDATE documents SET state='ready'")
    two.get(f"/folders/{two.meals}/open")
    two.post("/documents/approve-ready")
    assert (two.store.document(1)["state"], two.store.document(2)["state"]) == ("approved", "ready")
    two.get("/folders/all/open")
    two.post("/documents/approve-ready")
    assert two.store.document(2)["state"] == "approved"


def test_the_next_receipt_comes_from_the_same_folder(two):
    assert two.store.neighbour(1) == 2 and two.store.neighbour(1, two.meals) is None and two.store.neighbour(1, two.bills) == 2


def test_reports_and_excel_follow_the_folder_and_power_bi_gets_everything(two):
    with two.store.connect() as c:
        c.execute("UPDATE documents SET state='ready'")
    two.get("/folders/all/open"), two.post("/documents/approve-ready")
    two.get(f"/folders/{two.bills}/open")
    assert RECEIPT["seller"] not in two.get("/report").text and "Folder: Bills" in two.get("/report").text
    answer = two.get("/export.xlsx")
    assert "HESB-Lens-Bills-approved.xlsx" in answer.headers["content-disposition"]
    rows = lambda data, sheet="Documents": [dict(zip(v[0], x)) for v in [list(load_workbook(io.BytesIO(data))[sheet].values)] for x in v[1:]]
    assert [(r["ID"], r["Folder"]) for r in rows(answer.content)] == [(2, "Bills")]
    book = two.get("/power-bi.xlsx").content
    assert [(r["ID"], r["Folder"]) for r in rows(book)] == [(1, "Staff meals"), (2, "Bills")]
    assert {r["Folder"] for r in rows(book, "Items")} == {"Staff meals", "Bills"}
    opened = load_workbook(io.BytesIO(book))
    assert list(opened["Documents"].tables) == ["DocumentsTable"] and opened["Documents"].tables["DocumentsTable"].ref == opened["Documents"].dimensions
    assert "By folder" in [r[0] for r in opened["Summary"].values]


def test_an_empty_excel_file_has_no_table(client):
    assert not load_workbook(io.BytesIO(client.get("/power-bi.xlsx").content))["Documents"].tables


def test_moving_renaming_and_deleting_never_lose_a_receipt(two):
    two.post("/documents/move", data={"doc": [1, 2], "folder": two.bills, "back": "review"})
    assert [two.store.document(n)["folder"] for n in (1, 2)] == ["Bills", "Bills"]
    two.post("/documents/move", data={"doc": [1], "folder": 999})
    assert two.store.document(1)["folder"] == "Bills"  # that folder does not exist
    two.post(f"/folders/{two.bills}/rename", data={"name": "Electricity"})
    assert "already a folder called" in two.post(f"/folders/{two.bills}/rename", data={"name": "staff MEALS"}).text
    assert "Type a name" in two.post("/folders", data={"name": "  "}).text and "Choose another" in two.post("/folders", data={"name": "All folders"}).text
    two.get(f"/folders/{two.bills}/open")
    two.post(f"/folders/{two.bills}/delete")
    assert two.store.counts()["review"] + two.store.counts()["ready"] == 2 and two.store.document(1)["folder"] == ""
    assert CAFE["seller"] in two.get("/documents").text  # the open folder is gone, so everything is shown
    assert two.store.save_folder("New")[0] not in (two.bills, two.meals)  # a number is never used again


def test_the_same_file_says_where_it_already_is(two):
    assert "in the folder Staff meals" in add(two, "receipt.png", two.bills)["skipped"][0]["reason"]


def test_a_folder_name_is_only_text(client):
    client.post("/folders", data={"name": "<script>alert(1)</script>"})
    assert "<script>alert" not in client.get("/folders").text and "&lt;script&gt;" in client.get("/folders").text
    client.post("/folders", data={"name": "财务"})
    client.get(f"/folders/{next(f['id'] for f in client.store.folders() if f['name'] == '财务')}/open")
    assert client.get("/export.xlsx").status_code == 200


def test_photos_from_the_phone_go_into_the_chosen_folder(client, monkeypatch):
    client.post("/folders", data={"name": "Meals"})
    folder = client.store.folders()[0]["id"]
    monkeypatch.setattr(client.phone, "open", lambda address: "")
    client.post("/phone", data={"address": "", "folder": folder})
    client.phone.take("Phone 1.jpg", (SAMPLES / "cafe-photo.jpg").read_bytes())
    assert client.store.document(1)["folder"] == "Meals"


def test_a_database_from_an_older_version_gets_folders(settings):
    Store(settings.data_dir).add("a.png", "x", b"1")
    path = settings.data_dir / "hesb-lens.db"
    with sqlite3.connect(path) as c:
        c.execute("DROP TABLE folders"), c.execute("ALTER TABLE documents DROP COLUMN folder_id")
    store = Store(settings.data_dir)
    assert store.folders() == [] and store.document(1)["folder_id"] == 0 and store.document(1)["folder"] == ""
