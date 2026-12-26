"""The shop sign and the registered company are often two names on one receipt. Both are kept."""
from conftest import SAMPLES, lines
from fake_ollama import RECEIPT
from fastapi.testclient import TestClient

from hesb_lens.strict import shop_sign
from hesb_lens.web.app import create_app

PAGE = lines("CONTOH STATIONERY SHOP", "NO. 3, JALAN SATU", "40170 SETIA ALAM", "Tel: 03-3362 4137", "TAX INVOICE", "Owned By :", "CONTOH SUPPLY SDN BHD")


def test_the_name_on_the_shop_sign():
    assert shop_sign(PAGE, "CONTOH SUPPLY SDN BHD") == "CONTOH STATIONERY SHOP"
    assert shop_sign(lines("CONTOHSTATIONERYSHOP", "NO. 3, JALAN SATU"), "MAJU SDN BHD") == "CONTOHSTATIONERYSHOP"
    assert shop_sign(PAGE, "CONTOH STATIONERY SHOP") == "" and shop_sign(PAGE, "") == ""
    assert shop_sign(lines("PETRONAS", "PS Taman Contoh"), "MAJU ENTERPRISE") == "PETRONAS"


def test_other_lines_near_the_top_are_not_shop_names():
    for text in ("ali bin contoh", "MasterCard", "NU SENTRAL", "SOLARIS", "PS Taman Contoh 1", "9,9A,9g Jin Contoh", "SHOP NO 5", "CONTOH SHOPPING CENTRE",
                 "THANK YOU FOR SHOPPING", "STORE NO: 12", "SHOP LOT 7", "G4. TESCO CONTOH", "WELCOME TO OUR STORE"):
        assert shop_sign(lines(text, "MAJU SDN BHD"), "MAJU SDN BHD") == "", text


def reader(settings, ollama, monkeypatch, sign):
    monkeypatch.setattr("hesb_lens.db.shop_sign", lambda found, seller: sign)
    ollama.replies = [RECEIPT, {"category": "Groceries", "items": []}]
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.post("/upload", files={"files": ("receipt.png", (SAMPLES / "receipt.png").read_bytes())})
    while app.state.worker.step():
        pass
    return c, app.state.store


def test_both_names_are_shown_and_a_person_can_change_the_shop(settings, ollama, monkeypatch):
    c, store = reader(settings, ollama, monkeypatch, "KEDAI CONTOH JAYA")
    doc = store.document(1)
    assert doc["shop"] == "KEDAI CONTOH JAYA" and doc["fields"]["seller"]["value"] == RECEIPT["seller"]
    page = c.get("/documents/1").text
    assert "<h1>KEDAI CONTOH JAYA</h1>" in page and f"Issued by {RECEIPT['seller']}" in page
    assert store.documents(text="contoh jaya")[1] == 1 and "KEDAI CONTOH JAYA" in c.get("/documents").text
    values = {k: f["value"] for k, f in doc["fields"].items()}
    store.save_person(1, values, [dict(i, id=str(i["id"])) for i in doc["items"]], doc["doc_type"], "MYR", doc["category"], False, True, shop="")
    store.explain_again(1)
    while c.app.state.worker.step():
        pass
    assert store.document(1)["shop"] == ""  # reading does not bring back what a person removed
    assert store.document(1)["corrections"][0]["what"] == "Shop name"
