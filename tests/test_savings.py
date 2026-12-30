"""Energy for each square metre of a building, and the energy-saving measures."""
import io
from decimal import Decimal as D

import pytest
from openpyxl import load_workbook
from test_app import client  # noqa: F401  (a fixture)
from test_energy import bill, store_bills, truths

from hesb_lens import energy, savings

GRID = "Peninsular Malaysia"
LED = {"description": "LED lamps", "category": "Equipment", "type": "Lighting", "status": "Proposed", "cost": "12,000", "quantity": "10000", "unit": "kWh"}


def year(kwh="1000", cost="500.00", months=12, first=1):
    return [bill(first + n, f"2025-{n + 1:02d}-01", f"2025-{n + 1:02d}-28", kwh, current_charges=cost) for n in range(months)]


@pytest.mark.parametrize("kind,edges", [("office", (90, 110, 160, 200)), ("cooled", (190, 240, 340, 420))])
def test_the_stars_of_the_energy_commission(kind, edges):
    """The limits in GJ are the kWh of the same table, and the limit itself still belongs to the better group."""
    e = energy.report(year(), GRID)  # 12,000 kWh
    for stars, edge in zip((5, 4, 3, 2), edges):
        assert energy.STARS[kind][5 - stars] == edge * energy.GJ_PER_KWH
        at, over = (energy.intensity(e, D(12000) / D(edge + more), kind) for more in (D("-0.001"), D("0.001")))
        assert (at["stars"], over["stars"]) == (stars, stars - 1)
        assert over["less"] == pytest.approx(D("0.001") * over["area"], rel=D("0.01"))


def test_no_stars_without_twelve_months_or_for_other_buildings():
    assert energy.intensity(energy.report(year(months=11), GRID), D(100), "office")["stars"] == 0
    b = energy.intensity(energy.report(year(), GRID), D(100), "other")
    assert b["stars"] == 0 and b["kwh"] == 120 and b["gj"] == D("0.432") and b["months"]["2025-03"] == 10 and not b["small"]
    assert energy.intensity(energy.report([], GRID), D(100), "office") is None and energy.intensity(energy.report(year(), GRID), D(0), "office") is None


def test_the_floor_area_on_the_page_in_the_report_and_in_excel(client):  # noqa: F811
    store_bills(client.store, year())
    assert "Type the floor area" in client.get("/energy").text
    client.post("/energy/building", data={"area": "100", "kind": "office"})
    page = client.get("/energy").text
    assert "<b>120</b> kWh per m²" in page and "3 of 5 stars" in page and "1,000 kWh less" in page and "8,000 m² or more" in page
    assert "120.0 kWh per m²" in client.get("/energy/report").text
    for wrong in ("abc", "-5", "0"):
        assert "problem=2" in client.post("/energy/building", data={"area": wrong, "kind": "office"}, follow_redirects=False).headers["location"]
    assert client.store.buildings()[0]["area"] == 100 and "floor area was not a clear number" in client.get("/energy?problem=2").text
    row = list(load_workbook(io.BytesIO(client.get("/export.xlsx").content))["Buildings"].values)[1]
    assert row[2] == 100 and row[6] == 120 and row[7] == 3
    client.post("/energy/building", data={"area": "", "kind": "office"})
    assert not client.store.buildings() and "Buildings" not in load_workbook(io.BytesIO(client.get("/export.xlsx").content)).sheetnames


def test_every_folder_is_its_own_building(client):  # noqa: F811
    store = client.store
    a, b = (store.save_folder(n)[0] for n in ("Block A", "Block B"))
    store_bills(store, [*year(), *year("3000", first=13)])
    store.move(list(range(1, 13)), a), store.move(list(range(13, 25)), b)
    store.save_building(a, "100", "office"), store.save_building(b, "100", "office")
    page = client.get("/energy").text
    assert page.index("360</b> kWh") < page.index("120</b> kWh") and 'action="/energy/building"' not in page
    client.post("/energy/building", data={"area": "5", "kind": "office"})
    assert store.buildings()[a]["area"] == 100 and 0 not in store.buildings()  # all folders together are no building
    client.cookies.set("folder", str(a))
    assert "360</b> kWh" not in client.get("/energy").text
    store.delete_folder(a)
    assert list(store.buildings()) == [b]


def test_payback_money_and_carbon(client):  # noqa: F811
    store_bills(client.store, year())  # RM 0.50 for each kWh
    assert client.post("/energy/measures", data=LED, follow_redirects=False).status_code == 303
    m = client.store.savings(None, GRID, "MYR")["rows"][0]
    assert (m["gj"], m["money"], m["estimated"], m["co2"]) == (36, 5000, True, D("7.4")) and m["payback"] == D("2.4")
    client.post("/energy/measures", data={**LED, "id": "1", "money": "4000"})
    s = client.store.savings(None, GRID, "MYR")
    assert len(s["rows"]) == 1 and s["rows"][0]["payback"] == 3 and not s["rows"][0]["estimated"]
    client.post("/energy/measures", data={**LED, "description": "Switch off at night", "category": "Operation", "type": "Awareness programme", "cost": "0", "money": "500", "quantity": "1000", "status": "Completed", "completed": "2025-06", "measured": "1"})
    client.post("/energy/measures", data={**LED, "description": "New chiller", "type": "Chiller", "cost": "", "status": "Rejected", "reason": "Too <b>expensive</b>"})
    s = client.store.savings(None, GRID, "MYR")
    assert [m["status"] for m in s["rows"]] == ["Proposed", "Completed", "Rejected"] and s["todo"]["money"] == 4000 and s["done"]["payback"] == 0 and s["rows"][2]["payback"] is None
    page, printed, first = client.get("/energy/measures").text, client.get("/energy/report").text, client.get("/energy").text
    assert "3.0 years" in page and "At once" in page and "Too &lt;b&gt;expensive" in page
    assert "Completed measures" in printed and "Jun 2025" in printed and "Measured" in printed and "Rejected because" in printed
    assert "MYR 4,000" in first and "MYR 500" in first
    rows = list(load_workbook(io.BytesIO(client.get("/export.xlsx").content))["Saving measures"].values)
    assert len(rows) == 4 and rows[1][5] == 12000 and rows[1][8] == 36 and rows[1][11] == 3
    client.post("/energy/measures/1/delete")
    assert len(client.store.measures()) == 2


@pytest.mark.parametrize("change,said", [({"description": " "}, "Describe"), ({"cost": "abc"}, "cost is not a clear number"), ({"quantity": "-5"}, "energy saved is not"), ({"status": "Rejected"}, "Say why"),
                                         ({"status": "Completed"}, "month"), ({"status": "Completed", "completed": "2025-13"}, "month"), ({"unit": "m3"}, "lists"), ({"id": "77"}, "nothing was saved")])
def test_a_wrong_form_is_not_stored_and_keeps_the_words(client, change, said):  # noqa: F811
    r = client.post("/energy/measures", data={**LED, "description": "My words", **change})
    assert r.status_code == 400 and said in r.text and not client.store.measures() and (change.get("description") or "My words" in r.text)
    assert change.get("cost", "") in r.text


def test_measures_belong_to_a_place(client):  # noqa: F811
    store = client.store
    a, b = (store.save_folder(n)[0] for n in ("Block A", "Block B"))
    store_bills(store, year())
    store.move(list(range(1, 13)), a)
    assert "Choose the folder" in client.post("/energy/measures", data=LED).text
    client.post("/energy/measures", data={**LED, "folder": str(a)}), client.post("/energy/measures", data={**LED, "folder": str(b)})
    both = store.savings(None, GRID, "MYR")["rows"]
    assert {m["folder"]: m["money"] for m in both} == {"Block A": 5000, "Block B": None}  # no bill, so no price
    assert len(store.measures(a)) == 1
    store.delete_folder(a)
    assert len(store.measures()) == 2 and store.measures(0)


def test_a_saving_that_is_larger_than_the_use_is_pointed_out():
    e = energy.report(year(), GRID)
    m = {**savings.BLANK, "id": 1, "folder": "", "quantity": "7000"}
    see = lambda *some, e=e: savings.look(list(some), lambda _: e, GRID, "MYR")["warnings"]
    assert not see(m) and "only 43 GJ" in see(m, {**m, "id": 2})[0]
    assert not see(m, {**m, "id": 2, "status": "Rejected"}) and not see({**m, "quantity": "13000"}, e=energy.report(year(months=3), GRID))


def test_steam_has_energy_and_money_but_no_carbon():
    e = energy.report(truths("thermal-steam"), GRID)
    s = savings.look([{**savings.BLANK, "id": 1, "folder": "", "quantity": "10", "unit": "tonne"}], lambda _: e, GRID, "MYR")
    m = s["rows"][0]
    assert m["gj"] == D("27.771") and m["co2"] is None and m["money"] > 0 and s["no_carbon"] == ["steam"]
    assert savings.look([], lambda _: e, GRID, "MYR")["todo"]["payback"] is None and savings.prices(e, "SGD") == {}


def test_a_database_of_7_24_opens_and_can_go_back(client, settings):  # noqa: F811
    with client.store.connect() as c:
        c.executescript("DROP TABLE building; DROP TABLE measures;")
    from hesb_lens.db import Store
    assert Store(settings.data_dir).measures() == []
