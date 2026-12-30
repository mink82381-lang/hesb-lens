"""A receipt stops for a person only when something that matters is really in doubt."""
from decimal import Decimal

from hesb_lens import evidence, proof
from hesb_lens.db import Store
from hesb_lens.evidence import NOT_PROVEN, REVIEW, VERIFIED


def field(value, status=VERIFIED, reason="", source="ai", proposed=None):
    return {"value": value, "status": status, "reason": reason, "source": source, "proposed": value if proposed is None else proposed}


def page(*texts):
    return [{"text": t, "page": 0, "box": [0, 0, 1, 1]} for t in texts]


def item(amount, status=REVIEW, name="NASI LEMAK"):
    return {"description": name, "quantity": "1", "unit_price": "", "amount": amount, "status": status, "reason": ""}


def clear(**other):
    return {k: field(v) for k, v in (("seller", "A SDN BHD"), ("address", "1 JALAN A"), ("date", "2026-12-01"), ("number", "123456"),
                                     ("subtotal", "9.00"), ("tax", "1.00"), ("total", "10.00"))} | other


def test_a_small_doubt_does_not_stop_a_receipt_but_a_key_answer_does():
    for name in ("address", "number", "subtotal", "tax"):
        assert not proof.needs_person(clear(**{name: field("X", REVIEW, "not printed")}), [])
        assert proof.needs_person(clear(**{name: field("X", REVIEW, "not printed")}), [], "utility_bill") is (name not in proof.SMALL)
    for name in ("seller", "date", "total"):
        assert proof.needs_person(clear(**{name: field("X", REVIEW, "not printed")}), [])
        assert proof.needs_person(clear(**{name: field("", "Not found")}), [])
    without = clear()
    del without["total"]
    assert proof.needs_person(without, [])


def test_every_detail_of_a_utility_bill_counts():
    assert proof.needs_person(clear(account_number=field("22004", REVIEW, "not printed")), [], "utility_bill")


def test_a_shop_name_corrected_from_the_page_does_not_stop_a_receipt():
    assert not proof.needs_person(clear(seller=field("BANDAR TUN RAZAK", REVIEW, f'The word "PANDAR" is not printed like that. {evidence.CORRECTED} The AI read: PANDAR')), [])
    assert proof.needs_person(clear(seller=field("PANDAR", REVIEW, "The numbers in it differ from the printed text.")), [])


def test_items_that_add_up_to_a_certain_total_do_not_stop_a_receipt():
    assert not proof.needs_person(clear(), [item("6.00"), item("4.00")])
    assert not proof.needs_person(clear(), [item("6.00"), item("3.00")])  # the total less the tax
    assert proof.needs_person(clear(), [item("6.00"), item("2.00")])
    assert proof.needs_person(clear(total=field("10.00", REVIEW, NOT_PROVEN)), [item("6.00"), item("4.00")])
    assert not proof.needs_person(clear(), [item("7.00", VERIFIED), item("0.00")])   # free, or a choice inside a set
    assert proof.needs_person(clear(), [item("10.00", name="")]) and proof.needs_person(clear(), [item("")])


def settled(value, reason, lines, items=(), **other):
    fields = clear(subtotal=field(""), tax=field(""), total=field(value, REVIEW, reason, proposed=other.pop("proposed", value))) | other
    proof.settle_total(fields, list(items), page(*lines))
    return fields["total"]


def test_two_signs_prove_a_total_and_one_does_not():
    assert settled("15.90", NOT_PROVEN, ["Total Amt Rounded 15.90", "Payment : 50.00", "Cash 50.00", "Change Due : 34.10"])["status"] == VERIFIED
    assert settled("15.90", NOT_PROVEN, ["Total Amt Rounded 15.90"])["status"] == REVIEW
    assert settled("15.90", NOT_PROVEN, ["Total 15.90", "Cash 50.00", "Change 34.00"])["status"] == REVIEW
    assert settled("51.42", NOT_PROVEN, ["Total Payable: 51.42"], [item("40.00"), item("9.84")], tax=field("1.58"))["status"] == VERIFIED
    assert settled("32.70", NOT_PROVEN, ["Total 32.70"], subtotal=field("31.03"), tax=field("1.65"))["status"] == VERIFIED
    # one item with the same amount as the total proves nothing
    assert settled("4.00", NOT_PROVEN, ["Total 4.00"], [item("4.00")])["status"] == REVIEW


def test_a_total_that_the_page_check_put_in_needs_the_cash_as_well():
    given = f"{proof.PAGE_GIVES} The AI read 27.40, which is not printed."
    found = settled("14.10", given, ["TOTAL RM 14.10", "CASH RM 20.00", "CHANGE RM 5.90"], proposed="27.40")
    assert found["status"] == VERIFIED and "27.40" in found["reason"]
    assert settled("14.10", given, ["TOTAL RM 14.10"], [item("10.00"), item("4.10")], proposed="27.40")["status"] == REVIEW


def test_the_cash_less_the_change_is_offered_when_the_total_cannot_be_read():
    unread = "This amount was not found in the printed text."
    found = settled("35.80", unread, ["CASH 50.00", "Change Due 14.10"])
    assert (found["value"], found["status"]) == ("35.90", REVIEW) and "35.80" in found["reason"]
    assert settled("35.80", unread, ["CASH 50.00"])["value"] == "35.80"
    assert settled("35.80", "The page check suggests 30.00 instead.", ["CASH 50.00", "Change 14.10"])["value"] == "35.80"


def test_answers_from_the_text_only_stay_in_review():
    total = field("15.90", REVIEW, "Read from the text only. The image AI did not confirm it.", source="rules")
    proof.settle_total({"total": total}, [], page("Total 15.90", "Cash 50.00", "Change 34.10"))
    assert total["status"] == REVIEW


def test_prices_without_tax_and_amounts_without_cents():
    line = page("BESI R 5.5 4 X 8.00 33.92", "SWITCH $1450", "WIRE RM 1,250", "RM12 3.50", "UNIT 45")
    row = lambda name, q, p, a: evidence.check_item({"description": name, "quantity": q, "unit_price": p, "amount": a}, line).status
    assert row("BESI R 5.5", "4", "8.00", "33.92") == VERIFIED and row("SWITCH", "1", "1450.00", "1450.00") == VERIFIED
    assert row("BESI R 5.5", "4", "8.50", "33.92") == REVIEW
    assert evidence.amounts("WIRE RM 1,250") == [Decimal("1250.00")] and evidence.amounts("UNIT 45") == [] and evidence.amounts("RM12.50") == [Decimal("12.50")]


def test_the_date_with_the_time_is_the_date_of_the_sale():
    check = lambda value, *texts: evidence.check_date(value, page(*texts)).status
    assert check("2018-01-18", "18-01-2018 15:44:46 Cashier: 888", "EPOINTS 31/10/2020") == VERIFIED
    assert check("2020-10-31", "18-01-2018 15:44:46 Cashier: 888", "EPOINTS 31/10/2020") == REVIEW
    assert check("2018-01-18", "18-01-2018 15:44", "31/10/2020 09:00") == REVIEW
    assert check("2013-03-15", "15-03-13 15:41", "31/10/2020") == REVIEW  # 2015 or 2013?


def test_documents_read_by_an_older_version_are_judged_again(settings):
    store = Store(settings.data_dir)
    for n, bad in ((1, "tax"), (2, "total")):
        store.add(f"{n}.png", str(n), b"x")
        with store.connect() as c:
            c.executemany("INSERT INTO fields VALUES(?,?,?,?,?,?,?,?)",
                          [(n, k, f["value"], f["value"], REVIEW if k == bad else VERIFIED, "", "ai", "[]") for k, f in clear().items()])
            c.execute("UPDATE documents SET state='review' WHERE id=?", (n,))
    store = Store(settings.data_dir)
    assert [store.document(n)["state"] for n in (1, 2)] == ["ready", "review"]
    store.approve_ready()
    assert store.document(1)["fields"]["tax"]["status"] == REVIEW  # nobody looked at it, so it keeps its mark


def test_the_page_settles_an_answer_but_a_sign_of_misreading_still_asks_for_a_second_look():
    from hesb_lens.pipeline import _in_doubt
    assert not _in_doubt(clear(), [])
    assert not _in_doubt(clear(total=field("10.00", reason="It is printed as the total and the cash less the change gives it.", proposed="10.0")), [])
    assert not _in_doubt(clear(total=field("10.00", reason="The cash less the change gives it. The AI first read: 19.00", proposed="19.00")), [])
    assert _in_doubt(clear(total=field("10.00", REVIEW, f"{proof.PAGE_GIVES} The AI read 19.00, which is not printed.", proposed="19.00")), [])
    assert _in_doubt(clear(total=field("19.00", REVIEW, evidence.NO_AMOUNT)), [])
    assert _in_doubt(clear(tax=field("13.30", REVIEW, "This amount was not found in the printed text.")), [])
    assert _in_doubt(clear(date=field("2026-12-01", reason=evidence.WITH_TIME)), [])


def test_payment_is_money_that_was_paid():
    assert proof.cash_minus_change(page("TOTAL 15.90", "PAYMENT : 50.00", "CHANGE 34.10")) == {Decimal("15.90")}


def test_amounts_beside_the_wrong_names_stop_a_receipt_although_the_sum_is_right():
    lines = page("4x Ceiling Fan 8980", "Installation (NEC 314.52)", "2x 200A Panel Upgrade $1450", "3x AFCI Breakers(2-pole) $420", "5.5x Labor (5.5 hours) $1210")
    row = lambda name, amount: item(amount, VERIFIED, name)
    wrong = [row("4x Ceiling Fan", "980.00"), row("Installation (NEC 314.52)", "1450.00"), row("2x 200A Panel Upgrade", "420.00"), row("3x ACFI Breakers (2-pole)", "1210.00")]
    assert evidence.shifted(wrong, lines) == {2: 2, 3: 3}
    right = [row("4x Ceiling Fan Installation", "980.00"), row("2x 200A Panel Upgrade", "1450.00"), row("3x AFCI Breakers (2-pole)", "420.00"), row("5.5x Labor (5.5 hours)", "1210.00")]
    assert evidence.shifted(right, lines) == {}
    items = [{**i, "status": REVIEW, "reason": evidence.SHIFTED} if n in (2, 3) else i for n, i in enumerate(wrong)]
    assert proof.items_proven(clear(total=field("4060.00"), tax=field(""), subtotal=field("4060.00")), items)
    assert proof.stops(clear(total=field("4060.00"), tax=field("")), items)[1] == {2, 3}


def test_a_small_doubt_that_the_other_numbers_answer_loses_its_mark():
    fields = clear(tax=field("1.00", REVIEW, evidence.NO_AMOUNT), seller=field("A SDN BHD", REVIEW, f"{evidence.CORRECTED} The AI read: A SUN BHD"))
    items = [{**item("4.00"), "reason": evidence.NO_AMOUNT}, {**item("5.00"), "reason": evidence.NOT_BESIDE}]
    proof.settle_small(fields, items)
    assert {fields["tax"]["status"], fields["seller"]["status"], *(i["status"] for i in items)} == {VERIFIED}
    fields = clear(tax=field("1.50", REVIEW, evidence.NO_AMOUNT), number=field("12", REVIEW, "This exact number was not found in the printed text."))
    items = [{**item("4.00"), "reason": evidence.SHIFTED}, {**item("5.00"), "reason": evidence.NOT_BESIDE}]
    proof.settle_small(fields, items)
    assert {fields["tax"]["status"], fields["number"]["status"], *(i["status"] for i in items)} == {REVIEW}


def test_cents_without_a_zero_are_an_amount():
    assert evidence.amounts("TAX 6% .21") == [Decimal("0.21")]
    assert evidence.amounts("NO.21 JALAN 3.21.") == [Decimal("3.21")]


def test_a_code_gets_the_name_printed_below_it():
    from conftest import lines
    from hesb_lens import evidence
    page = lines("Qty Code/Desc Unit Price Total RM", "2 D15 8.90 17.80", "THAI ICE TEA", "1 FR01 12.90 12.90", "BELACAN FRIED RICE", "Total Amount : 30.70")
    items = [{"description": "D15", "amount": "17.80"}, {"description": "FR01", "amount": "12.90"}]
    assert evidence.names_below(items, page) == {0: "THAI ICE TEA", 1: "BELACAN FRIED RICE"}
    assert evidence.names_below([items[0], {"description": "BELACAN FRIED RICE", "amount": "12.90"}], page) == {0: "THAI ICE TEA"}
    # This shop prints the name first, so the line below belongs to the next item.
    above = lines("SUSU SEGAR", "2 D15 8.90 17.80", "ROTI GANDUM", "1 FR01 12.90 12.90", "Total 30.70")
    assert evidence.names_below(items, above) == {}


def after_sums(total, *texts):
    lines = page(*texts)
    found = evidence.check_total(total, lines)
    fields = {"total": field(total, found.status, found.reason)}
    proof.settle_total(fields, [], lines)
    return fields["total"]["status"]


def test_the_lines_below_the_subtotal_prove_the_total():
    dinner = ("SUBTTL 77.00", "%DISC-10% -7.70", "%8 1S9 5.54", "TOTAL 74.84", "Thank you")  # the label of the tax is misread
    assert after_sums("74.84", *dinner) == VERIFIED
    assert all(after_sums(wrong, *dinner) == REVIEW for wrong in ("77.00", "7.70", "5.54", "69.30"))
    assert after_sums("5.98", "Sub Total 6.30", "Transaction (5.00%) (0.32)", "Sub total Aft Disc 5.98", "GST 0.49", "Grand Total 5.98") == VERIFIED
    assert after_sums("43.10", "Sub Total: 38.00", "Tax: GST 8% 3.19", "Packing Charge 5% 1.90", "Round+ 0.01", "Total: 43.10") == VERIFIED
    assert after_sums("9.00", "Sub Total 10.00", "Discount 1.00", "Net 9.00", "Service 0.90", "Total 9.90") == REVIEW  # the sum goes on
    assert not proof.printed_sums(page("Sub Total 10.00", "Discount 1.00", "GST 0.55", "Total 9.90"))  # one amount is wrong


def test_the_till_says_what_was_paid_after_rounding():
    market = ("Sub Total : SGD 3.57", "Net Amount: SGD 3.57", "Rounding Adjusments : SGD -0.02", "Cd: S rG) 3.55", "Tendered: 10.00 Change: 6.45")
    assert after_sums("3.55", *market) == VERIFIED and after_sums("3.57", *market) == REVIEW


def test_an_amount_printed_again_is_not_proof_alone():
    assert after_sums("130.90", "S$ 130.90", "NETS", "130.90", "change", "130.90") == REVIEW


def test_a_till_in_singapore_that_prints_no_currency():
    from hesb_lens.pipeline import RINGGIT, SINGAPORE
    assert SINGAPORE.search("10 TAMPINES CENTRAL 1 SINGAPORE 529536") and SINGAPORE.search("TOTAL S$ 130.90")
    assert not SINGAPORE.search("SINGAPORE NOODLES 8.50") and RINGGIT.search("TOTAL RM 8.50") and RINGGIT.search("TMT DELIGHT SDN. BHD.")
