"""Handwritten Malay short forms. The AI is a pretend one that makes the mistake the real one made."""
from conftest import SAMPLES, lines
from test_app import add, client, form  # noqa: F401  (client is a fixture)

from hesb_lens.ai import LocalAI
from hesb_lens.db import Store
from hesb_lens.short_forms import in_front, in_full, laundry, listed, trades
from hesb_lens.understand import doubt, explain, summary
from test_understand import ENGLISH, MALAY

PAGE = lines("CONTOH JAYA", "MENYEDIAKAN PERKHIDMATAN DOBI KEK & BISKUT", "Perkara Kuantiti Basuh Gosok Kadar Jumlah",
             "Baju kurung / Baju Melayu", "Basuh dan kering 2 psg 6.kurnng", "Jumlah 36.8")
FLOUR = {"category": "Food and drinks", "items": [{"number": 1, "english": "2 packs of Baking Flour (Kurung)", "group": "Food"}]}


def test_short_forms_are_written_out():
    full = in_full("- 2 psg b.kurung")
    assert (full.count, full.unit, full.text, full.changed) == ("2", "sets", "BAJU KURUNG", True)
    assert in_full("NASI GRG AYM").text == "NASI GORENG AYAM" and in_full("Upah psg kipas").text == "UPAH PASANG KIPAS"
    for same in ("BERAS WANGI 5KG", "COCA-COLA 1.5L", "PAIP PVC 20MM", "V-POWER 97", "KERTAS A4 80GSM", "PETROL RON95"):
        assert not in_full(same).changed and in_full(same).text == same


def test_a_name_that_is_known_in_full_needs_no_ai():
    assert listed("- 2 psg b.kurung") == "2 sets of baju kurung (traditional women's dress)"
    assert listed("1 psg ksut") == "1 pair of shoes" and listed("2bks nsi lmk") == "2 packs of coconut rice with sambal"
    assert listed("BERAS WANGI 5KG") == "Fragrant rice 5KG" and listed("ikan bakar 2 ekor") == "2 whole grilled fish"
    assert listed("1 slr pjg") == "1 x long trousers" and listed("teh ais krg manis bungkus") == "Iced milk tea, less sweet, takeaway"
    assert listed("2 psg xbrg") == "" and listed("") == "" and listed("2 psg") == ""


def test_the_page_around_an_item():
    assert in_front("- 2 psg b.kurung", PAGE) == "Basuh dan kering" and laundry("Basuh dan  Kering") == "wash and dry"
    assert trades(PAGE) == ["laundry", "cakes", "biscuits"]
    assert in_front("TEH TARIK", lines("1 TEH TARIK 2.50", "TEH TARIK 2.50")) == "" and laundry("SABUN BASUH") == ""


def test_the_laundry_receipt(settings, ollama):
    ollama.replies = [FLOUR]
    found = explain(LocalAI(settings), "invoice", "Contoh Jaya Enterprise", ["- 2 psg b.kurung"], ["- 2 psg b.kurung"], PAGE)
    assert found.items == {"- 2 psg b.kurung": ("Wash and dry: 2 sets of baju kurung (traditional women's dress)", "Services and fees")}
    assert found.category == "Other"
    asked = ollama.requests[-1]["messages"][1]["content"]
    assert 'written in full: 2 sets BAJU KURUNG; on the row "Basuh dan kering"' in asked and "laundry, cakes, biscuits" in asked


def test_an_unknown_short_form_gets_no_invented_name(settings, ollama):
    ollama.replies = [FLOUR]
    found = explain(LocalAI(settings), "receipt", "", ["2 psg xbrg"], ["2 psg xbrg"])
    assert found.items["2 psg xbrg"][0] == "" and "XBRG" in found.doubts["2 psg xbrg"]
    clear = explain(LocalAI(settings), "receipt", "", ["2 psg xbrg"])  # also when it is printed clearly
    assert clear.items == found.items and clear.doubts == found.doubts


def test_a_meaning_in_doubt_is_marked():
    assert "GULA usually means sugar" in doubt("GULA HALUS 1KG", "Smooth flour 1kg", "Food", False)
    assert doubt("GULA HALUS 1KG", "Fine sugar 1kg", "Food", False) == "" and doubt("LAKSA JOHOR", "Johor laksa", "Food", False) == ""
    assert "XBRG" in doubt("2 psg xbrg", "", "Food", True) and doubt("KFC BUCKET", "", "Food", False) == ""
    assert doubt("cadar 2 pcs", "2 pcs bed sheet", "Household", True) == "" and not in_full("BISKUT 10 PKT").short and in_full("2 bks teh").short
    assert "laundry" in doubt("Comforter king", "", "Food", True, ["laundry"]) and doubt("Comforter king", "", "Food", True, ["laundry", "cakes"]) == ""
    assert doubt("- 2 psg b.kurung", "2 sets of baju kurung", "Clothing", True) == ""


def test_lemak_is_coconut_milk_and_never_lard():
    assert listed("LEMAK KOBIS BESAR") == "Cabbage in coconut milk, large" and listed("ACAR TIMUN BESAR") == "Pickled cucumber, large"
    assert "Lard" in doubt("LEMAK KETAM", "Crab with lard", "Food", False) and doubt("BACON 200G", "Smoked bacon 200g", "Food", False) == ""
    assert doubt("LEMAK KETAM", "Crab in coconut milk", "Food", False) == "" and doubt("jahit tepi kain", "Hemming", "Clothing", True) == ""


def test_a_doubtful_meaning_waits_for_a_person(client, ollama):  # noqa: F811
    ollama.replies = [MALAY, {**ENGLISH, "items": [ENGLISH["items"][0], ENGLISH["items"][1], {"number": 3, "english": "Potato, grade A", "group": "Food"}, *ENGLISH["items"][3:]]}]
    add(client, "malay-grocery.png")
    client.worker.step()
    assert client.store.document(1)["state"] == "ready"
    client.worker.step()
    d = client.store.document(1)
    assert d["state"] == "review" and "TELUR" in d["items"][2]["doubt"] and [bool(i["doubt"]) for i in d["items"]].count(True) == 1
    assert "Potato" not in summary(d) and "TELUR AYAM GRED A" in summary(d)
    page = client.get("/documents/1").text
    assert "Check the meaning. TELUR" in page
    client.post("/documents/approve-ready")
    assert client.store.document(1)["state"] == "review"
    form(client, 1, action="save")
    assert client.store.document(1)["state"] == "review"  # saving without looking at it changes nothing
    form(client, 1, item_english=["", "", "Eggs, grade A", "", "", ""], action="save")
    d = client.store.document(1)
    assert d["state"] == "ready" and d["items"][2]["doubt"] == ""


def test_ordinary_names_are_asked_as_before(settings, ollama):
    ollama.replies = [{"category": "Food and drinks", "items": [{"number": 1, "english": "Milk", "group": "Drinks"}]}]
    found = explain(LocalAI(settings), "receipt", "KEDAI", ["SUSU KOTAK"], [], PAGE[2:])
    assert found.category == "Food and drinks" and "1. SUSU KOTAK\n" in ollama.requests[-1]["messages"][1]["content"]


def test_the_page_text_reaches_the_explaining_step(client):  # noqa: F811
    add(client, "malay-grocery.png")
    client.worker.step()
    store: Store = client.store
    assert any("BERAS" in line["text"] for line in store.next_unexplained()["lines"]) and SAMPLES.exists()
