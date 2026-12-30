"""The parts of the setup that a good day never shows: broken downloads, damaged files, no space, old Ollama."""
import hashlib, http.server, importlib.util, json, sys, threading
from pathlib import Path
import pytest
ROOT = Path(__file__).resolve().parent.parent; sys.path.insert(0, str(ROOT))
spec = importlib.util.spec_from_file_location("fs", ROOT / "installer/app/finish_setup.py")
DATA = bytes(range(256)) * 40000; SHA = hashlib.sha256(DATA).hexdigest()

@pytest.fixture
def fs(monkeypatch):
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
    monkeypatch.setattr(m.time, "sleep", lambda s: None); return m

@pytest.fixture
def web():
    class H(http.server.BaseHTTPRequestHandler):
        plan, seen, tags = [], [], []
        def log_message(self, *a): pass
        def do_GET(self):
            if self.path == "/api/tags":
                b = json.dumps({"models": [{"name": n} for n in H.tags]}).encode()
                self.send_response(200); self.send_header("Content-Length", len(b)); self.end_headers(); self.wfile.write(b); return
            H.seen.append(self.headers.get("Range")); what = H.plan.pop(0) if H.plan else "ok"
            start = int((self.headers.get("Range") or "bytes=0-").split("=")[1][:-1])
            body = (b"x" * len(DATA) if what == "damaged" else DATA)[start:]
            self.send_response(206 if start else 200); self.send_header("Content-Length", len(body)); self.end_headers()
            self.wfile.write(body[:len(body) // 2] if what == "cut" else body)
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"])); what = H.plan.pop(0) if H.plan else "ok"
            lines = [{"status": "pulling", "digest": "a", "total": 100, "completed": 50}] + ([{"error": "no internet"}] if what == "error" else [{"status": "success"}] if what == "ok" else [])
            self.send_response(200); self.end_headers(); self.wfile.write("\n".join(json.dumps(l) for l in lines).encode())
    s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=s.serve_forever, daemon=True).start()
    H.url = f"http://127.0.0.1:{s.server_port}"; yield H; s.shutdown()

def test_goes_on_after_a_cut(fs, web, tmp_path):
    web.plan[:] = ["cut", "cut"]; web.seen.clear(); f = tmp_path / "o.exe"
    fs.download(web.url, f, len(DATA), SHA); assert f.read_bytes() == DATA
    assert web.seen[0] is None and all(r.startswith("bytes=") for r in web.seen[1:])
def test_damaged_is_fetched_again(fs, web, tmp_path):
    web.plan[:] = ["damaged"]; f = tmp_path / "o.exe"; fs.download(web.url, f, len(DATA), SHA); assert f.read_bytes() == DATA
def test_always_damaged_is_never_used(fs, web, tmp_path):
    web.plan[:] = ["damaged"] * 9; f = tmp_path / "o.exe"
    with pytest.raises(fs.Stop): fs.download(web.url, f, len(DATA), SHA)
    assert not f.exists()
def test_no_internet(fs, tmp_path):
    with pytest.raises(fs.Stop, match="goes on from here"): fs.download("http://127.0.0.1:9", tmp_path / "o", 5, SHA)
def test_pull(fs, web):
    web.plan[:] = ["error", "short", "ok"]; fs.pull(web.url, "m")
    web.plan[:] = ["error"] * 9
    with pytest.raises(fs.Stop): fs.pull(web.url, "m")
    web.plan.clear()
def test_has_model(fs, web):
    web.tags[:] = ["hesb-qwen3.5-mtp:latest"]; assert fs.has_model(web.url, "hesb-qwen3.5-mtp") and not fs.has_model(web.url, "qwen3.5:4b")
def test_space(fs, monkeypatch):
    monkeypatch.setattr(fs, "graphics_memory_gb", lambda: 6); monkeypatch.setattr(fs.shutil, "disk_usage", lambda p: type("U", (), {"free": 5e9}))
    with pytest.raises(fs.Stop, match="free space"): fs.look_at_computer(True, True)
    fs.look_at_computer(False, True); fs.look_at_computer(False, False)
def test_patient_without_card(fs, monkeypatch, tmp_path):
    monkeypatch.setattr(fs, "ROOT", tmp_path); t = tmp_path / "settings.toml"
    t.write_text((ROOT / "installer/app/settings.toml").read_text()); fs.be_patient(); assert "ai_timeout_seconds = 1800 " in t.read_text()
    t.write_text("ai_timeout_seconds = 60  # mine"); fs.be_patient(); assert "= 60 " in t.read_text()
def test_old_and_new_ollama(fs, monkeypatch):
    done = []; monkeypatch.setattr(fs, "install_ollama", lambda u: done.append(1) or "0.40.26")
    monkeypatch.setattr(fs, "ollama_version", lambda u: "0.40.25"); fs.get_ollama("x"); assert not done
    monkeypatch.setattr(fs, "ollama_version", lambda u: "0.12.3"); fs.get_ollama("x"); assert done
