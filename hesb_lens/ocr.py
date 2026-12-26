"""Read the printed text and where it sits, with RapidOCR on the CPU.

A page becomes a list of printed lines, each with its text, box and confidence:
    {"text": "TOTAL RM 9.00", "box": [x0, y0, x1, y1], "score": 0.98}
Boxes use the pixels of the saved page image, so the review screen can highlight them.
"""
import logging
import os
import threading

import numpy as np
from PIL import Image, ImageDraw
from rapidfuzz import fuzz

# OpenVINO's conversion tools report usage to Google Analytics by default. HESB Lens is local
# only, so this is switched off before OpenVINO is imported.
os.environ["OPENVINO_TELEMETRY_OPTOUT"] = "1"

log = logging.getLogger(__name__)
_engine, _engine_name, _lock = None, "", threading.Lock()


def _load():
    global _engine, _engine_name
    from rapidocr import EngineType, RapidOCR
    errors = []
    for name, kind in (("OpenVINO", EngineType.OPENVINO), ("ONNX Runtime", EngineType.ONNXRUNTIME)):
        try:
            _engine = RapidOCR(params={"Det.engine_type": kind, "Cls.engine_type": kind,
                                       "Rec.engine_type": kind, "Global.log_level": "error"})
            _engine_name = name
            return
        except Exception as exc:  # a missing or unsupported runtime: try the next one
            errors.append(f"{name}: {exc}")
    raise RuntimeError("The text reader could not start. " + " | ".join(errors))


def engine_name() -> str:
    with _lock:
        if _engine is None:
            _load()
    from importlib.metadata import version
    return f"RapidOCR {version('rapidocr')} with {_engine_name}"


def trial_page() -> Image.Image:
    page = Image.new("RGB", (600, 400), "white")
    draw = ImageDraw.Draw(page)
    for y in range(40, 360, 60):
        draw.text((40, y), "TOTAL RM 12.34", fill="black", font_size=32)
    return page


def warm_up() -> None:
    """Load the text reader and run it once, because its first page is several seconds slower."""
    _read(trial_page())


def _read(image: Image.Image) -> list[tuple]:
    pixels = np.asarray(image.convert("RGB"))[:, :, ::-1].copy()  # RapidOCR expects BGR
    with _lock:
        if _engine is None:
            _load()
        # RapidOCR remembers these switches from the last call, so always set all three.
        result = _engine(pixels, use_det=True, use_cls=True, use_rec=True)
    if result.txts is None:
        return []
    return [([(float(x), float(y)) for x, y in box], text, float(score))
            for box, text, score in zip(result.boxes, result.txts, result.scores)]


def _looks_sideways(rows) -> bool:
    long_rows = [box for box, text, _ in rows if len(text) >= 4]
    if len(long_rows) < 3:
        return False
    tall = sum(max(p[1] for p in b) - min(p[1] for p in b) > 1.5 * (max(p[0] for p in b) - min(p[0] for p in b))
               for b in long_rows)
    return tall > len(long_rows) / 2


def _upside_down(image: Image.Image, rows) -> bool:
    """RapidOCR reads upside-down lines correctly, so the text alone does not show that the page
    is the wrong way up. Read a few long lines again as they lie and turned round, and compare."""
    longest = sorted((r for r in rows if r[2] > 0.8), key=lambda r: -len(r[1]))[:5]
    if len(longest) < 3:
        return False
    different = 0
    for box, text, _ in longest:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        crop = image.crop((max(0, int(min(xs)) - 3), max(0, int(min(ys)) - 3), int(max(xs)) + 4, int(max(ys)) + 4))
        pixels = np.asarray(crop.convert("RGB"))[:, :, ::-1].copy()
        with _lock:
            as_is, flipped = (_engine(p, use_det=False, use_cls=False, use_rec=True).txts or ("",)
                              for p in (pixels, pixels[::-1, ::-1].copy()))
        different += fuzz.ratio(text, flipped[0]) > fuzz.ratio(text, as_is[0])
    return different > len(longest) / 2


def read_page(image: Image.Image) -> tuple[Image.Image, list[dict]]:
    """Return the page the right way up, and its printed lines."""
    rows = _read(image)
    if _looks_sideways(rows):
        turned = image.rotate(90, expand=True)
        turned_rows = _read(turned)
        if turned_rows and not _looks_sideways(turned_rows):
            image, rows = turned, turned_rows
    if _upside_down(image, rows):
        image = image.rotate(180)
        rows = _read(image)  # faint print is read much better the right way up
    return image, group_lines(rows)


def read_again(image: Image.Image) -> list[dict]:
    """A second reading of an upright page, enlarged. It often finds small or faint print that the
    first one missed. The boxes use the pixels of the page itself."""
    k = 2.0 if max(image.size) < 1700 else 1.3
    big = image.resize((round(image.width * k), round(image.height * k)), Image.LANCZOS)
    return group_lines([([(x / k, y / k) for x, y in box], text, score) for box, text, score in _read(big)])


def group_lines(rows) -> list[dict]:
    """Join text boxes that sit on the same printed line, left to right."""
    # A photo is often tilted a little. Measure the tilt from the wide boxes and take it out,
    # otherwise a label and its amount at the far edge look like two different lines.
    slopes = sorted((b[1][1] - b[0][1]) / (b[1][0] - b[0][0]) for b, text, _ in rows
                    if len(text) >= 6 and b[1][0] - b[0][0] > 3 * abs(b[3][1] - b[0][1]))
    tilt = slopes[len(slopes) // 2] if len(slopes) >= 4 else 0.0
    items = []
    for box, text, score in rows:
        xs, ys = [p[0] for p in box], [p[1] for p in box]
        height = (abs(box[3][1] - box[0][1]) + abs(box[2][1] - box[1][1])) / 2
        items.append((sum(ys) / len(ys) - tilt * sum(xs) / len(xs), height, min(xs), max(xs), min(ys), max(ys), text, score))
    lines = []
    for y, h, x0, x1, y0, y1, text, score in sorted(items):
        for line in lines[-3:]:
            if abs(line["y"] - y) < 0.5 * min(line["h"], h):
                line["parts"].append((x0, x1, y0, y1, text, score))
                break
        else:
            lines.append({"y": y, "h": h, "parts": [(x0, x1, y0, y1, text, score)]})
    out = []
    for line in lines:
        parts = sorted(line["parts"])
        out.append({"text": " ".join(p[4] for p in parts),
                    "box": [round(min(p[0] for p in parts)), round(min(p[2] for p in parts)),
                            round(max(p[1] for p in parts)), round(max(p[3] for p in parts))],
                    "score": round(min(p[5] for p in parts), 3)})
    return out
