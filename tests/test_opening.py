"""The 3D H while HESB Lens opens."""
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from hesb_lens import window
from hesb_lens.web.app import create_app


def test_the_opening_page_needs_nothing_from_outside():
    page = window.opening()
    assert 'src="data:image/webp;base64,' in page and 'data-clip="data:video/webm;base64,' in page
    assert "http://" not in page and "https://" not in page and "/static/" not in page
    assert len(page) * 2 < 2 * 1024 * 1024  # WebView2 takes no longer page


def test_a_missing_file_does_not_stop_the_window(monkeypatch, tmp_path):
    (tmp_path / "mark.svg").write_text("<svg></svg>")
    monkeypatch.setattr(window, "STATIC", tmp_path)
    assert "Opening HESB Lens" in window.opening()


def test_it_waits_only_when_the_pages_are_faster(monkeypatch):
    slept, now = [], time.monotonic()
    monkeypatch.setattr(window.time, "sleep", slept.append)
    monkeypatch.setattr(window.time, "monotonic", lambda: now)
    app = object.__new__(window.AppWindow)
    app.window = SimpleNamespace(events=SimpleNamespace(loaded=threading.Event()))
    app.window.events.loaded.set()
    for loaded_at, wait in ((now - 0.5, window.SEEN - 0.5), (now - 20, 0), (0.0, window.SEEN)):
        app.loaded_at = loaded_at
        app.let_it_turn()
        assert abs(slept.pop() - wait) < 0.001


def test_the_front_page_has_it_and_the_files_exist(settings):
    client = TestClient(create_app(settings), base_url="http://127.0.0.1")
    page = client.get("/").text
    assert 'id="lens-intro"' in page and " hidden>" in page
    for name in ("lens-intro.css", "lens-intro.js", "lens-spin.webm", "lens-still.webp"):
        assert name in page
        assert client.get(f"/static/{name}").status_code == 200
    assert client.get("/static/lens-spin.webm").headers["content-type"] == "video/webm"
