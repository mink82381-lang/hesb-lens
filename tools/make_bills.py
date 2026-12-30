"""Draws sample electricity, gas, chilled water and steam bills, twelve months of each. All suppliers and customers, every price and every amount are invented.

The energy figures of the factory are the electricity figures of "Factory A", the worked example that the Energy Commission printed in
GP/ST/No.44/2024 (Pind. 1/2026): 8,323,446 kWh = 29,964.41 GJ in 2025. Its gas bills have the gas of the same example: 17,287 MMBtu = 18,237.79 GJ. So the total on the Energy page can be compared with an official answer.
The bills of the office are harder: Malay words, a small photo, meter readings, blocks, an average, and periods that start on the 16th.

    python tools/make_bills.py FONT.ttf BOLD.ttf [output folder]

Every bill says SAMPLE. A score on these bills says nothing about real bills: they were drawn by the people who wrote the reader.
"""
import csv
import io
import sys
import zipfile
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT, BOLD = (sys.argv[1:3] + ["arial.ttf", "arialbd.ttf"])[:2] if len(sys.argv) > 2 else ("arial.ttf", "arialbd.ttf")
OUT = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(__file__).resolve().parent.parent / "samples"
FACTORY = [797400, 649314, 550682, 668803, 665536, 777885, 512765, 778102, 797638, 633583, 754398, 737340]
GAS = [1520, 1275, 1311, 1713, 1955, 1058, 1573, 1083, 1482, 1278, 1211, 1828]
COOLING = [41250, 38640, 43980, 44720, 46130, 43310, 44560, 43875, 41990, 42460, 39730, 38215]
STEAM = [812.4, 744.9, 836.2, 798.5, 851.7, 779.3, 820.6, 843.1, 801.8, 829.4, 768.2, 733.6]
OFFICE = [3184, 2967, 3412, 3528, 3695, 3477, 3560, 3391, 3244, 3318, 3105, 2876]
FIELDS = ("seller", "date", "number", "account_number", "tariff", "period_start", "period_end", "usage_kwh", "thermal_usage", "maximum_demand", "previous_balance", "current_charges", "due_date", "total")
sen = lambda x: Decimal(x).quantize(Decimal("0.01"), ROUND_HALF_UP)
five = lambda x: (x / Decimal("0.05")).quantize(Decimal(1), ROUND_HALF_UP) * Decimal("0.05")
rm = lambda x: f"{x:,.2f}"
day = lambda d: d.strftime("%d/%m/%Y")


class Page:
    def __init__(self, colour: str):
        self.image, self.colour = Image.new("RGB", (1240, 1754), "#fdfdfb"), colour
        self.pen, self.fonts = ImageDraw.Draw(self.image), {}

    def text(self, x, y, text, size=24, bold=False, fill="#23262b", anchor="la"):
        font = self.fonts.setdefault((size, bold), ImageFont.truetype(BOLD if bold else FONT, size))
        self.pen.text((x, y), str(text), fill, font, anchor=anchor)

    def bar(self, y, text):
        self.pen.rectangle((70, y, 1170, y + 44), fill=self.colour)
        self.text(86, y + 9, text, 23, True, "#ffffff")

    def row(self, y, cells, bold=False, line=True):
        """cells: (x, text), right aligned when x is negative"""
        for x, text in cells:
            self.text(abs(x), y, text, 22, bold, anchor="ra" if x < 0 else "la")
        if line:
            self.pen.line((70, y + 36, 1170, y + 36), fill="#d5d8dc")


def factory(n: int) -> tuple[Image.Image, dict]:
    kwh, start = FACTORY[n], date(2025, n + 1, 1)
    end = (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    hours, kw = (end - start).days * 24 + 24, None
    kw = round(kwh / hours / 0.64)
    lines = [("Energy charge", f"{kwh:,} kWh", "0.2983", sen(kwh * Decimal("0.2983"))), ("Capacity charge", f"{kw:,} kW", "29.43", sen(kw * Decimal("29.43"))),
             ("Network charge", f"{kw:,} kW", "59.84", sen(kw * Decimal("59.84"))), ("Retail charge", "1 month", "200.00", Decimal("200.00"))]
    before = sum(x[3] for x in lines)
    lines.append(("Renewable energy fund 1.6%", "", "", sen(before * Decimal("0.016"))))
    current = sum(x[3] for x in lines)
    issued, due, number, total = end + timedelta(days=3), end + timedelta(days=33), f"SPE-2025{n + 1:02d}-70418", five(current)
    p = Page("#23527c")
    p.text(70, 60, "SAMPEL PUTRA ENERGY SDN BHD", 34, True), p.text(70, 106, "8, PERSIARAN CONTOH, 50480 KUALA LUMPUR", 21), p.text(1170, 66, "SAMPLE BILL", 26, True, "#b23a3a", "ra")
    p.text(1170, 106, "NOT A REAL BILL", 20, False, "#b23a3a", "ra")
    p.bar(170, "ELECTRICITY BILL")
    for i, (a, b, c, d) in enumerate((("Customer", "FACTORY A (EXAMPLE)", "Bill No.", number), ("Address", "LOT 7, KAWASAN PERINDUSTRIAN CONTOH", "Bill Date", day(issued)),
                                      ("Account No.", "2100 4471 9035", "Billing Period", f"{day(start)} - {day(end)}"), ("Tariff", "Medium Voltage General", "Due Date", day(due)))):
        p.row(236 + i * 44, ((80, a), (230, b), (720, c), (-1160, d)))
    p.bar(440, "ENERGY USED")
    p.row(500, ((80, "Total energy used"), (-1160, f"{kwh:,} kWh")), True), p.row(544, ((80, "Maximum demand"), (-1160, f"{kw:,} kW")))
    p.row(588, ((80, "Average energy used per day"), (-1160, f"{kwh / (hours / 24):,.0f} kWh")))
    p.bar(670, "CHARGES")
    p.row(730, ((80, "Description"), (-720, "Quantity"), (-920, "Rate (RM)"), (-1160, "Amount (RM)")), True)
    for i, (a, b, c, d) in enumerate(lines):
        p.row(774 + i * 44, ((80, a), (-720, b), (-920, c), (-1160, rm(d))))
    p.row(1020, ((80, "Current charges"), (-1160, rm(current))), True), p.row(1064, ((80, "Previous balance"), (-1160, "0.00"))), p.row(1108, ((80, "Rounding"), (-1160, rm(total - current))))
    p.bar(1180, "TOTAL AMOUNT DUE"), p.text(1160, 1188, f"RM {rm(total)}", 26, True, "#ffffff", "ra")
    p.text(70, 1660, "Drawn for testing HESB Lens. Energy figures: worked example in GP/ST/No.44/2024. Prices and names are invented.", 18, fill="#6d737b")
    return p.image, dict(zip(FIELDS, ("SAMPEL PUTRA ENERGY SDN BHD", issued.isoformat(), number, "210044719035", "Medium Voltage General", start.isoformat(), end.isoformat(),
                                      str(kwh), "", str(kw), "0.00", str(current), due.isoformat(), str(total))))


def office(n: int, reading: int, owed: Decimal) -> tuple[Image.Image, dict]:
    kwh, start = OFFICE[n], date(2025, n + 1, 16)
    end = (start + timedelta(days=31)).replace(day=15)
    days, first = (end - start).days + 1, 1500
    lines = [("Tenaga: Blok 1", first, "0.2703"), ("Tenaga: Blok 2", kwh - first, "0.2703"), ("Kapasiti", kwh, "0.0883"), ("Rangkaian", kwh, "0.1482")]
    amounts = [sen(q * Decimal(r)) for _, q, r in lines]
    current = sum(amounts) + Decimal("20.00")
    issued, due, number, total = end + timedelta(days=2), end + timedelta(days=32), f"TC{start:%y%m}-338206", five(current + owed)
    p = Page("#0f6b5c")
    p.text(70, 60, "TENAGA CONTOH UTARA SDN BHD", 32, True), p.text(70, 104, "21, JALAN CONTOH 5, 05000 ALOR SETAR, KEDAH", 21)
    p.bar(170, "BIL ELEKTRIK (CONTOH SAHAJA, BUKAN BIL SEBENAR)")
    for i, (a, b) in enumerate((("Nama", "PEJABAT CONTOH"), ("No. Akaun", "220093175508"), ("No. Bil", number), ("Tarikh Bil", day(issued)), ("Tempoh Bil", f"{day(start)} - {day(end)} ({days} hari)"),
                                ("Tarif", "Voltan Rendah Am"))):
        p.row(236 + i * 44, ((80, a), (-1160, b)))
    p.bar(530, "BACAAN METER")
    p.row(590, ((80, "No. Meter"), (-520, "Dahulu"), (-740, "Semasa"), (-960, "Kegunaan"), (-1160, "Unit")), True)
    p.row(634, ((80, "M 40718822"), (-520, reading), (-740, reading + kwh), (-960, kwh), (-1160, "kWh")))
    p.row(678, ((80, "Purata penggunaan sehari"), (-960, f"{kwh / days:.2f}"), (-1160, "kWh")))
    p.bar(760, "CAJ")
    p.row(820, ((80, "Butiran"), (-640, "Kuantiti (kWh)"), (-860, "Kadar (RM)"), (-1160, "Amaun (RM)")), True)
    for i, ((a, q, r), amount) in enumerate(zip(lines, amounts)):
        p.row(864 + i * 44, ((80, a), (-640, f"{q:,}"), (-860, r), (-1160, rm(amount))))
    p.row(1040, ((80, "Peruncitan"), (-1160, "20.00")))
    p.row(1110, ((80, "Jumlah penggunaan"), (-1160, f"{kwh:,} kWh")), True), p.row(1154, ((80, "Caj semasa"), (-1160, rm(current))), True)
    p.row(1198, ((80, "Baki terdahulu"), (-1160, rm(owed)))), p.row(1242, ((80, "Pelarasan pembundaran"), (-1160, rm(total - current - owed))))
    p.bar(1310, "JUMLAH PERLU DIBAYAR"), p.text(1160, 1318, f"RM {rm(total)}", 26, True, "#ffffff", "ra")
    p.row(1380, ((80, "Bayar sebelum"), (-1160, day(due))))
    p.text(70, 1660, "Dilukis untuk menguji HESB Lens. Semua nama, bacaan dan harga adalah rekaan.", 18, fill="#6d737b")
    # A photo sent by phone: smaller, a little turned, a shadow on one side.
    image = p.image.resize((930, 1316), Image.LANCZOS)
    shade = Image.linear_gradient("L").rotate(90).resize(image.size).point(lambda v: 205 + v // 6)
    image = Image.composite(image, Image.new("RGB", image.size, "#6b665c"), shade)
    image = image.rotate((-1.4, 0.9, 1.6, -0.7)[n % 4], expand=True, fillcolor="#4c4a47", resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.6))
    return image, dict(zip(FIELDS, ("TENAGA CONTOH UTARA SDN BHD", issued.isoformat(), number, "220093175508", "Voltan Rendah Am", start.isoformat(), end.isoformat(), str(kwh), "", "",
                                    str(owed), str(current), due.isoformat(), str(total))))


def thermal(n: int, kind: str) -> tuple[Image.Image, dict]:
    """A bill for gas, chilled water or steam. Real ones could not be found, so this layout is a guess, and other numbers in the same unit are printed on purpose."""
    start = date(2025, n + 1, 1)
    end = (start + timedelta(days=31)).replace(day=1) - timedelta(days=1)
    seller, title, account, colour, unit, used, price, code, tariff = {
        "gas": ("SAMPEL GAS INDUSTRI SDN BHD", "NATURAL GAS BILL", "7700 1182 46", "#8a4b12", "MMBtu", Decimal(GAS[n]), Decimal("52.35"), "SGI", "Industrial Category F"),
        "cooling": ("CONTOH DINGIN DAERAH SDN BHD", "CHILLED WATER BILL", "CW-30551-08", "#125a7a", "RTh", Decimal(COOLING[n]), Decimal("0.3120"), "CDD", "District Cooling Standard"),
        "steam": ("WAP CONTOH UTILITI SDN BHD", "STEAM SUPPLY BILL", "ST 004 9127", "#5b3d78", "tonne", Decimal(str(STEAM[n])), Decimal("148.60"), "WCU", "Process Steam 10 bar")}[kind]
    volume, old = round(used * Decimal("26.42")), 1184200 + n * 41000
    detail = {"gas": (("Meter reading, previous (Sm3)", f"{old:,}"), ("Meter reading, current (Sm3)", f"{old + volume:,}"), ("Volume used", f"{volume:,} Sm3"), ("Contract quantity per month", "2,100 MMBtu")),
              "cooling": (("Contract capacity", "180 RT"), ("Minimum quantity", "30,000 RTh"), ("Average per day", f"{used / end.day:,.0f} RTh"), ("Supply temperature", "6.0 C")),
              "steam": (("Steam pressure", "10 bar"), ("Minimum quantity", "600 tonne"), ("Average per day", f"{used / end.day:,.1f} tonne"), ("Condensate returned", f"{used * Decimal('0.6'):,.1f} tonne"))}[kind]
    fixed = Decimal("350.00") if kind == "gas" else Decimal("8640.00") if kind == "cooling" else Decimal("1200.00")
    lines = [("Energy charge", f"{used:,} {unit}", f"{price}", sen(used * price)), ("Fixed monthly charge", "1 month", rm(fixed), fixed)]
    current = sum(x[3] for x in lines)
    issued, due, number, total = end + timedelta(days=4), end + timedelta(days=34), f"{code}-25{n + 1:02d}-1177", five(current)
    p = Page(colour)
    p.text(70, 60, seller, 34, True), p.text(70, 106, "3, JALAN CONTOH, 40150 SHAH ALAM, SELANGOR", 21), p.text(1170, 66, "SAMPLE BILL", 26, True, "#b23a3a", "ra"), p.text(1170, 106, "NOT A REAL BILL", 20, False, "#b23a3a", "ra")
    p.bar(170, title)
    for i, (a, b, c, d) in enumerate((("Customer", "FACTORY A (EXAMPLE)", "Bill No.", number), ("Address", "LOT 7, KAWASAN PERINDUSTRIAN CONTOH", "Bill Date", day(issued)),
                                      ("Account No.", account, "Billing Period", f"{day(start)} - {day(end)}"), ("Tariff", tariff, "Due Date", day(due)))):
        p.row(236 + i * 44, ((80, a), (230, b), (720, c), (-1160, d)))
    p.bar(440, "USE")
    p.row(500, ((80, "Total quantity used"), (-1160, f"{used:,} {unit}")), True)
    for i, (a, b) in enumerate(detail):
        p.row(544 + i * 44, ((80, a), (-1160, b)))
    p.bar(760, "CHARGES")
    p.row(820, ((80, "Description"), (-720, "Quantity"), (-920, "Rate (RM)"), (-1160, "Amount (RM)")), True)
    for i, (a, b, c, d) in enumerate(lines):
        p.row(864 + i * 44, ((80, a), (-720, b), (-920, c), (-1160, rm(d))))
    p.row(1000, ((80, "Current charges"), (-1160, rm(current))), True), p.row(1044, ((80, "Previous balance"), (-1160, "0.00"))), p.row(1088, ((80, "Rounding"), (-1160, rm(total - current))))
    p.bar(1160, "TOTAL AMOUNT DUE"), p.text(1160, 1168, f"RM {rm(total)}", 26, True, "#ffffff", "ra")
    p.text(70, 1660, "Drawn for testing HESB Lens. Prices, names and layout are invented.", 18, fill="#6d737b")
    return p.image, dict(zip(FIELDS, (seller, issued.isoformat(), number, account.replace(" ", ""), tariff, start.isoformat(), end.isoformat(), "", f"{used} {unit}", "", "0.00", str(current), due.isoformat(), str(total))))


# Bills in the layout that the national electricity company uses since July 2025, after the sample in its "Guide to Electricity Tariff" (www.mytnb.com.my/tariff, pages 27 to 29).
# (kind, first day, last day, kWh, kW, old meter reading, amount owed). The bill of July 2025 has two parts, the old and the new tariff.
NEW_LAYOUT = [("digital", date(2025, 6, 15), date(2025, 7, 14), 642, None, 20310, "0.00"), ("digital", date(2025, 7, 15), date(2025, 8, 14), 673, None, 20952, "0.00"),
              ("digital", date(2025, 8, 15), date(2025, 9, 14), 625, None, 21625, "251.35"), ("digital", date(2025, 9, 15), date(2025, 10, 14), 418, None, 22250, "0.00"),
              ("shop", date(2025, 8, 1), date(2025, 8, 31), 7942, 47, 873319, "0.00"), ("shop", date(2025, 9, 1), date(2025, 9, 30), 8042, 52, 881261, "4510.20"),
              ("paper", date(2025, 8, 15), date(2025, 9, 14), 588, None, 31204, "0.00"), ("paper", date(2025, 9, 15), date(2025, 10, 14), 731, None, 31792, "214.65")]
BM = ("Jan", "Feb", "Mac", "Apr", "Mei", "Jun", "Jul", "Ogos", "Sep", "Okt", "Nov", "Dis")


def new_layout(n: int) -> tuple[list, dict]:
    kind, start, end, kwh, kw, reading, owed = NEW_LAYOUT[n]
    home, days, dot, k = kind != "shop", (end - start).days + 1, lambda d: d.strftime("%d.%m.%Y"), Decimal
    july = start < date(2025, 7, 1)
    old = round(kwh * (date(2025, 7, 1) - start).days / days) if july else 0
    use, free = kwh - old, min(600 if home else 0, kwh - old)
    parts = lambda rate: (sen(free * k(rate)), sen((use - free) * k(rate)))
    first = round(use * k("0.55"))
    rows = [("Tenaga (RM0.2703/kWh)", *parts("0.2703")), (f"AFA ({first}kWh, -RM0.0145/kWh) mulai {start:01/%m/%y}", sen(-first * k("0.0145")), k("0.00")),
            (f"AFA ({use - first}kWh, -RM0.0110/kWh) mulai {end:01/%m/%y}", sen(-(use - first) * k("0.011")), k("0.00")),
            ("Kapasiti (RM0.0455/kWh)" if home else "Kapasiti (RM0.0883/kWh)", *parts("0.0455" if home else "0.0883")),
            ("Caj Rangkaian (RM0.1285/kWh)" if home else "Caj Rangkaian (RM0.1482/kWh)", *parts("0.1285" if home else "0.1482")), ("Caj Peruncitan", k("0.00"), k("10.00") if home else k("20.00"))]
    if home:
        rows.append(("Insentif Cekap Tenaga (-RM0.075/kWh)", *(-x for x in parts("0.075"))))
    a, b = sum(r[1] for r in rows), sum(r[2] for r in rows)
    taxes = (sen(b * k("0.08")) if home else sen((a + b) * k("0.08")), sen((a + b) * k("0.016")))
    old_rm = sen(old * k("0.3340"))
    current, owed = a + b + sum(taxes) + old_rm, k(owed)
    total, issued, due = five(current + owed), end, end + timedelta(days=30)
    account, number, tariff = ("210098765432" if home else "210011223344"), f"0012{n:02d}4567", "Domestik Am" if home else "Bukan Domestik Voltan Rendah Am"
    name = "PENGGUNA CONTOH" if home else "KEDAI CONTOH"
    foot = "Tenaga Nasional Berhad: susun atur sahaja. CONTOH, BUKAN BIL SEBENAR. Drawn for testing HESB Lens. All numbers are invented."
    three = lambda r: (r[1], r[2], r[1] + r[2])
    meter = [(f"{reading:,}", f"{reading + kwh:,}", f"{kwh:,}", "kWh")] + ([("6,428", f"{6428 + kw:,}", kw, "kW"), ("4,177", "4,293", 116, "kVARh")] if kw else [])
    truth = dict(zip(FIELDS, ("TENAGA NASIONAL BERHAD", issued.isoformat(), number, account, tariff, start.isoformat(), end.isoformat(), str(kwh), "", str(kw or ""), str(owed), str(current), due.isoformat(), str(total))))

    def table(p, y, x):  # x: right edges of the three columns
        p.row(y, ((x[0], "Jenis Caj"), (-x[2], "Tanpa ST"), (-x[3], "Dengan ST"), (-x[4], "Jumlah")), True)
        p.row(y + 40, ((x[0], "Jumlah Penggunaan Anda"), (-x[1], "kWh"), (-x[2], free), (-x[3], use - free), (-x[4], use)))
        for i, r in enumerate(rows, 2):
            p.row(y + 40 * i, ((x[0], r[0]), (-x[1], "RM"), *((-c, rm(v)) for c, v in zip(x[2:], three(r)))))
        y += 40 * (len(rows) + 2)
        p.row(y, ((x[0], "Caj Penggunaan Bulan Semasa"), (-x[1], "RM"), (-x[2], rm(a)), (-x[3], rm(b)), (-x[4], rm(a + b)))), p.row(y + 40, ((x[0], "Service Tax (8%)"), (-x[1], "RM"), (-x[4], rm(taxes[0]))))
        p.row(y + 80, ((x[0], "KWTBB (1.6%)"), (-x[1], "RM"), (-x[4], rm(taxes[1]))))
        p.row(y + 120, ((x[0], "Caj Semasa"), (-x[1], "RM"), (-x[4], rm(current))), True)
        return y + 190

    if kind == "paper":
        p = Page("#1d4f9c")
        p.bar(50, "BIL ELEKTRIK ANDA"), p.text(1160, 58, "CONTOH SAHAJA", 23, True, "#ffffff", "ra")
        for i, (l, v) in enumerate((("No. Akaun", account), ("No. Kontrak", "123456"), ("Deposit", "RM350.00"), ("No. Invois", number))):
            p.text(80, 110 + i * 34, l, 22), p.text(260, 110 + i * 34, f": {v}", 22)
        p.text(80, 260, name, 22), p.text(80, 290, "NO 1, JALAN CONTOH, 52100 KUALA LUMPUR", 22)
        p.text(80, 370, f"Jumlah Perlu Dibayar: RM{rm(total)}", 28, True), p.text(1100, 344, "Tarikh Bil", 21, anchor="ra"), p.text(1100, 372, dot(issued), 23, True, anchor="ra")
        p.text(700, 420, "Amaun", 21, anchor="ra"), p.text(1100, 420, "Bayar Sebelum", 21, anchor="ra")
        for i, (l, v, d) in enumerate((("Tunggakan", owed, ""), ("Caj Semasa", current, ""), ("Penggenapan", total - current - owed, ""), ("Jumlah Bil", total, dot(due)))):
            p.row(452 + i * 38, ((80, l), (300, "RM"), (-700, rm(v)), (-1100, d)))
        p.row(630, ((80, "Bil Terdahulu"), (300, "RM"), (-700, "205.40"), (-1100, dot(start - timedelta(days=1))))), p.row(668, ((80, "Bayaran Akhir"), (300, "RM"), (-700, "205.40"), (-1100, dot(start + timedelta(days=8))))) 
        p.text(80, 720, "Jenis Bacaan   Bacaan Sebenar", 22)
        p.row(770, ((80, "Tempoh Bil"), (260, f": {dot(start)} - {dot(end)} ({days} hari)"), (-1100, "Faktor Prorata"))), p.row(808, ((80, "Tarif"), (260, f": {tariff}"), (-1100, "1.00000")))
        y = table(p, 870, (80, 640, 800, 960, 1150))
        p.row(y, ((80, "No Meter"), (-520, "Dahulu"), (-720, "Semasa"), (-920, "Kegunaan"), (-1100, "Unit")), True)
        for i, m in enumerate(meter, 1):
            p.row(y + 40 * i, ((80, "M 12345678"), *((-c, v) for c, v in zip((520, 720, 920, 1100), m))))
        p.text(80, y + 170, "AFA: Mekanisme Pelarasan Kos Bahan Api Secara Automatik", 21), p.text(70, 1690, foot, 17, fill="#6d737b")
        return [p.image], truth

    p = Page("#1a77bd")
    p.bar(50, "Bil Elektrik Anda"), p.text(1160, 58, "CONTOH SAHAJA", 23, True, "#ffffff", "ra")
    boxes = [(80, "ALAMAT POS", (name, "NO 1, JALAN CONTOH", "47301 SELANGOR"), 0), (480, "TARIKH BIL", (dot(issued),), 0), (840, "NO. AKAUN", (account,), 0), (480, "TEMPOH BIL", (f"{dot(start)} - {dot(end)}", f"({days} Hari)"), 1),
             (840, "JENIS BACAAN", ("Bacaan Sebenar",), 1), (480, "NO. INVOIS", (number,), 2), (840, "TARIF", (tariff,), 2), (480, "DEPOSIT SEKURITI", ("RM350.00",), 3), (840, f"BAYARAN BAGI TEMPOH {start - timedelta(days=1):%d.%m.%y} - {end:%d.%m.%y}", ("RM205.40",), 3)]
    for x, l, v, r in boxes:
        p.text(x, 130 + r * 105, l, 18 if len(l) > 20 else 21, True, "#1a77bd")
        for i, t in enumerate(v):
            p.text(x, 158 + r * 105 + i * 28, t, 21)
    p.pen.rectangle((70, 620, 420, 860), fill="#1a77bd"), p.text(245, 640, "Jumlah Bil Anda (RM)", 26, False, "#ffffff", "ma"), p.text(245, 695, rm(total), 44, True, "#ffffff", "ma")
    p.text(245, 780, "Sila bayar sebelum", 21, False, "#ffffff", "ma"), p.text(245, 812, f"{due:%d} {BM[due.month - 1]} {due:%Y}", 27, True, "#ffffff", "ma"), p.pen.rectangle((440, 620, 1170, 860), fill="#b2d3ec"), p.text(455, 628, "Ringkasan Bil Anda:", 21, True)
    for x, l, v in ((455, "Baki Terdahulu (RM)", owed), (695, "Caj Semasa (RM)", current), (935, "Penggenapan (RM)", total - current - owed)):
        p.pen.rectangle((x, 662, x + 225, 770), fill="#ffffff"), p.text(x + 112, 676, l, 20, anchor="ma"), p.text(x + 112, 718, rm(v), 26, True, anchor="ma")
    p.text(455, 785, "Mulai 1 Julai 2025, terdapat perubahan tarif di dalam pengiraan bil anda.", 19, True)
    p.text(80, 920, "Caj dan Penggunaan Bulanan Elektrik Anda Bagi Tempoh 6 Bulan", 23, True), p.text(800, 960, "Penggunaan (kWh)", 22, True)
    use6 = [round(kwh * f) for f in (1.14, 0.96, 1.22, 1.13, 1.07)] + [kwh]
    months = [(end.year * 12 + end.month - 1 - 5 + i) for i in range(6)]
    for i, (m, u) in enumerate(zip(months, use6)):
        label = f"{BM[m % 12]}-{m // 12 % 100}"
        p.text(80, 990 + i * 52, label, 20, True), p.text(190, 990 + i * 52, f"(BS) RM{rm(sen(u * k('0.39')))}", 20), p.text(690 + i * 88, 1180, label, 18, anchor="ma"), p.text(690 + i * 88, 1212, u, 19, anchor="ma")
    p.text(610, 1212, "kWh", 19), p.text(900, 1250, f"Purata Penggunaan Anda : {round(sum(use6) / 6)} kWh", 20, anchor="ma"), p.text(70, 1690, foot, 17, fill="#6d737b")

    q = Page("#1a77bd")
    q.bar(50, "Bil Terperinci Anda"), q.text(1160, 58, "CONTOH SAHAJA", 23, True, "#ffffff", "ra")
    q.text(80, 120, "NO. AKAUN", 21, True, "#1a77bd"), q.text(80, 148, account, 21), q.text(480, 120, "MAKLUMAT BAYARAN AKHIR", 21, True, "#1a77bd"), q.text(480, 148, "Amaun: RM205.40", 21), q.text(480, 176, f"Tarikh: {dot(start + timedelta(days=8))}", 21)
    q.text(480, 225, "TEMPOH BIL", 21, True, "#1a77bd"), q.text(480, 253, f"{dot(start)} - {dot(end)} ({days} hari)", 21)
    y = 330
    if july:
        q.text(80, y, "Kadar tarif sebelum 1 Julai 2025", 21, True), q.text(80, y + 28, f"Jumlah penggunaan elektrik di bawah ({old}kWh) telah dikira secara prorata", 20)
        q.row(y + 70, ((80, f"Jumlah Penggunaan Anda ({old}kWh)"), (-520, "RM"), (-820, rm(old_rm)))), q.row(y + 110, ((80, "Jumlah (A): Tarif Lama"), (-520, "RM"), (-820, rm(old_rm))), True)
        q.text(80, y + 170, "Kadar tarif mulai 1 Julai 2025", 21, True), q.text(80, y + 198, f"Jumlah penggunaan bagi tempoh {end.day} hari mulai 1 Julai 2025 adalah {use}kWh ({kwh}kWh - {old}kWh)", 20)
        y += 240
    y = table(q, y, (80, 520, 640, 760, 880))
    for i, t in enumerate(("Saluran Pembayaran", "myTNB", "", "Cukai Perkhidmatan 8%", "bagi penggunaan tenaga", "melebihi 600 kWj", "", "Kadar AFA bagi tempoh bil:", f"{start:01.%m.%Y} - {date(start.year, start.month + 1, 1) - timedelta(days=1):%d.%m.%Y}:", "- RM0.0145/kWh", f"{end:01.%m.%Y} - {date(end.year, end.month + 1, 1) - timedelta(days=1):%d.%m.%Y}:", "- RM0.0110/kWh",
                            "untuk penggunaan bulanan", "melebihi 600kWh")):
        q.text(920, 330 + i * 34, t, 18, i in (0, 7))
    q.text(80, y, "Maklumat Meter", 22, True), q.row(y + 40, ((80, "No. Meter"), (-400, "Dahulu"), (-560, "Semasa"), (-740, "Penggunaan"), (-860, "Unit")), True)
    for i, m in enumerate(meter, 2):
        q.row(y + 40 * i, ((80, "M 12345678"), *((-c, v) for c, v in zip((400, 560, 740, 860), m))))
    q.text(70, 1690, foot, 17, fill="#6d737b")
    return [p.image, q.image], truth


def pack(name: str, pages: list, kind: str) -> None:
    """One ZIP to upload, and the right answers beside it."""
    with zipfile.ZipFile(OUT / f"{name}.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for n, (image, _) in enumerate(pages, 1):
            data = io.BytesIO()
            if kind == "pdf":
                image[0].save(data, "PDF", save_all=True, append_images=image[1:], resolution=150)
            else:
                image.save(data, "PNG" if kind == "png" else "JPEG", quality=80)
            z.writestr(f"{name}-{n:02d}.{kind}", data.getvalue())
    with open(OUT / f"{name}.csv", "w", newline="", encoding="utf-8") as f:
        out = csv.DictWriter(f, ("file", *FIELDS))
        out.writeheader()
        out.writerows({"file": f"{name}-{n:02d}.{kind}", **truth} for n, (_, truth) in enumerate(pages, 1))


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True, parents=True)
    pack("electricity-factory", [factory(n) for n in range(12)], "png")
    pages, reading, owed = [], 41873, Decimal("0.00")
    for n in range(12):
        pages.append(office(n, reading, owed))
        reading += OFFICE[n]
        owed = Decimal(pages[-1][1]["total"]) if n in (3, 8) else Decimal("0.00")  # two bills were paid late
    pack("electricity-office", pages, "jpg")
    for kind in ("gas", "cooling", "steam"):
        pack(f"thermal-{kind}", [thermal(n, kind) for n in range(12)], "png")
    pack("electricity-2025", [new_layout(n) for n in range(len(NEW_LAYOUT))], "pdf")
