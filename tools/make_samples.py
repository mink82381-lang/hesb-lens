"""Draws the sample documents. Every shop, number and amount in them is invented."""
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

OUT = Path(__file__).resolve().parent.parent / "samples"
FONT = sys.argv[1] if len(sys.argv) > 1 else "arial.ttf"


def draw(name: str, width: int, rows: list, size=26, tilt=0.0):
    image = Image.new("RGB", (width, 60 + len(rows) * int(size * 1.6)), "#fdfdfa")
    pen, font, y = ImageDraw.Draw(image), ImageFont.truetype(FONT, size), 30
    for row in rows:
        if row == "-":
            pen.line((30, y + size * .7, width - 30, y + size * .7), fill="#777", width=2)
        elif isinstance(row, str):
            pen.text((width / 2, y), row, "#222", font, anchor="ma")
        else:
            for x, text, anchor in row:
                pen.text((x if x >= 0 else width + x, y), text, "#222", font, anchor=anchor)
        y += int(size * 1.6)
    if tilt:
        image = image.rotate(tilt, expand=True, fillcolor="#8b8f8c", resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(.7))
    image.save(OUT / name)


def pair(a, b):
    return [(30, a, "la"), (-30, b, "ra")]


def item(name, qty, price, amount):
    return [(30, name, "la"), (430, qty, "ra"), (560, price, "ra"), (-30, amount, "ra")]


OUT.mkdir(exist_ok=True)
draw("receipt.png", 720, [
    "KEDAI RUNCIT CONTOH SDN BHD", "(SAMPLE - NOT A REAL SHOP)", "12, JALAN CONTOH 3, TAMAN CONTOH,", "05400 ALOR SETAR, KEDAH", "-",
    pair("Receipt No: KR-004512", "14/11/2026 18:42"), "-", item("Item", "Qty", "Price", "RM"),
    item("BERAS WANGI 1KG", "2", "6.50", "13.00"), item("SUSU SEGAR 1L", "1", "7.90", "7.90"), item("ROTI GANDUM", "1", "4.20", "4.20"),
    item("SABUN MANDI", "1", "2.27", "2.27"), "-", pair("SUBTOTAL", "27.37"), pair("ROUNDING", "-0.02"), pair("TOTAL RM", "27.35"),
    pair("CASH", "50.00"), pair("CHANGE", "22.65"), "-", "TERIMA KASIH"])
draw("cafe-photo.jpg", 680, [
    "RESTORAN SELERA CONTOH", "(SAMPLE)", "NO. 8, LORONG CONTOH 2,", "08000 SUNGAI PETANI, KEDAH", "-", pair("Bill No: 20871", "03/12/2026"), "-",
    pair("2 x NASI LEMAK AYAM", "17.00"), pair("2 x TEH TARIK", "5.00"), pair("1 x ROTI CANAI", "1.80"), "-",
    pair("SUB TOTAL", "23.80"), pair("SST 6%", "1.43"), pair("ROUNDING ADJ", "0.02"), pair("TOTAL", "RM 25.25"), pair("VISA", "25.25"), "-", "SILA DATANG LAGI"], tilt=2.2)
draw("electricity-bill.png", 1100, [
    "CONTOH TENAGA SDN BHD (SAMPLE BILL)", "1, JALAN CONTOH, 50000 KUALA LUMPUR", "-",
    pair("Bil Elektrik / Electricity Bill", "Bill No: CT-88120045"), pair("No. Akaun / Account No: 220045678901", "Tarikh Bil / Bill Date: 05/11/2026"),
    pair("Tempoh Bil / Billing Period:", "04/10/2026 - 03/11/2026"), "-", pair("Penggunaan / Usage (kWh)", "312"), "-",
    pair("Baki Terdahulu / Previous Balance", "RM 48.20"), pair("Caj Semasa / Current Charges", "RM 139.65"),
    pair("Jumlah Perlu Bayar / Total Payable", "RM 187.85"), pair("Bayar Sebelum / Due Date", "04/12/2026")])
draw("malay-grocery.png", 760, [
    "PASAR MINI CONTOH JAYA ENTERPRISE", "(CONTOH - BUKAN KEDAI SEBENAR)", "45, JALAN CONTOH 7, TAMAN CONTOH,", "05150 ALOR SETAR, KEDAH", "-",
    pair("No. Resit: PJ-20418", "Tarikh: 08/12/2026"), "-", item("Barang", "Kuantiti", "Harga", "RM"),
    item("BERAS TEMPATAN 5KG", "1", "26.00", "26.00"), item("GULA PASIR 1KG", "2", "2.85", "5.70"), item("TELUR AYAM GRED A", "1", "12.90", "12.90"),
    item("MINYAK MASAK 1KG", "2", "6.90", "13.80"), item("SABUN BASUH PINGGAN", "1", "4.53", "4.53"), item("UBAT GIGI", "1", "7.90", "7.90"),
    "-", pair("JUMLAH KECIL", "70.83"), pair("PELARASAN PEMBUNDARAN", "0.02"), pair("JUMLAH PERLU DIBAYAR", "RM 70.85"),
    pair("TUNAI", "100.00"), pair("BAKI", "29.15"), "-", "TERIMA KASIH, SILA DATANG LAGI"])
draw("malay-stationery.png", 760, [
    "KEDAI ALAT TULIS CONTOH SDN BHD", "(CONTOH - BUKAN KEDAI SEBENAR)", "3, LORONG CONTOH 1, 05200 ALOR SETAR, KEDAH", "-",
    pair("No. Resit: AT-7731", "10 Disember 2026"), "-", item("Barang", "Kuantiti", "Harga", "RM"),
    item("KERTAS A4 80GSM", "3", "13.50", "40.50"), item("BUKU NOTA", "5", "2.40", "12.00"), item("PEN MATA BULAT BIRU", "10", "1.20", "12.00"),
    item("FAIL PLASTIK", "4", "1.80", "7.20"), "-", pair("JUMLAH KECIL", "71.70"), pair("DISKAUN", "-3.00"), pair("JUMLAH", "RM 68.70"),
    pair("KAD DEBIT", "68.70"), "-", "TERIMA KASIH"])
with zipfile.ZipFile(OUT / "samples-malay.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("malay-grocery.png", "malay-stationery.png"):
        z.write(OUT / name, name)
with zipfile.ZipFile(OUT / "samples.zip", "w", zipfile.ZIP_DEFLATED) as z:
    for name in ("receipt.png", "cafe-photo.jpg", "electricity-bill.png"):
        z.write(OUT / name, name)
