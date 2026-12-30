"""Accept uploads safely, and turn each document into page images."""
import hashlib
import io
import re
import threading
import zipfile
from dataclasses import dataclass
from pathlib import PurePosixPath

import pypdfium2 as pdfium
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import Settings

IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff"}
Image.MAX_IMAGE_PIXELS = 80_000_000
MAX_SIDE = 4000
_pdf_lock = threading.Lock()  # PDFium must not be used from two threads at once


@dataclass
class Upload:
    name: str
    data: bytes
    same_as: str = ""  # stands for the content when the data was made here, see split_bills

    @property
    def sha256(self) -> str:
        return self.same_as or hashlib.sha256(self.data).hexdigest()


class Rejected(Exception):
    pass


def _suffix(name: str) -> str:
    return PurePosixPath(name.lower()).suffix


def _check(name: str, data: bytes) -> None:
    if _suffix(name) == ".pdf":
        if not data[:1024].lstrip().startswith(b"%PDF"):
            raise Rejected("This is not a real PDF file.")
        return
    try:
        with Image.open(io.BytesIO(data)) as image:
            image.verify()
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError, Image.DecompressionBombError) as exc:
        raise Rejected("This picture is damaged, too large or not a supported type.") from exc


def expand(name: str, data: bytes, s: Settings) -> tuple[list[Upload], list[tuple[str, str]]]:
    """One uploaded file becomes documents, plus (name, reason) for anything skipped."""
    limit = s.max_file_mb * 1024 * 1024
    files, skipped = [], []
    if _suffix(name) == ".zip":
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile:
            return [], [(name, "This ZIP file is damaged.")]
        total = 0
        for info in archive.infolist():
            inner = PurePosixPath(info.filename.replace("\\", "/"))
            if info.is_dir() or "__MACOSX" in inner.parts or inner.name.startswith("."):
                continue
            if _suffix(inner.name) not in IMAGES | {".pdf"}:
                skipped.append((inner.name, "Not a picture or PDF."))
                continue
            if len(files) >= s.max_files_per_upload:
                skipped.append((inner.name, f"Only {s.max_files_per_upload} files are read from one ZIP."))
                continue
            try:
                with archive.open(info) as source:  # the size in the ZIP header is not trusted
                    content = source.read(limit + 1)
            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, ValueError):
                skipped.append((inner.name, "Could not be opened. It may have a password."))
                continue
            total += len(content)
            if total > s.max_zip_mb * 1024 * 1024:
                skipped.append((name, f"Stopped at {s.max_zip_mb} MB. Split the ZIP into smaller ones."))
                break
            files.append(Upload(inner.name, content))
    elif _suffix(name) in IMAGES | {".pdf"}:
        files.append(Upload(PurePosixPath(name.replace("\\", "/")).name, data))
    else:
        return [], [(name, "Use a ZIP, JPG, PNG, WEBP, TIFF or PDF file.")]

    good = []
    for upload in files:
        try:
            if len(upload.data) > limit:
                raise Rejected(f"Larger than {s.max_file_mb} MB.")
            _check(upload.name, upload.data)
            good.append(upload)
        except Rejected as exc:
            skipped.append((upload.name, str(exc)))
    return [part for upload in good for part in split_bills(upload)], skipped


PERIOD = re.compile(r"(\d{1,2}[./-]\d{1,2}[./-]\d{4})\s*(?:-|–|to|hingga)\s*(\d{1,2}[./-]\d{1,2}[./-]\d{4})", re.I)
ENERGY = re.compile(r"\b(?:kWh|MMBtu|RTh)\b", re.I)


def _period(page: str, now: tuple | None):
    """The billing period of a page. Since July 2025 a page also prints the periods of the fuel price and of the last payment."""
    every = list(PERIOD.finditer(page))
    label = re.search(r"tempoh\s*bil|bill(?:ing)?\s*period", page, re.I)
    own = next((m for m in every if label and m.start() > label.start()), None)
    if own and own.start() - label.end() <= 60:
        return own  # before "the same as on the page before": a new bill also prints the period that was paid last
    return next((m for m in every if m.groups() == now), None) or own or next(iter(every), None)


def opens(data: bytes) -> bool:
    """Can this PDF be opened, with all its pages?"""
    with _pdf_lock:
        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError:
            return False
        try:
            return len(pdf) > 0 and all(pdf.get_page_size(n) for n in range(len(pdf)))
        except pdfium.PdfiumError:
            return False
        finally:
            pdf.close()


def split_bills(upload: Upload) -> list[Upload]:
    """One PDF with the energy bills of several months becomes one PDF for each bill.

    Only for a digital PDF, where the billing period can be read without the AI: a new period starts a new bill,
    and a page without a period belongs to the bill before it."""
    if _suffix(upload.name) != ".pdf":
        return [upload]
    with _pdf_lock:
        try:
            pdf = pdfium.PdfDocument(upload.data)
        except pdfium.PdfiumError:
            return [upload]  # reading it will say what is wrong
        try:
            bills, now, text = [], None, ""
            for n in range(min(len(pdf), 500)):
                page = pdf[n].get_textpage().get_text_range()
                text += page + "\n"
                found = _period(page, now)
                if not bills or (found and found.groups() != now):
                    bills.append((found, []))
                now = found.groups() if found else now
                bills[-1][1].append(n)
            if len(bills) < 2 or len(pdf) > 500 or not all(f for f, _ in bills) or not ENERGY.search(text):
                return [upload]
            out, stem = [], PurePosixPath(upload.name).stem
            for found, numbers in bills:
                part, data = pdfium.PdfDocument.new(), io.BytesIO()
                try:
                    part.import_pages(pdf, numbers)
                    part.save(data)
                finally:
                    part.close()
                name = f"{stem} {re.sub(r'[./]', '-', found[1])} to {re.sub(r'[./]', '-', found[2])}.pdf"
                # The saved PDF is not the same each time, so the pages of the original say whether it was uploaded before.
                same = hashlib.sha256(upload.data + repr(numbers).encode()).hexdigest()
                out.append(Upload(name, data.getvalue(), same))
            return out
        finally:
            pdf.close()


def _shrink(image: Image.Image) -> Image.Image:
    image = ImageOps.exif_transpose(image)
    if image.mode in ("RGBA", "LA", "P"):
        image = image.convert("RGBA")
        white = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(white, image)
    image = image.convert("RGB")
    if max(image.size) > MAX_SIDE:
        image.thumbnail((MAX_SIDE, MAX_SIDE), Image.LANCZOS)
    return image


def _pdf_rows(page, scale: float) -> list[tuple]:
    """Text already stored in a digital PDF, in the same shape the OCR returns."""
    text_page = page.get_textpage()
    try:
        height, rows = page.get_height(), []
        for i in range(text_page.count_rects()):
            left, bottom, right, top = text_page.get_rect(i)
            text = " ".join(text_page.get_text_bounded(left, bottom, right, top).split())
            if text:
                x0, x1, y0, y1 = left * scale, right * scale, (height - top) * scale, (height - bottom) * scale
                rows.append(([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], text, 1.0))
        return rows
    finally:
        text_page.close()


def pages(name: str, data: bytes, s: Settings) -> tuple[list[tuple[Image.Image, list | None]], int]:
    """[(page image, printed rows or None when OCR is needed)], and the real page count."""
    out = []
    if _suffix(name) == ".pdf":
        with _pdf_lock:
            try:
                pdf = pdfium.PdfDocument(data)
            except pdfium.PdfiumError as exc:
                raise Rejected("This PDF is damaged or has a password.") from exc
            try:
                count = len(pdf)
                for i in range(min(count, s.max_pages)):
                    page = pdf[i]
                    scale = min(200 / 72, MAX_SIDE / max(page.get_width(), page.get_height(), 1))
                    image = page.render(scale=scale).to_pil().convert("RGB")
                    rows = _pdf_rows(page, scale) if page.get_rotation() == 0 else []
                    enough = sum(len(r[1]) for r in rows) >= 60
                    out.append((image, rows if enough else None))
                    page.close()
            finally:
                pdf.close()
        return out, count
    with Image.open(io.BytesIO(data)) as image:
        count = getattr(image, "n_frames", 1) if _suffix(name) in (".tif", ".tiff") else 1
        for i in range(min(count, s.max_pages)):
            image.seek(i)
            out.append((_shrink(image.copy()), None))
    return out, count
