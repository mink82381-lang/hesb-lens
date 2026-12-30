"""Talking to Ollama, including the empty and broken replies seen in earlier versions."""
import pytest
from fake_ollama import RECEIPT
from PIL import Image

from hesb_lens.ai import AIFailed, AIUnavailable, LocalAI, _clean, parse_json

PAGE = Image.new("RGB", (100, 200), "white")
EMPTY = {**{k: "" for k in RECEIPT}, "doc_type": "receipt", "items": []}


def test_request_shape(ollama, settings):
    ollama.replies = [RECEIPT]
    out = LocalAI(settings).read_page(PAGE)
    assert out["total"] == "27.35" and len(out["items"]) == 4
    sent = ollama.requests[0]
    assert sent["think"] is False and sent["options"]["temperature"] == 0 and sent["format"]["type"] == "object"


def test_amounts_are_asked_for_as_numbers(ollama, settings):
    """As text, the real model left 34 of 50 totals blank."""
    ollama.replies = ['{"doc_type": "receipt", "seller": "A SDN BHD", "address": "", "date": "", "number": "", "currency": "MYR", '
                      '"items": [{"description": "X", "quantity": 1, "unit_price": null, "amount": 1234.50}], "subtotal": null, "tax": null, "total": 1234.50}']
    out = LocalAI(settings).read_page(PAGE)
    assert out["total"] == "1234.50" and out["tax"] == "" and out["items"][0]["amount"] == "1234.50"
    shape = ollama.requests[0]["format"]["properties"]
    assert shape["total"]["type"] == shape["items"]["items"]["properties"]["amount"]["type"] == "number"


def test_blank_total_is_asked_for_again(ollama, settings):
    ollama.replies = [{**RECEIPT, "total": "", "subtotal": ""}, {"subtotal": 27.37, "tax": None, "total": 27.35}]
    out = LocalAI(settings).read_page(PAGE)
    assert (out["total"], out["subtotal"], out["seller"]) == ("27.35", "27.37", RECEIPT["seller"]) and len(ollama.requests) == 2
    ollama.replies = [{**RECEIPT, "total": 0}]
    assert LocalAI(settings).read_page(PAGE)["total"] == ""  # still unknown: never report 0


def test_empty_answer_is_asked_again_another_way(ollama, settings):
    ollama.replies = [EMPTY, "Here it is:\n```json\n" + __import__("json").dumps(RECEIPT) + "\n```"]
    ai = LocalAI(settings)
    assert ai.read_page(PAGE)["seller"] == RECEIPT["seller"]
    assert [c["way"] for c in ai.calls] == ["schema", "words"] and "format" not in ollama.requests[1]


@pytest.mark.parametrize("reply, words", [(EMPTY, "empty"), ("", "empty"), ("sorry, no", "not valid JSON")])
def test_two_bad_answers_are_reported(ollama, settings, reply, words):
    ollama.replies = [reply]
    with pytest.raises(AIFailed, match=words):
        LocalAI(settings).read_page(PAGE)


def test_strange_values_do_not_crash(ollama, settings):
    ollama.replies = [{"doc_type": "poem", "seller": None, "total": 12.5, "date": ["x"], "items": ["bad", {"description": "A", "amount": 3}]}]
    out = LocalAI(settings).read_page(PAGE)
    assert out["doc_type"] == "receipt" and out["total"] == "12.5" and out["date"] == ""
    assert out["items"] == [{"description": "A", "quantity": "", "unit_price": "", "amount": "3"}]


def test_missing_model_and_stopped_ollama(ollama, settings):
    ollama.models = []
    assert "ollama pull" in LocalAI(settings).status()["problem"]
    ollama.replies = [404]
    with pytest.raises(AIUnavailable):
        LocalAI(settings).read_page(PAGE)
    settings.ollama_url = "http://127.0.0.1:9"
    assert not LocalAI(settings).status()["ready"]
    with pytest.raises(AIUnavailable):
        LocalAI(settings).read_page(PAGE)


def test_wrapped_answers():
    assert _clean('{"total": 27.30}', "total") == "27.30"
    assert _clean({"value": "KR-1"}, "number") == "KR-1"
    assert _clean('{"a": 1, "total": "5.00"}', "total") == "5.00"
    assert _clean('{"total": ""}', "total") == "" and _clean('{"total": null}', "total") == ""
    assert _clean("{SPECIAL} SHOP", "seller") == "{SPECIAL} SHOP"


def test_parse_json():
    assert parse_json('<think>{"a": 1}</think>{"b": 2}') == {"b": 2}
    assert parse_json('{"cut": "off') is None


def test_loading_early_uses_the_same_memory_settings(settings, ollama):
    ollama.replies = [RECEIPT]
    ai = LocalAI(settings)
    ai.load()
    ai.read_page(PAGE)
    load, ask = ollama.loads[0], ollama.requests[0]
    # Another context size would make Ollama load the model a second time.
    assert load["options"]["num_ctx"] == ask["options"]["num_ctx"] and load["keep_alive"] == ask["keep_alive"] == "30m"
    assert load["model"] == ask["model"] and "prompt" not in load


def test_a_repaired_answer_shows_why_and_needs_review_unless_only_the_company_ending_changed(settings, ollama, monkeypatch):
    from conftest import lines
    from hesb_lens import ocr, pipeline
    page = lines("KEDAI CONTOH SUN BHD", "DATE 02/12/2026", "Subtotal 43.12", "SST (6%) 2.59", "SERVICE CHARGE (10%) 4.01", "Total 49.72")
    monkeypatch.setattr(ocr, "read_page", lambda image: (image, page))
    monkeypatch.setattr(pipeline.ingest, "pages", lambda *a: ([(PAGE, None)], 1))
    ollama.replies = [RECEIPT | {"seller": "KEDAI CONTOH SUN BHD", "tax": 6.60, "subtotal": 43.12, "total": 49.72, "items": []}]
    fields = pipeline.read_document("a.png", b"", settings, LocalAI(settings))["fields"]
    assert (fields["seller"]["value"], fields["seller"]["status"], fields["seller"]["proposed"]) == ("KEDAI CONTOH SDN BHD", "Verified", "KEDAI CONTOH SUN BHD")
    assert "SUN BHD" in fields["seller"]["reason"]
    assert (fields["tax"]["value"], fields["tax"]["status"]) == ("2.59", "Needs review") and "service charge" in fields["tax"]["reason"]
    assert fields["total"]["status"] == "Verified"


def test_a_second_look_replaces_only_what_the_page_does_not_prove(settings, ollama):
    from conftest import SAMPLES
    from fake_ollama import CAFE

    from hesb_lens.pipeline import read_document
    data = (SAMPLES / "cafe-photo.jpg").read_bytes()
    wrong = CAFE | {"items": CAFE["items"][:2]}  # total 25.52 instead of 25.25, and one item is missed
    ollama.replies = [wrong, CAFE | {"total": "25.25", "date": "04/12/2026"}]
    r = read_document("cafe.jpg", data, settings, LocalAI(settings))
    total, date = r["fields"]["total"], r["fields"]["date"]
    assert (total["value"], total["status"], total["proposed"]) == ("25.25", "Verified", "25.52") and "25.52" in total["reason"]
    assert (date["value"], date["status"]) == ("2026-12-03", "Verified") and len(r["items"]) == 3
    sizes = [len(q["messages"][1]["images"][0]) for q in ollama.requests]
    assert len(sizes) == 2 and sizes[0] != sizes[1]  # another size, otherwise the AI repeats itself


def test_two_different_proven_answers_go_to_a_person():
    from hesb_lens.pipeline import _best_of
    field = lambda value, status="Verified", score=95.0: {"value": value, "proposed": value, "status": status, "reason": "", "score": score}
    first = {"seller": field("SIAM VILLAGE"), "address": field("NO 1 JALAN A"), "date": field("", "Not found")}
    other = {"seller": field("SLAM VILLAGE"), "address": field("NO 1 JALAN B", score=99.0), "date": field("2018-03-21", "Needs review")}
    fields, items = _best_of(first, [], other, [])
    assert fields["seller"]["status"] == "Needs review" and "SLAM" in fields["seller"]["reason"]
    assert fields["address"]["value"] == "NO 1 JALAN B" and fields["date"]["value"] == "2018-03-21" and items == []


def test_a_total_line_from_the_ai_does_not_become_an_item(settings, ollama):
    from conftest import SAMPLES
    from fake_ollama import CAFE

    from hesb_lens.pipeline import read_document
    ollama.replies = [CAFE | {"total": "25.25", "items": [*CAFE["items"], {"description": "SUB TOTAL", "quantity": None, "unit_price": None, "amount": 23.80}]}]
    r = read_document("cafe.jpg", (SAMPLES / "cafe-photo.jpg").read_bytes(), settings, LocalAI(settings))
    assert [i["description"] for i in r["items"]] == ["NASI LEMAK AYAM", "TEH TARIK", "ROTI CANAI"]


def test_a_phone_number_is_not_part_of_the_address():
    from hesb_lens.pipeline import tidy_address
    assert tidy_address("NO 5, JALAN SERI, 81300 JOHOR BAHRU 07-5214921") == "NO 5, JALAN SERI, 81300 JOHOR BAHRU"
    assert tidy_address("LOT 2, 40300 SHAH ALAM, Tel: 03 5542 3228") == "LOT 2, 40300 SHAH ALAM"
    for whole in ("NO 12, 05-07 JALAN BESAR", "LOT 03-12, WISMA A, 50460 KUALA LUMPUR", "JALAN SS 15/4B, 47500"):
        assert tidy_address(whole) == whole


def field(value, status="Verified", reason=""):
    return {"value": value, "proposed": value, "status": status, "reason": reason, "score": None}


def test_items_without_tax_add_up_to_the_total_less_the_tax():
    from hesb_lens.pipeline import items_note
    items = [{"amount": "31.44"}, {"amount": "18.40"}]
    fields = {"subtotal": field("23.44"), "tax": field("1.58"), "total": field("51.42")}
    assert items_note(items, fields) == ""
    assert "51.42" in items_note(items[:1], fields)


def test_a_returned_item_gets_its_minus_sign_only_when_the_items_then_add_up():
    from hesb_lens.pipeline import _returned_items
    items = [{"amount": "2.13", "status": "Verified", "reason": ""}, {"amount": "31.72", "status": "Verified", "reason": ""}]
    good = _returned_items(items, {"total": field("29.59")}, {0})
    assert [i["amount"] for i in good] == ["-2.13", "31.72"] and good[0]["status"] == "Needs review"
    for total, minus in (("40.00", {0}), ("33.85", {0}), ("29.59", set())):
        assert _returned_items(items, {"total": field(total)}, minus) is items


def test_a_wrong_letter_in_the_second_look_does_not_replace_the_right_word():
    from hesb_lens.pipeline import _best_of
    first, other = {"address": field("LOT 2112 BDR PEMAISURI", "Needs review")}, {"address": field("LOT 2112 BDR PENAISURI")}
    assert _best_of(first, [], other, [], {"PEMAISURI"})[0]["address"]["value"] == "LOT 2112 BDR PEMAISURI"
    assert _best_of(first, [], other, [], {"PENAISURI"})[0]["address"]["value"] == "LOT 2112 BDR PENAISURI"


def test_no_second_look_for_what_only_the_page_leaves_open():
    from hesb_lens import evidence
    from hesb_lens.pipeline import _in_doubt
    sure = {k: field("A") for k in ("seller", "address", "date", "total", "subtotal", "tax")}
    assert not _in_doubt(sure | {"total": field("5.00", "Needs review", evidence.NOT_PROVEN)}, [])
    assert not _in_doubt(sure | {"date": field("2018-03-04", "Needs review", evidence.DAY_MONTH)}, [])
    assert _in_doubt(sure | {"total": field("5.00", "Needs review", "This amount was not found in the printed text.")}, [])
    assert _in_doubt(sure | {"date": field("2018-03-04", "Needs review", evidence.MORE_DATES)}, [])
    assert _in_doubt(sure | {"date": field("", "Not found", "Nothing was found for this field.")}, [])


def test_a_printed_second_answer_replaces_one_that_is_not_printed():
    from hesb_lens import evidence
    from hesb_lens.pipeline import _best_of
    unprinted = "This amount was not found in the printed text."
    first, other = {"total": field("25.47", "Needs review", unprinted)}, {"total": field("4.50", "Needs review", evidence.NOT_PROVEN)}
    total = _best_of(first, [], other, [])[0]["total"]
    assert (total["value"], total["status"], total["proposed"]) == ("4.50", "Needs review", "25.47") and "25.47" in total["reason"]
    assert _best_of(other, [], first, [])[0]["total"]["value"] == "4.50"


def test_a_total_that_is_not_printed_gives_way_to_the_one_the_page_proves(settings, ollama):
    from hesb_lens.pipeline import read_document
    settings.second_ai_look = False
    ollama.replies = [RECEIPT | {"total": "99.10"}]
    from conftest import SAMPLES
    total = read_document("receipt.png", (SAMPLES / "receipt.png").read_bytes(), settings, LocalAI(settings))["fields"]["total"]
    assert (total["value"], total["status"], total["proposed"]) == ("27.35", "Verified", "99.10") and "99.10" in total["reason"]  # the cash less the change proves it


def test_a_wrong_letter_that_only_the_enlarged_reading_shows_is_not_believed(settings, ollama, monkeypatch):
    from conftest import SAMPLES
    from fake_ollama import CAFE

    from hesb_lens import ocr
    from hesb_lens.pipeline import read_document
    read_again = ocr.read_again
    monkeypatch.setattr(ocr, "read_again", lambda image: [{**x, "text": x["text"].replace("LORONG", "LORUNG")} for x in read_again(image)])
    first = CAFE | {"address": CAFE["address"].replace("8,", "9,")}  # a wrong number: in review
    ollama.replies = [first, CAFE | {"address": CAFE["address"].replace("LORONG", "LORUNG")}]
    address = read_document("cafe.jpg", (SAMPLES / "cafe-photo.jpg").read_bytes(), settings, LocalAI(settings))["fields"]["address"]
    assert "LORUNG" not in address["value"]


def test_the_faster_build_is_used_only_when_it_is_installed(settings, ollama):
    settings.fast_model, settings.draft_tokens = "fast-build", 6
    ollama.replies = [RECEIPT]
    ai = LocalAI(settings)
    ai.load()
    ai.read_page(PAGE)
    assert ai.status()["model"] == ollama.requests[-1]["model"] == "qwen3.5:4b"
    assert "draft_num_predict" not in ollama.requests[-1]["options"]
    ollama.models.append("fast-build:latest")
    ai = LocalAI(settings)
    ai.load()
    ai.try_out(PAGE)
    ai.read_page(PAGE)
    ai.unload()
    asked = [ollama.loads[1], *ollama.requests[-2:]]
    assert {a["model"] for a in asked} == {"fast-build"} == {ollama.loads[-1]["model"]}
    # Other values would make Ollama load the model a second time.
    assert {(a["options"]["num_ctx"], a["options"]["draft_num_predict"]) for a in asked} == {(settings.context_tokens, 6)}


def test_a_faster_build_that_was_removed_gives_way_to_the_usual_model(settings, ollama):
    settings.fast_model = "fast-build"
    ollama.models.append("fast-build")
    ollama.replies = [404, RECEIPT]
    ai = LocalAI(settings)
    assert ai.status()["model"] == "fast-build"
    ollama.models.remove("fast-build")
    with pytest.raises(AIUnavailable, match="fast-build"):
        ai.read_page(PAGE)
    ai.read_page(PAGE)
    assert ollama.requests[-1]["model"] == "qwen3.5:4b"
