"""Every page opens, works without outside files, and shows figures from the approved documents only."""
import re

import pytest
from conftest import ROOT, SAMPLES
from fake_ollama import RECEIPT
from fastapi.testclient import TestClient

from hesb_lens.web.app import create_app

PAGES = ["/", "/overview", "/ask", "/checks", "/upload", "/documents", "/reports", "/report", "/settings", "/backup", "/documents/99"]
STATIC = ROOT / "hesb_lens/web/static"


@pytest.fixture
def client(settings):
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.store, c.worker = app.state.store, app.state.worker
    return c


def check(html):
    assert not re.search(r"""\sstyle=["']""", html), "the page rule blocks inline styles"
    assert "https://" not in html and not re.search(r"<script(?![^>]*src=)", html)
    symbols = set(re.findall(r'<symbol id="(\w+)"', (STATIC / "icons.svg").read_text(encoding="utf-8")))
    assert set(re.findall(r"icons\.svg[^#]*#(\w+)", html)) <= symbols
    for path in re.findall(r'(?:src|href)="/static/([\w.-]+)', html):
        assert (STATIC / path).exists(), path
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert len(ids) == len(set(ids))


def test_pages_without_documents(client):
    for url in PAGES:
        r = client.get(url)
        assert r.status_code == (404 if url.endswith("99") else 200), url
        check(r.text)
    assert "Your documents so far" not in client.get("/").text


def test_pages_with_documents_and_only_approved_spending(client, ollama):
    ollama.replies = [RECEIPT, {"category": "Groceries", "items": []}]
    client.post("/upload", files={"files": ("receipt.png", (SAMPLES / "receipt.png").read_bytes())})
    client.worker.step()
    assert "MYR 0.00" in client.get("/overview").text
    client.store.approve_ready()
    page = client.get("/overview").text
    assert "MYR 27.35" in page and "Nov 2026" in page and "100%" in page
    for url in [*PAGES, "/documents/1", "/documents?q=kedai", "/documents?state=ready"]:
        check(client.get(url).text)
    assert "1 result for" in client.get("/documents?q=kedai").text and "Your documents so far" in client.get("/").text


def test_static_files_name_only_files_that_exist():
    for sheet in STATIC.glob("*.css"):
        for name in re.findall(r"url\(([^)]+)\)", sheet.read_text(encoding="utf-8")):
            assert (STATIC / name).exists(), name


def test_spending_outside_the_chart_is_mentioned(client, ollama):
    old = RECEIPT | {"date": "14/11/2019", "total": "27.35"}
    ollama.replies = [RECEIPT, {"category": "Groceries", "items": []}]
    client.post("/upload", files={"files": ("receipt.png", (SAMPLES / "receipt.png").read_bytes())})
    client.worker.step()
    client.store.approve_ready()
    assert "older date" not in client.get("/overview").text
    with client.store.connect() as c:  # a second, much older receipt
        c.execute("INSERT INTO documents SELECT 99, name, 'other', " + ", ".join(
            x[1] for x in c.execute("PRAGMA table_info(documents)") if x[1] not in ("id", "name", "sha256")) + " FROM documents WHERE id=1")
        names = [x[1] for x in c.execute("PRAGMA table_info(fields)")]
        c.execute("INSERT INTO fields SELECT " + ", ".join("99" if n == "document_id" else n for n in names) + " FROM fields WHERE document_id=1")
        c.execute("UPDATE fields SET value='2019-01-05' WHERE document_id=99 AND name='date'")
    assert "MYR 27.35 more is from documents with an older date" in client.get("/overview").text and old
