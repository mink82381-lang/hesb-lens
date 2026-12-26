"""Uploads: ZIP files, damaged files, PDFs and page rotation."""
import io
import zipfile

import pytest
from conftest import SAMPLES
from PIL import Image

from hesb_lens import ingest, ocr


def make_zip(**files):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    return buffer.getvalue()


def test_zip(settings):
    good, skipped = ingest.expand("samples.zip", (SAMPLES / "samples.zip").read_bytes(), settings)
    assert len(good) == 3 and not skipped


def test_bad_files_are_skipped_with_a_reason(settings):
    settings.max_file_mb = 1
    picture = (SAMPLES / "receipt.png").read_bytes()
    data = make_zip(**{"../../evil.png": picture, "note.txt": b"hi", "fake.jpg": b"not a picture", "fake.pdf": b"nope",
                       "big.png": b"0" * 2_000_000, "__MACOSX/x.png": b"", ".hidden.png": b""})
    good, skipped = ingest.expand("a.zip", data, settings)
    assert [g.name for g in good] == ["evil.png"]
    assert {n for n, _ in skipped} == {"note.txt", "fake.jpg", "fake.pdf", "big.png"}
    assert ingest.expand("a.zip", b"broken", settings)[1] and ingest.expand("a.exe", b"x", settings)[1]


def test_scanned_pdf_and_page_limit(settings):
    page = Image.open(SAMPLES / "receipt.png").convert("RGB")
    buffer = io.BytesIO()
    page.save(buffer, "PDF", save_all=True, append_images=[page, page])
    settings.max_pages = 2
    pages, count = ingest.pages("x.pdf", buffer.getvalue(), settings)
    assert count == 3 and len(pages) == 2 and pages[0][1] is None
    with pytest.raises(ingest.Rejected):
        ingest.pages("x.pdf", b"%PDF-1.4 broken", settings)


def digital_pdf(rows):
    """A tiny PDF with real text in it."""
    text = "BT /F1 12 Tf " + " ".join(f"1 0 0 1 {x} {y} Tm ({t}) Tj" for x, y, t in rows) + " ET"
    parts = ["<</Type/Catalog/Pages 2 0 R>>", "<</Type/Pages/Kids[3 0 R]/Count 1>>",
             "<</Type/Page/Parent 2 0 R/MediaBox[0 0 595 842]/Contents 4 0 R/Resources<</Font<</F1 5 0 R>>>>>>",
             f"<</Length {len(text)}>>stream\n{text}\nendstream", "<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>"]
    out, at = "%PDF-1.4\n", []
    for n, p in enumerate(parts, 1):
        at.append(len(out))
        out += f"{n} 0 obj{p}endobj\n"
    start = len(out)
    out += f"xref\n0 6\n0000000000 65535 f \n" + "".join(f"{a:010} 00000 n \n" for a in at) + f"trailer<</Size 6/Root 1 0 R>>\nstartxref\n{start}\n%%EOF"
    return out.encode()


def test_digital_pdf_uses_its_own_text(settings):
    data = digital_pdf([(50, 780, "PEMBEKAL CONTOH SDN BHD"), (50, 760, "INVOICE NO: INV-2026-001"), (50, 740, "DATE: 05/11/2026"),
                        (50, 700, "TOTAL PAYABLE"), (450, 700, "RM 1,250.00")])
    pages, _ = ingest.pages("x.pdf", data, settings)
    texts = [line["text"] for line in ocr.group_lines(pages[0][1])]
    assert "PEMBEKAL CONTOH SDN BHD" in texts and any("TOTAL PAYABLE" in t and "1,250.00" in t for t in texts)


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_turned_photos_are_put_upright(angle):
    photo = Image.open(SAMPLES / "cafe-photo.jpg")
    upright, found = ocr.read_page(photo.rotate(angle, expand=True))
    assert upright.size == photo.size and "SELERA" in found[0]["text"] and "LAGI" in found[-1]["text"]
    assert any(line["text"].startswith("TOTAL") and "25.25" in line["text"] for line in found)


def test_blank_page():
    assert ocr.read_page(Image.new("RGB", (400, 400), "white"))[1] == []
