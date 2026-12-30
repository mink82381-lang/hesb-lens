"""Electricity bills and the twelve months of energy."""
import csv
import io
import zipfile
from datetime import date
from decimal import Decimal

import pytest
from conftest import SAMPLES, lines
from openpyxl import load_workbook
from test_app import client  # noqa: F401  (a fixture)

from hesb_lens import energy
from hesb_lens import ingest
from hesb_lens.ai import PAGE_FIELDS, UTILITY_FIELDS
from hesb_lens.pipeline import _bill_date, _bill_seller, _bill_total, _one_energy, check, normalise, printed_demand, printed_usage, read_document


def bill(n, start, end, kwh, account="2100", **more):
    values = {"seller": "SAMPEL SDN BHD", "account_number": account, "period_start": start, "period_end": end, "usage_kwh": kwh, "current_charges": "100.00"} | more
    return {"id": n, "name": f"{n}.png", "doc_type": "utility_bill", "currency": "MYR", "fields": {k: {"value": v} for k, v in values.items()}}


def truths(name):
    with open(SAMPLES / f"{name}.csv", encoding="utf-8") as f:
        return [bill(n, r["period_start"], r["period_end"], r["usage_kwh"], r["account_number"], maximum_demand=r["maximum_demand"], current_charges=r["current_charges"], thermal_usage=r.get("thermal_usage", ""))
                for n, r in enumerate(csv.DictReader(f), 1)]


def test_the_worked_example_of_the_energy_commission():
    """Factory A in GP/ST/No.44/2024 (Pind. 1/2026): 8,323,446 kWh are 29,964.41 GJ."""
    e = energy.report(truths("electricity-factory"), "Peninsular Malaysia")
    assert e["kwh"] == 8323446 and round(e["gj"], 2) == Decimal("29964.41") and e["reached"] and e["full"] and not e["problems"]
    assert e["months"][0]["key"] == "2025-01" and e["found"] == 12
    assert round(e["co2"], 2) == Decimal("6159.35") and e["older_factor"] == [2024]  # 8,323.446 MWh x 0.740


def test_periods_from_the_middle_of_the_month_fill_every_month():
    e = energy.report(truths("electricity-office"), "Sabah")
    assert [m["key"] for m in e["months"]] == [f"2025-{n:02d}" for n in range(1, 13)] and all(len(m["bills"]) == 1 for m in e["months"])
    assert e["full"] and not e["reached"] and e["kwh"] == 39757


def test_what_does_not_count_is_said():
    good = [bill(n, f"2025-0{n}-01", f"2025-0{n}-28", "1000") for n in range(1, 6)]
    e = energy.report([*good, bill(6, "2025-05-01", "2025-05-28", "1000"), bill(7, "2025-06-01", "2025-06-30", ""), bill(8, "", "", "900"),
                       bill(9, "2025-07-01", "2025-07-31", "10000"), {**bill(10, "2025-08-01", "2025-08-31", "5"), "doc_type": "receipt"}], "Peninsular Malaysia")
    said = {n: text for text, n in e["problems"]}
    assert "counted once" in said[6] and "kWh" in said[7] and "period" in said[8] and 9 not in said and 10 not in said
    assert [w["id"] for w in e["unusual"]] == [9] and "times the normal use" in e["unusual"][0]["text"] and "Check the number" in e["unusual"][0]["text"]
    assert e["kwh"] == 15000 and not e["full"] and "Jun 2025" in e["accounts"][0]["missing"]
    assert any("overlaps" in t for t, _ in energy.collect([bill(1, "2025-01-01", "2025-01-31", "5"), bill(2, "2025-01-20", "2025-02-28", "5")])[1])
    assert not energy.collect([bill(1, "2025-01-03", "2025-02-03", "5"), bill(2, "2025-02-03", "2025-03-03", "5")])[1]  # the same day ends one and starts the next


def test_two_meters_in_one_month_and_a_part_of_a_month():
    e = energy.report([bill(1, "2025-01-01", "2025-01-31", "100"), bill(2, "2025-01-01", "2025-01-31", "50", account="77"), bill(3, "2025-02-01", "2025-02-10", "9", account="77")], "Sarawak")
    assert e["months"][-2]["kwh"] == 150 and len(e["accounts"]) == 2 and any("only 10 days" in t for t, _ in e["problems"])
    assert e["co2"] == Decimal(159) * Decimal("0.199") / 1000


def test_energy_for_each_unit_made():
    docs = [bill(1, "2025-01-01", "2025-01-31", "10000"), bill(2, "2025-02-01", "2025-02-28", "20000"), bill(3, "2025-03-01", "2025-03-31", "30000")]
    e = energy.report(docs, "Peninsular Malaysia", {"2025-01": Decimal(10), "2025-02": Decimal(40), "2024-12": Decimal(7)})
    assert [m["sec"] for m in e["months"][-3:]] == [Decimal("3.6"), Decimal("1.8"), None]
    assert e["sec"] == Decimal("2.16") and e["sec_months"] == 2  # 108 GJ / 50, not the average of the two months
    assert energy.report(docs, "Peninsular Malaysia", {"2025-01": Decimal(0)})["sec"] is None
    assert energy.few_digits(Decimal("0.012345")) == "0.01234" and energy.few_digits(Decimal("1234.5")) in ("1,234", "1,235") and energy.few_digits(None) == ""


def test_the_carbon_factor_of_the_year():
    assert energy.grid_factor("Sabah", 2023) == (2023, Decimal("0.545")) and energy.grid_factor("Peninsular Malaysia", 2026)[0] == 2024 and energy.grid_factor("x", 2020)[0] == 2022


@pytest.mark.parametrize("value, text, status", [
    ("3,184", "Jumlah penggunaan 3,184 kWh", "Verified"), ("1500", "Tenaga: Blok 1 1,500 kWh 0.2703 405.45", "Needs review"), ("102.7", "Purata penggunaan sehari 102.70 kWh", "Needs review"),
    ("45057", "M 40718822 41,873 45,057 3,184 kWh", "Needs review"), ("41873", "M 40718822 41,873 45,057 3,184 kWh", "Needs review"),
    ("40718822", "M 40718822 41,873 45,057 3,184 kWh", "Needs review"), ("3184", "M 40718822 41,873 45,057 3,184 kWh", "Verified"),
    ("237864.42", "Energy charge 797,400 kWh 0.2983 237,864.42", "Needs review"), ("797400", "Energy charge 797,400 kWh 0.2983 237,864.42", "Verified"), ("3184", "Account 3184", "Needs review")])
def test_only_the_energy_used_is_verified(value, text, status):
    assert check("usage_kwh", normalise("usage_kwh", value, True), lines(text), True).status == status


def test_peak_and_off_peak_together():
    page = lines("Peak energy 1,200 kWh 0.3132 375.84", "Off-peak energy 800 kWh 0.2723 217.84")
    assert check("usage_kwh", "2000", page, True).status == "Verified" and check("usage_kwh", "1200", page, True).status == "Needs review"


def test_tariff_and_demand():
    page = lines("Tariff Medium Voltage General", "Maximum demand 1,675 kW", "KWTBB 1.6% 1,675.00", "Total 797,400 kWh")
    assert check("tariff", "Medium Voltage General", page, True).status == "Verified" and check("tariff", "Low Voltage", page, True).status == "Needs review"
    assert normalise("maximum_demand", "1,675 kW", True) == "1675" and check("maximum_demand", "1675", page, True).status == "Verified"
    assert check("maximum_demand", "797400", page, True).status == "Needs review" and check("maximum_demand", "", page, True).status == "Not found"


def store_bills(store, docs):
    for d in docs:
        doc_id = store.add(d["name"], f"sha{d['id']}", b"x")
        with store.connect() as c:
            c.execute("UPDATE documents SET state='approved', doc_type='utility_bill' WHERE id=?", (doc_id,))
            c.executemany("INSERT INTO fields VALUES(?,?,?,'','Verified','','ai','[]')", [(doc_id, k, f["value"]) for k, f in d["fields"].items()])


def test_the_page_the_production_and_excel(client):  # noqa: F811
    assert "Add electricity, gas, steam or chilled water bills" in client.get("/energy").text
    store_bills(client.store, truths("electricity-factory"))
    page = client.get("/energy").text
    assert "8,323,446" in page and "29,964" in page and "Add production below" in page and "at or above the limit" in page
    months = [f"2025-{n:02d}" for n in range(1, 13)]
    r = client.post("/energy/production", data={"unit": "tonne", "last": "2025-12", "month": months, "quantity": ["1,000"] * 11 + ["abc"]}, follow_redirects=False)
    assert "problem=1" in r.headers["location"] and "was not a clear number" in client.get(r.headers["location"]).text
    made, unit = client.store.production(None)
    assert unit == "tonne" and made["2025-01"] == 1000 and "2025-12" not in made
    client.post("/energy/production", data={"unit": "tonne", "month": months, "quantity": ["1000"] * 12})
    assert "2.497" in client.get("/energy").text  # 29,964.41 GJ / 12,000 tonnes
    client.post("/energy/production", data={"unit": "tonne", "month": ["2025-01"], "quantity": [""]})
    assert "2025-01" not in client.store.production(None)[0] and "11 of 12 months" in client.get("/energy").text
    assert "Dec 2024" in client.get("/energy?last=2025-03").text and client.get("/energy?last=rubbish").status_code == 200

    book = load_workbook(io.BytesIO(client.get("/export.xlsx").content))
    rows = list(book["Energy by month"].values)
    assert rows[1][:2] == ("Jan 2025", 797400) and rows[13][0] == "12 months" and rows[13][1] == 8323446 and rows[13][2] == 0 and abs(rows[13][3] - 29964.4056) < 0.001
    assert len(list(book["Energy by bill"].values)) == 13 and "EnergyTable" in book["Energy by bill"].tables
    head, first = list(book["Utility bills"].values)[:2]
    assert dict(zip(head, first))["Maximum demand (kW)"] == 1675 and abs(dict(zip(head, first))["Cost per kWh"] - 0.4965) < 0.05


def test_production_belongs_to_a_folder(client):  # noqa: F811
    store = client.store
    folder, _ = store.save_folder("Factory A")
    store.save_production(folder, "car", {"2025-01": "5"})
    assert store.production(None) == ({}, "") and store.production(folder) == ({"2025-01": Decimal(5)}, "car")
    store.delete_folder(folder)
    assert store.production(folder) == ({}, "")


# The way a real two-page bill of the national electricity company is printed, with invented numbers.
REAL_SHAPE = ["ALAMAT POS TARIKH BIL NO. AKAUN", "DEWAN CONTOH 01.12.2024 210012345678", "TEMPOH BIL JENIS BACAAN", "01.11.2024 30.11.2024 Bacaan Sebenar", "TARIF", "47301 PETALING JAYA", "NO. INVOIS", "B:Perdagangan",
              "Jumlah Bil Anda (RM)", "Baki Terdahulu (RM) Caj Semasa (RM)", "1,164.30 Penggenapan (RM)", "100.00 - 0.02", "1,064.32", "Sila bayar sebelum", "07 Jan 2025", "Beban Diisytiharkan 366.00 kW", "Kehendak Maksima Tertinggi 260.00 kW",
              "Tenaga Nasional Berhad 199001009294 (200866-W)", ">200 1,800.00 0.5090 916.20", "Jumlah Penggunaan Anda (2,000 kWh) RM 1,003.20", "ICPT (RM0.027/kWh) RM 54.00", "Caj Penggunaan Bulan Semasa RM 1,057.20",
              "M 716500000 853,000 855,000 2,000 kWh", "M 716500000 6,199 6,293 94 kW", "Tarikh : 25.11.2024"]


def found(name, value):
    f = check(name, value, lines(*REAL_SHAPE), True)
    return {"value": value, "proposed": value, "status": f.status, "reason": f.reason, "source": "ai", "lines": list(f.lines)}


def test_a_bill_in_the_shape_of_a_real_one():
    page = lines(*REAL_SHAPE)
    assert found("usage_kwh", "2000")["status"] == "Verified" and found("tariff", "B:Perdagangan")["status"] == "Verified" and found("maximum_demand", "94")["status"] == "Verified"
    assert all(found("usage_kwh", n)["status"] != "Verified" for n in ("1003.20", "54.00", "0.027", "1800", "1057.20", "853000", "855000", "716500000"))
    assert all(found("maximum_demand", n)["status"] != "Verified" for n in ("366", "260", "6199", "6293"))
    fields = {"seller": found("seller", "DEWAN CONTOH"), "date": found("date", "2024-12-01"), "previous_balance": found("previous_balance", "100.00"),
              "current_charges": found("current_charges", "1064.32"), "total": found("total", "1164.30")}
    _bill_seller(fields, page), _bill_date(fields, page, True), _bill_total(fields, page)
    assert {k: f["status"] for k, f in fields.items()} == dict.fromkeys(fields, "Verified"), fields
    assert fields["seller"]["value"] == "TENAGA NASIONAL BERHAD" and "DEWAN CONTOH" in fields["seller"]["reason"]
    wrong = {"date": found("date", "2024-11-25")}
    _bill_date(wrong, page, True)
    assert wrong["date"]["status"] == "Needs review"  # the day of the last payment


def pdf(*texts) -> bytes:
    """A small PDF with one line of text on each page."""
    parts = ["<</Type/Catalog/Pages 2 0 R>>", f"<</Type/Pages/Count {len(texts)}/Kids[{' '.join(f'{4 + 2 * n} 0 R' for n in range(len(texts)))}]>>", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    for n, text in enumerate(texts):
        draw = f"BT /F1 12 Tf 40 700 Td ({text}) Tj ET"
        parts += [f"<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Resources<</Font<</F1 3 0 R>>>>/Contents {5 + 2 * n} 0 R>>", f"<</Length {len(draw)}>>stream\n{draw}\nendstream"]
    out, places = b"%PDF-1.4\n", []
    for n, part in enumerate(parts, 1):
        places.append(len(out))
        out += f"{n} 0 obj\n{part}\nendobj\n".encode()
    return out + (f"xref\n0 {len(parts) + 1}\n0000000000 65535 f \n" + "".join(f"{p:010d} 00000 n \n" for p in places)
                  + f"trailer<</Size {len(parts) + 1}/Root 1 0 R>>\nstartxref\n{len(out)}\n%%EOF").encode()


def test_one_pdf_with_the_bills_of_several_months(settings):
    many = pdf("Tempoh Bil 01.11.2024 - 30.11.2024 kWh", "page two", "Tempoh Bil 01.12.2024 - 31.12.2024", "Tempoh Bil 01.12.2024 - 31.12.2024 again")
    good, bad = ingest.expand("bills.pdf", many, settings)
    assert not bad and [u.name for u in good] == ["bills 01-11-2024 to 30-11-2024.pdf", "bills 01-12-2024 to 31-12-2024.pdf"]
    assert [ingest.pages(u.name, u.data, settings)[1] for u in good] == [2, 2]
    assert [u.sha256 for u in good] == [u.sha256 for u in ingest.expand("other.pdf", many, settings)[0]]  # uploaded twice is seen
    for one in (pdf("Tempoh Bil 01.11.2024 - 30.11.2024 kWh", "Tempoh Bil 01.11.2024 - 30.11.2024"), pdf("Period 01.11.2024 - 30.11.2024", "Period 01.12.2024 - 31.12.2024"), pdf("cover", "01.11.2024 - 30.11.2024 kWh")):
        assert len(ingest.expand("one.pdf", one, settings)[0]) == 1


def test_electricity_and_gas_of_the_worked_example():
    """Factory A in GP/ST/No.44/2024 (Pind. 1/2026) with its gas: 29,964.41 + 18,237.79 = 48,202.19 GJ."""
    gas = [{**d, "id": d["id"] + 20} for d in truths("thermal-gas")]
    e = energy.report([*truths("electricity-factory"), *gas], "Peninsular Malaysia")
    assert [(k["name"], round(k["gj"], 3)) for k in e["kinds"]] == [("Electricity", Decimal("29964.406")), ("Natural gas", Decimal("18237.785"))]
    assert abs(e["gj"] - Decimal("48202.19")) < Decimal("0.01") and e["kwh"] == 8323446 and e["full"] and not e["problems"]
    assert abs(e["co2"] - (Decimal(8323446) * Decimal("0.740") / 1000 + Decimal("18237.785") * Decimal("0.0562"))) < Decimal("0.01")
    only = energy.report(gas, "Sabah")
    assert only["full"] and only["kwh"] == 0 and not only["older_factor"] and not only["reached"]


def test_steam_and_chilled_water_count_as_energy_but_have_no_carbon():
    e = energy.report([bill(1, "2025-01-01", "2025-01-31", "", thermal_usage="100 tonne"), bill(2, "2025-01-01", "2025-01-31", "", thermal_usage="1000 RTh"), bill(3, "2025-01-01", "2025-01-31", "", thermal_usage="10 kg")], "Sabah")
    assert e["gj"] == Decimal("277.71") + Decimal("12.66") + Decimal("0.45544") and e["co2"] == Decimal("0.45544") * Decimal("0.0632")
    assert [k["name"] for k in e["kinds"] if k["no_carbon"]] == ["Steam", "Chilled water"] and len(e["accounts"]) == 3
    said = dict((n, t) for t, n in energy.collect([bill(1, "2025-01-01", "2025-01-31", "", thermal_usage="500 m3"), bill(2, "2025-01-01", "2025-01-31", "5", thermal_usage="5 RTh"), bill(3, "2025-01-01", "2025-01-31", "", thermal_usage="many")])[1])
    assert "MMBtu" in said[1] and "Clear the one" in said[2] and "no energy use" in said[3]


@pytest.mark.parametrize("value, page, status", [
    ("1,520 mmbtu", ["Total quantity used 1,520 MMBtu"], "Verified"), ("1520 MMBtu", ["Energy charge 1,520 MMBtu 52.35 79,572.00"], "Verified"), ("79572 MMBtu", ["Energy charge 1,520 MMBtu 52.35 79,572.00"], "Needs review"),
    ("2100 MMBtu", ["Contract quantity per month 2,100 MMBtu"], "Needs review"), ("52.35 MMBtu", ["RM 52.35/MMBtu"], "Needs review"), ("41250 RTh", ["Usage 41,250 RT-hr"], "Verified"), ("180 RTh", ["Contract capacity 180 RT"], "Needs review"),
    ("812.4 tonne", ["Steam used 812.4 MT"], "Verified"), ("812.4 tonne", ["Weight 812.4 MT"], "Needs review"), ("487.4 tonne", ["Steam", "Condensate returned 487.4 tonne"], "Needs review"),
    ("14 kg", ["LPG 14 kg"], "Verified"), ("14 kg", ["Rice 14 kg"], "Needs review"), ("1520", ["1,520 MMBtu"], "Needs review"), ("1520 MMBtu", ["nothing"], "Needs review"), ("", ["1,520 MMBtu"], "Not found")])
def test_only_the_gas_steam_or_cooling_used_is_verified(value, page, status):
    assert check("thermal_usage", normalise("thermal_usage", value, True), lines(*page), True).status == status


@pytest.mark.parametrize("kwh, heat, page, kept", [
    ("2000", "2000 kWh", "Total 2,000 kWh", ("2000", "")), ("", "25 m3", "Water used 25 m3", ("", "")), ("", "25 m3", "Gas used 25 m3", ("", "25 m3")), ("", "1520", "Used 1,520 MMBtu", ("", "1520 MMBtu")),
    ("1520", "1520 MMBtu", "Used 1,520 MMBtu", ("", "1520 MMBtu")), ("2000", "2000 MMBtu", "Total 2,000 kWh", ("2000", "")), ("300", "", "300 kWh", ("300", ""))])
def test_a_bill_has_one_kind_of_energy(kwh, heat, page, kept):
    details = {"usage_kwh": kwh, "thermal_usage": heat}
    _one_energy(details, lines(page))
    assert (details["usage_kwh"], details["thermal_usage"]) == kept


def test_the_page_and_excel_with_gas_and_steam(client):  # noqa: F811
    store_bills(client.store, [*truths("electricity-factory"), *({**d, "id": d["id"] + 20} for d in truths("thermal-gas")), *({**d, "id": d["id"] + 40} for d in truths("thermal-steam"))])
    page = client.get("/energy").text
    assert "Electricity, Natural gas, Steam, Jan 2025" in page and "without steam" in page and "1.055 GJ" in page and "Thermal GJ" in page
    book = load_workbook(io.BytesIO(client.get("/export.xlsx").content))
    rows = [dict(zip(list(book["Energy by bill"].values)[0], r)) for r in list(book["Energy by bill"].values)[1:]]
    gas = next(r for r in rows if r["Energy type"] == "Natural gas")
    assert len(rows) == 36 and gas["Unit"] == "MMBtu" and abs(gas["Energy (GJ)"] - 1520 * 1.055) < 0.001 and gas["Grid factor (tCO2e/MWh)"] is None
    assert next(r for r in rows if r["Energy type"] == "Steam")["Carbon (tCO2e)"] is None


@pytest.mark.parametrize("page, demand, proof", [
    (["M 7165 6,428 6,475 47 kW 15454"], "47", "6,475 - 6,428 = 47 kW"), (["Maximum demand 1,675 kW"], "1675", ""), (["Kehendak Maksimum 94 kW 30.30 2,848.20"], "94", ""),
    (["Beban Diisytiharkan 366.00 kW", "Kehendak Maksima Tertinggi 260.00 kW"], "", ""), (["M 1 853,000 855,000 2,000 kWh"], "", ""), (["M 1 6,428 6,475 48 kW"], "", ""),
    (["M 1 100 147 47 kW", "M 2 200 230 30 kW"], "", ""), (["Maximum demand RM 30.30/kW"], "", ""), (["Capacity charge 1,675 kW 29.43 49,295.25"], "", ""), ([], "", "")])
def test_the_maximum_demand_from_the_page(page, demand, proof):
    assert printed_demand(lines(*page)) == (demand, proof)


@pytest.mark.parametrize("said", ["", "260.00", "6475"])
def test_a_wrong_demand_gives_way_to_the_meter_row(settings, ollama, monkeypatch, said):
    from fake_ollama import BILL, BILL_DETAILS
    from hesb_lens import ocr, pipeline
    from hesb_lens.ai import LocalAI
    page = lines("TENAGA NASIONAL BERHAD", "Kehendak Maksima Tertinggi 260.00 kW", "M 7165 6,428 6,475 47 kW 15454", "Jumlah 187.85")
    monkeypatch.setattr(ocr, "read_page", lambda image: (image, list(page)))
    ollama.replies = [lambda body: {**BILL_DETAILS, "maximum_demand": said} if "account_number" in str(body["format"]) else BILL]
    f = pipeline.read_document("a.png", (SAMPLES / "receipt.png").read_bytes(), settings, LocalAI(settings))["fields"]["maximum_demand"]
    assert (f["value"], f["status"]) == ("47", "Verified") and "6,475 - 6,428 = 47 kW" in f["reason"]


def two_pages(ollama, settings, monkeypatch, page, details, bill=None):
    """Read a bill of two photographed pages. Returns (fields, questions to the AI, how often the print was read again)."""
    from fake_ollama import BILL
    from hesb_lens import ocr, pipeline
    from hesb_lens.ai import LocalAI
    from PIL import Image
    again = []
    monkeypatch.setattr(pipeline.ingest, "pages", lambda *a: ([(Image.new("RGB", (900, 1200), "white"), None)] * 2, 2))
    monkeypatch.setattr(ocr, "read_page", lambda image: (image, [dict(x) for x in page]))
    monkeypatch.setattr(ocr, "read_again", lambda image: again.append(1) or [dict(x) for x in page])
    ollama.replies = [lambda body: details if "account_number" in str(body["format"]) else bill or BILL]
    fields = pipeline.read_document("a.pdf", b"", settings, LocalAI(settings))["fields"]
    return fields, ["details" if "account_number" in str(r["format"]) else "page" for r in ollama.requests], len(again)


def test_the_later_pages_of_a_bill_are_only_asked_for_details(settings, ollama, monkeypatch):
    from fake_ollama import BILL, BILL_DETAILS
    page = lines("CONTOH TENAGA SDN BHD", "Jumlah 187.85")
    fields, asked, _ = two_pages(ollama, settings, monkeypatch, page, BILL_DETAILS)
    assert asked == ["page", "details", "details"] and fields["total"]["value"] == "187.85"
    ollama.requests.clear()
    _, asked, _ = two_pages(ollama, settings, monkeypatch, page, BILL_DETAILS, {**BILL, "number": ""})  # the second page may have it
    assert asked == ["page", "page", "details", "details"]


def test_the_print_of_a_bill_is_read_again_only_when_something_important_is_open(settings, ollama, monkeypatch):
    from fake_ollama import BILL
    details = {"account_number": "210097", "tariff": "B:Perdagangan", "period_start": "01/03/2025", "period_end": "31/03/2025", "usage_kwh": 7952, "thermal_usage": "",
               "maximum_demand": 130, "previous_balance": 0, "current_charges": 4311.99, "due_date": "01/05/2025"}
    bill = {**BILL, "seller": "TENAGA NASIONAL BERHAD", "date": "01/04/2025", "number": "000843687790", "total": 4312.00, "subtotal": 99.99,
            "items": [{"description": "Tenaga", "quantity": 1, "unit_price": 2, "amount": 3}]}
    page = lines("TENAGA NASIONAL BERHAD", "Tarikh Bil 01.04.2025", "No. Invois 000843687790", "No. Akaun 210097", "Tarif B:Perdagangan", "Tempoh Bil 01.03.2025 - 31.03.2025",
                 "Jumlah Penggunaan 7,952 kWh", "M 1 6,428 6,558 130 kW", "Baki Terdahulu 0.00", "Caj Semasa 4,311.99", "Bayar Sebelum 01.05.2025", "Jumlah Perlu Dibayar RM 4,312.00")
    fields, asked, again = two_pages(ollama, settings, monkeypatch, page, details, bill)
    assert {k: f["status"] for k, f in fields.items() if f["status"] != "Verified"}.keys() <= {"address", "subtotal", "tax", "thermal_usage", "number"}, fields
    assert again == 0 and asked == ["page", "details"]  # the first page proves every detail
    ollama.requests.clear()
    _, _, again = two_pages(ollama, settings, monkeypatch, page, {**details, "usage_kwh": 7592}, bill)
    assert again == 2
    ollama.requests.clear()
    _, _, again = two_pages(ollama, settings, monkeypatch, page, {**details, "tariff": "C1 Perdagangan"}, bill)  # an open tariff keeps a bill in review
    assert again == 2


# The layout of the national electricity company since July 2025, as in its "Guide to Electricity Tariff".
SINCE_2025 = ["TARIKH BIL NO. AKAUN", "14.09.2025 210098765432", "TEMPOH BIL JENIS BACAAN", "15.08.2025 - 14.09.2025 Bacaan Sebenar", "BAYARAN BAGI TEMPOH 14.08.2025 - 14.09.2025", "kWh 711 600 764 711 671 625",
              "Purata Penggunaan Anda : 680 kWh", "Jumlah Penggunaan Anda kWh 600 25 625", "Tenaga (RM0.2703/kWh) RM 162.18 6.76 168.94", "AFA (343kWh, -RM0.0145/kWh) mulai 01/08/25 RM -4.77 -0.20 -4.97",
              "Kadar AFA bagi tempoh:", "1.08.2025 - 31.08.2025:", "untuk penggunaan bulanan melebihi 600kWh", "Bil Terdahulu RM 273.95 14.08.2025"]
METER = "M 12345678 21,625 22,250 625 kWh"


@pytest.mark.parametrize("page", [SINCE_2025, [*SINCE_2025, METER]])
def test_only_the_total_is_verified_on_a_bill_since_july_2025(page):
    page = lines(*page)
    assert check("usage_kwh", "625", page, True).status == "Verified"
    assert not [n for n in ("600", "25", "343", "711", "764", "671", "680", "21625", "22250") if check("usage_kwh", n, page, True).status == "Verified"]
    assert check("period_start", "2025-08-15", page, True).status == "Verified" and check("period_end", "2025-08-31", page, True).status == "Needs review" and check("period_start", "2025-08-14", page, True).status == "Needs review"
    assert check("previous_balance", "273.95", page, True).status == "Needs review"


def test_the_due_date_of_the_paper_bill():
    page = lines("Amaun Bayar Sebelum", "Tunggakan RM 0.00", "Caj Semasa RM 237.94", "Penggenapan RM 0.01", "Jumlah Bil RM 237.95 14.10.2025", "Bayaran Akhir RM 273.95 23.08.2025")
    assert check("due_date", "2025-10-14", page, True).status == "Verified" and check("due_date", "2025-08-23", page, True).status == "Needs review"


def test_the_meter_row_in_kwh():
    assert printed_usage(lines(METER)) == ("625", "22,250 - 21,625 = 625 kWh") and printed_usage(lines(METER, METER)) == ("625", "22,250 - 21,625 = 625 kWh")
    for page in ([METER, "M 2 100 300 200 kWh"], ["M 1 21,625 22,250 652 kWh"], [METER, "M 2 100 300 201 kWh"], ["Total 625 kWh"], []):
        assert printed_usage(lines(*page)) == ("", "")


@pytest.mark.parametrize("bill, said, status", [(1, "342", "Verified"), (1, "300", "Verified"), (1, "", "Verified"), (3, "600", "Verified"), (3, "625", "Verified"), (5, "7,942", "Verified"), (5, "", "Verified")])
def test_a_wrong_kwh_of_the_ai_is_replaced_by_the_meter_row(bill, said, status, settings):
    with open(SAMPLES / "electricity-2025.csv", encoding="utf-8") as f:
        truth = list(csv.DictReader(f))[bill - 1]
    with zipfile.ZipFile(SAMPLES / "electricity-2025.zip") as z:
        data = z.read(truth["file"])

    class AI:
        calls = []

        def read_page(self, image, other_size=False, want=None):
            return {**{k: truth.get(k, "") for k in PAGE_FIELDS}, "doc_type": "utility_bill", "currency": "MYR", "items": []}

        def read_utility(self, image):
            return {k: truth[k] for k in UTILITY_FIELDS} | {"usage_kwh": said}

    found = read_document(truth["file"], data, settings, AI())["fields"]["usage_kwh"]
    assert (found["value"], found["status"]) == (truth["usage_kwh"], status), found


def test_a_number_that_is_no_amount_does_no_harm():
    assert check("usage_kwh", "2000", lines("M 1 853,000 855,000 2,000 kWh 1,23,4", "x 0,,1 5,5,5 kWh 7"), True).status == "Verified"


def test_the_periods_of_prices_do_not_split_a_bill(settings):
    one = pdf("Tempoh Bil 15.08.2025 - 14.09.2025 kWh", "AFA 01.08.2025 - 31.08.2025 Tempoh Bil 15.08.2025 - 14.09.2025")
    assert len(ingest.expand("one.pdf", one, settings)[0]) == 1
    two = pdf("Tempoh Bil 15.08.2025 - 14.09.2025 kWh", "AFA 01.08.2025 - 31.08.2025", "Harga 01.09.2025 - 30.09.2025 Tempoh Bil 15.09.2025 - 14.10.2025")
    assert ingest.expand("two.pdf", two, settings)[0][-1].name.endswith("15-09-2025 to 14-10-2025.pdf")
    paid = pdf("Tempoh Bil 15.08.2025 - 14.09.2025 kWh", "Tempoh Bil 15.09.2025 - 14.10.2025 Bayaran terakhir 15.08.2025 - 14.09.2025")
    assert len(ingest.expand("paid.pdf", paid, settings)[0]) == 2


def test_the_report_to_print(client):  # noqa: F811
    assert "No approved energy bill" in client.get("/energy/report").text and "energy report to print" not in client.get("/reports").text
    store_bills(client.store, [*truths("electricity-factory"), *({**d, "id": d["id"] + 20} for d in truths("thermal-gas")), *({**d, "id": d["id"] + 40} for d in truths("thermal-steam"))])
    months = [f"2025-{n:02d}" for n in range(1, 13)]
    client.post("/energy/production", data={"unit": "tonne", "month": months, "quantity": ["1000"] * 11 + [""]})
    text = client.get("/energy/report").text
    e = energy.report([*truths("electricity-factory"), *truths("thermal-gas"), *truths("thermal-steam")], "Peninsular Malaysia", {m: Decimal(1000) for m in months[:11]})
    for shown in ("Jan 2025 to Dec 2025", "8,323,446", "29,964.41", "18,237.79", f"{e['gj']:,.2f}", f"{e['co2']:,.2f} tCO₂e", f"{energy.few_digits(e['sec'])} GJ per tonne", "11,000 tonne made, 11 of 12 months", "at or above the limit", "Without steam", "not a legal decision"):
        assert shown in text, shown
    assert text.count("01/01/2025 to 31/01/2025") == 3 and "not complete" not in text and "Still to check" not in text
    assert "/energy/report?last=2025-12" in client.get("/energy").text and "energy report to print" in client.get("/reports").text


def test_the_report_says_what_is_missing(client):  # noqa: F811
    bills = [bill(n, f"2025-{n:02d}-01", f"2025-{n:02d}-28", "1000") for n in range(1, 6)]
    store_bills(client.store, [*bills, bill(6, "2025-08-01", "2025-08-28", "9000"), bill(7, "", "", "5"), bill(8, "2025-02-01", "2025-02-28", "1000")])
    with client.store.connect() as c:
        c.execute("UPDATE documents SET state='ready' WHERE id=5")
    text = client.get("/energy/report").text
    assert "1 bill is not approved yet" in text and "not complete" in text and "no bill for Sep 2024" in text and "cannot be decided yet" in text
    assert "Document 7 has no clear billing period" in text and "counted once" in text and "No production was entered" in text and "times the normal use" in text
    before = client.get("/energy/report?last=2025-04").text
    assert "May 2024 to Apr 2025" in before and "normal use" not in before and "Document 7" in before


def test_bills_of_sabah_and_sarawak():
    page = lambda *texts: [{"text": t, "page": 0, "box": [0, 0, 1, 1]} for t in texts]
    sabah = page("Tarikh / Bacaan 27.09.21 25.10.21", "98862520 1 28.09.21 25.10.21 73,302.00 74,051.00 749.00 kWh")
    ask = lambda name, value, lines: check(name, value, lines, True).status
    assert ask("period_start", "2021-09-28", sabah) == ask("period_end", "2021-10-25", sabah) == "Verified"
    assert ask("period_start", "2021-09-27", sabah) == "Needs review"
    assert ask("period_start", "2021-09-28", page("1 28.09.21 25.10.21 73,302.00 74,051.00 740.00 kWh")) == "Needs review"
    sarawak = page("SUMMARY OF CHARGES AMOUNT (RM)", "Balance Carried Forward 452.42", "Payment - Thank You -250.00", "Current Month Charges 252.24", "TOTAL AMOUNT DUE BEFORE ROUNDING 454.66")
    assert ask("previous_balance", "452.42", sarawak) == "Verified"
    from hesb_lens import proof, strict
    assert proof.printed_sums(sarawak) == {Decimal("454.66")}
    assert strict.doubt("seller", "SYARIKAT SESCO BERHAD", page("SYARIKAT SESCO BERHAD (672931-A) sarawakenergy"), (0,), lambda: []) == ("", "")


def test_the_front_page_and_the_overview_show_energy(client):  # noqa: F811
    for url in ("/", "/overview"):
        page = client.get(url).text
        assert "Add electricity, gas, steam or chilled water bills" in page and "kWh in 12 months" not in page
    store_bills(client.store, truths("electricity-factory")[:2])
    with client.store.connect() as c:
        c.execute("UPDATE documents SET state='ready'")
    assert "2 energy bills are not approved yet" in client.get("/overview").text
    client.store.approve_ready()
    page = client.get("/overview").text
    assert "kWh in 12 months" in page and "2 of 12 months have a bill" in page and 'class="place"' in page
    for url in ("/", "/overview", "/energy"):
        assert client.get(url).status_code == 200


def test_the_bar_is_red_over_the_limit_and_each_folder_has_its_own(client):  # noqa: F811
    store = client.store
    store_bills(store, truths("electricity-factory"))
    for url in ("/overview", "/energy"):
        assert 'class="place over"' in client.get(url).text and "over the limit" in client.get(url).text
    assert 'ringchart small over' in client.get("/").text
    factory, office = store.save_folder("Factory A")[0], store.save_folder("Office")[0]
    store.move([d["id"] for d in store.documents(limit=99)[0]], factory)
    more = [{**d, "id": f"o{d['id']}"} for d in truths("electricity-office")]
    store_bills(store, more)
    store.move([d["id"] for d in store.documents(limit=99)[0] if d["folder_id"] != factory], office)
    assert [(p["folder"], p["level"], p["found"]) for p in store.energy_places()] == [("Factory A", "over", 12), ("Office", "", 12)]
    assert [p["folder"] for p in store.energy_places(office)] == ["Office"] and "Under 1%" in client.get("/overview").text
    client.get(f"/folders/{office}/open")
    page = client.get("/overview").text
    assert 'class="place over"' not in page and "39,757" in page


def test_the_bar_and_the_warning_always_agree():
    for share, level in (("0.79", ""), ("0.8", "near"), ("0.9999", "near"), ("1", "over"), ("1.3", "over")):
        kwh = str(int(energy.LIMIT_GJ * Decimal(share) / 12 / energy.GJ_PER_KWH))
        docs = [bill(n, f"2025-{n:02d}-01", f"2025-{n:02d}-28", kwh) for n in range(1, 13)]
        warning = energy.limit_warning(docs)
        assert energy.used_in_a_year(docs)["level"] == level == (warning["level"] if warning else "")
    assert energy.used_in_a_year([]) is None
    assert energy.used_in_a_year(docs, "2025-06")["found"] == 6 and energy.used_in_a_year(docs, "2024-06") is None
