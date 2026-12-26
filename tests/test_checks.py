"""The rules that decide Verified, Needs review and Not found."""
from datetime import date
from decimal import Decimal

import pytest
from conftest import lines

from hesb_lens import evidence, pipeline
from hesb_lens.evidence import MISSING, REVIEW, VERIFIED
from hesb_lens.values import find_dates, parse_money


@pytest.mark.parametrize("text, expected", [
    ("RM 1,234.50", "1234.50"), ("27.35", "27.35"), ("12,50", "12.50"), ("-0.02", "-0.02"), ("(5.00)", "-5.00"),
    ("RM50", "50"), ("", None), ("abc", None), ("1.2.3", None), ("12.50 13.00", None), ("NaN", None), ("1e9", None)])
def test_money(text, expected):
    assert parse_money(text) == (Decimal(expected) if expected else None)


@pytest.mark.parametrize("text, expected", [
    ("Date: 25/12/2018 8:13", date(2018, 12, 25)), ("25/12/20188:13", date(2018, 12, 25)), ("27/06/185:02:32", date(2018, 6, 27)),
    ("27/06/2012:30", date(2020, 6, 27)), ("2026-11-14", date(2026, 11, 14)), ("2018-01-0522:55:25", date(2018, 1, 5)), ("20180428/191204", date(2018, 4, 28)), ("14 NOV 2026", date(2026, 11, 14)), ("3 Ogos 2026", date(2026, 8, 3)),
    ("Nov 14, 2026", date(2026, 11, 14)), ("04/03/2026", date(2026, 3, 4)), ("12/25/2018", date(2018, 12, 25)), ("99/99/2018", None),
    ("Tel 03-6093-5886", None), ("", None)])
def test_dates(text, expected):
    assert (find_dates(text) or [None])[0] == expected


def test_one_date_is_not_read_twice():
    assert find_dates("2026-11-14") == [date(2026, 11, 14)]


PAGE = lines("KEDAI RUNCIT CONTOH SDN BHD", "12 JALAN CONTOH 3", "05400 ALOR SETAR", "DATE 14/11/2026", "SUSU SEGAR 1 7.90", "BERAS 2 6.50 13.00",
             "SUBTOTAL 20.90", "TOTAL 20.90", "CASH 50.00", "CHANGE 29.10")


def test_text_allows_small_letter_errors_but_not_digit_errors():
    assert evidence.check_text("Kedai Runcit Contoh Sdn. Bhd.", PAGE, 3).status == VERIFIED
    assert evidence.check_text("Kedai Runcit Contah Sdn Bhd", PAGE, 3).status == VERIFIED
    assert evidence.check_text("12 Jalan Contoh 3, 05400 Alor Setar", PAGE, 7).status == VERIFIED
    assert evidence.check_text("12 Jalan Contoh 3, 05900 Alor Setar", PAGE, 7).status == REVIEW
    assert evidence.check_text("Syarikat Lain Sdn Bhd", PAGE, 3).status == REVIEW
    assert evidence.check_text("", PAGE, 3).status == MISSING


def test_total_needs_the_right_role():
    assert evidence.check_total("20.90", PAGE).status == VERIFIED
    for wrong in ("50.00", "29.10", "13.00", "20.99", "7.90"):
        assert evidence.check_total(wrong, PAGE).status == REVIEW
    assert "20.90" in evidence.check_total("50.00", PAGE).reason


def test_dates_need_to_be_unambiguous():
    assert evidence.check_date("2026-11-14", PAGE).status == VERIFIED
    assert evidence.check_date("2026-11-15", PAGE).status == REVIEW
    assert evidence.check_date("2026-04-03", lines("DATE 04/03/2026")).status == REVIEW  # day and month swapped
    assert evidence.check_date("2026-11-14", [*PAGE, *lines("PRINTED 16/11/2026")]).status == REVIEW
    assert evidence.check_date("2026-11-14", [*PAGE, *lines("DUE DATE 16/12/2026")]).status == VERIFIED
    assert evidence.check_date("2026-12-16", [*PAGE, *lines("DUE DATE 16/12/2026")]).status == REVIEW


def test_codes_must_match_fully():
    page = lines("Receipt No: KR-004512", "GST 91234567")
    assert evidence.check_code("KR-004512", page).status == VERIFIED
    assert evidence.check_code("KR-004513", page).status == REVIEW
    assert evidence.check_code("1234567", page).status == REVIEW


def test_seller_and_address_are_tidied():
    assert pipeline.tidy_seller("URBAN IDEA SDN BHD (417940-M)") == "URBAN IDEA SDN BHD"
    assert pipeline.tidy_seller("ASIA MART (SA0264195-T)") == "ASIA MART"
    assert pipeline.tidy_seller("CHECKERS SDN BHD (JALAN KLANG LAMA)") == "CHECKERS SDN BHD (JALAN KLANG LAMA)"
    assert pipeline.tidy_address("MIZU SDN. BHD. (1248446-V) NO: 1-1&2 GROUND FLOOR, CHERAS") == "NO: 1-1&2 GROUND FLOOR, CHERAS"
    assert pipeline.tidy_address("12, JALAN CONTOH 3, 05400 ALOR SETAR") == "12, JALAN CONTOH 3, 05400 ALOR SETAR"
    page = lines("SUSHI MENTAI", "MIZU MENTAI SDN. BHD.")
    assert pipeline.rival_company("SUSHI MENTAI", page) and not pipeline.rival_company("MIZU MENTAI SDN BHD", page)


def test_items():
    good = {"description": "BERAS", "quantity": "2", "unit_price": "6.50", "amount": "13.00"}
    assert evidence.check_item(good, PAGE).status == VERIFIED
    assert evidence.check_item({**good, "quantity": "3"}, PAGE).status == REVIEW
    assert evidence.check_item({**good, "description": "KOPI PANAS"}, PAGE).status == REVIEW
    assert evidence.check_item({**good, "amount": ""}, PAGE).status == REVIEW


def test_bill_balance_proves_or_contradicts_the_total():
    def fields(total, status):
        return {"total": {"value": total, "status": status, "reason": "", "lines": []},
                "previous_balance": {"value": "48.20", "status": VERIFIED}, "current_charges": {"value": "139.65", "status": VERIFIED}}
    page = lines("Previous 48.20", "Current 139.65", "Payable 187.85")
    f = fields("187.85", REVIEW)
    pipeline._bill_total(f, page)
    assert f["total"]["status"] == VERIFIED
    f = fields("139.65", VERIFIED)
    pipeline._bill_total(f, page)
    assert f["total"]["status"] == REVIEW


def test_item_mistakes_from_the_30_receipts():
    """Four answers of the real AI that 7.0.3 marked Verified although they were wrong."""
    from hesb_lens.evidence import check_item
    item = lambda name, amount, qty="": {"description": name, "quantity": qty, "unit_price": "", "amount": amount}
    zero = check_item(item("DISCO", "0.00"), lines("DISC 30.00% -20.97", "DISCO 1*0.00 0.00"))
    minus = check_item(item("O.C. WHITE", "2.13"), lines("O.C. WHITE 2.13 0 1 -1 13"))
    code = check_item(item("D15", "17.80", "2"), lines("2 D15 8.90 17.80", "THAI ICE TEA"))
    other = check_item(item("TF16 (H) Soya Milk", "8.96"), lines("TF16 (H) Soya MIIk S", "LB2 Spring Roll Bkt 5.19 S", "FS2 Org Yog Smot 8.96 S"))
    assert [f.status for f in (zero, minus, code, other)] == ["Needs review"] * 4
    assert "minus" in minus.reason and "code" in code.reason and "another name" in other.reason
    fine = [("FS2 Org Yog Smot", "8.96", ("FS2 Org Yog Smot 8.96 S",)), ("THAI ICE TEA", "17.80", ("2 D15 8.90 17.80", "THAI ICE TEA")),
            ("WHOLEMEAL", "-2.78", ("WHOLEMEAL 2.78 0 1 -1 -2.78",)), ("KOPI - HOT", "5.60", ("KOPI - HOT 5.60",)),
            ("SUPER GLUE USG-99", "5.20", ("SUPER GLUE USG-99", "9557368 1 x 5.20 PCS 5.20"))]
    assert all(check_item(item(n, a), lines(*t)).status == "Verified" for n, a, t in fine)


def test_a_shortened_company_name_goes_to_review():
    page = lines("CONTOH TENAGA SDN BHD (SAMPLE BILL)", "99 SPEED MART S/B (519537-X)", "(417940-M) URBAN IDEA SDN BHD")
    assert pipeline.longer_name("TENAGA SDN BHD", page[:1]) == page[0]["text"]
    assert pipeline.longer_name("CONTOH TENAGA SDN BHD", page[:1]) == "" and pipeline.longer_name("URBAN IDEA SDN BHD", page[2:]) == ""


def test_mistakes_from_the_first_phone_photos():
    """25 December 2026: a wrinkled food court receipt and a faded restaurant one."""
    page = lines("FOODIES ON EARTH SUN BRD", "Subtotal 43.12", "SST (6%) 2.59", "SERVICE CHARGE (10%) 4.01", "BIlnl ing -0.02",
                 "49.70", "Total (MYR) 49.70", "QR PAYMENT 0.00", "Change", "Charges summary 43.12 2.59", "SST 6% 40.12 4.01", "SERVICE CHARGE 10%")
    assert evidence.check_total("49.70", page).status == VERIFIED  # proven by the printed sum
    assert evidence.check_total("43.12", page).status == REVIEW
    assert pipeline.without_service_charge("6.60", page) == "2.59"
    assert pipeline.without_service_charge("2.59", page) == "" and pipeline.without_service_charge("7.00", page) == ""
    assert pipeline.fix_sdn("FOODIES ON EARTH SUN BHD.") == "FOODIES ON EARTH SDN BHD."
    for right in ("SUN SDN BHD", "SEN HENG SDN. BHD.", "SUN CAFE", "AEON CO. (M) BHD"):
        assert pipeline.fix_sdn(right) == right


def test_a_sum_that_does_not_match_proves_nothing():
    page = lines("Subtotal 43.12", "SST (6%) 2.59", "SERVICE CHARGE 4.01", "Total 48.70", "Balance 49.70")
    assert evidence.find_total([x["text"].upper() for x in page]) != Decimal("48.70")


def test_a_date_in_the_future_goes_to_review():
    from datetime import date, timedelta
    from conftest import lines
    from hesb_lens.pipeline import check
    far, today = date.today() + timedelta(days=40), date.today()
    page = lambda d: lines("KEDAI CONTOH", f"DATE {d:%d/%m/%Y}", "TOTAL 9.00")
    found = check("date", far.isoformat(), page(far), True)
    assert found.status == "Needs review" and "future" in found.reason
    assert check("date", today.isoformat(), page(today), True).status == "Verified"


def test_the_same_receipt_number_twice_is_shown(tmp_path):
    from hesb_lens.db import Store
    store = Store(tmp_path)
    a, b, c = (store.add(f"{n}.png", n, n.encode()) for n in "abc")
    field = lambda v: {"value": v, "proposed": v, "status": "Verified", "reason": "", "source": "ai", "lines": [], "score": None}
    with store.connect() as con:
        for doc, seller, number, total in ((a, "KEDAI X", "INV-1001", "5.00"), (b, "Kedai X", "INV-1001", "6.00"), (c, "KEDAI Y", "INV-1001", "5.00")):
            for name, v in (("seller", seller), ("number", number), ("total", total)):
                con.execute("INSERT INTO fields(document_id,name,value,proposed,status,reason,source,lines) VALUES(?,?,?,?,?,?,?,?)",
                            (doc, name, v, v, "Verified", "", "ai", "[]"))
    assert [(d["id"], d["why"]) for d in store.document(a)["same"]] == [(b, "seller and receipt number")]


def test_lines_of_the_sums_are_not_items():
    """The real AI gave these as items, and they were marked Verified because they are printed."""
    for name in ("Total 0% supplies:", "Total 6% supplies (excl. GST):", "GST:", "Total Payable:", "GST Summary SR @ 6%", "Sub-Total", "ROUNDING ADJ",
                 "JUMLAH PERLU DIBAYAR", "CASH", "Service Tax 6%", "BAKI", "TOTAL (RM)"):
        assert evidence.sum_line(name), name
    for name in ("TOTAL QUARTZ 5W-30", "CASH BOOK", "SERVICE CHARGE", "TAX FILE A4", "BALANCE BIKE", "SR 20", "COLGATE TOTAL", "ROUND NECK TEE", "DISCOUNT 10%", "12345", ""):
        assert not evidence.sum_line(name), name
