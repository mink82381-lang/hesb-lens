"""The phone can only send photos, only with the secret from the QR code, and only while the door is open."""
import time

import httpx
import pytest
from conftest import SAMPLES
from fastapi.testclient import TestClient

from hesb_lens import phone as P
from hesb_lens.web.app import create_app

PHOTO = (SAMPLES / "cafe-photo.jpg").read_bytes()


@pytest.fixture
def laptop(settings, monkeypatch):
    monkeypatch.setattr(P, "own_addresses", lambda: ["127.0.0.1"])
    app = create_app(settings, start_worker=False)
    c = TestClient(app, base_url="http://127.0.0.1:8765")
    c.app_state = app.state
    yield c
    app.state.phone.close()


def door(laptop):
    r = laptop.post("/phone", data={}).json()
    assert r["problem"] == ""
    for _ in range(50):
        try:
            httpx.get(r["url"], trust_env=False)
            break
        except httpx.ConnectError:
            time.sleep(0.1)
    return r["url"]


def send(url, name="image.jpg", data=PHOTO, kind="image/jpeg", **more):
    return httpx.post(url, files=[("files", (name, data, kind))], trust_env=False, timeout=20, **more)


def test_a_photo_from_the_phone_becomes_a_receipt(laptop):
    url = door(laptop)
    page = httpx.get(url, trust_env=False)
    assert "Take a photo" in page.text and "default-src 'none'" in page.headers["content-security-policy"]
    assert httpx.get(url + "/phone.js", trust_env=False).status_code == 200
    assert send(url).json() == {"added": 1, "refused": []}
    assert laptop.get("/status").json()["phone"] == {"on": True, "received": 1, "newest": 1}
    doc = laptop.app_state.store.document(1)
    assert doc["name"].startswith("Phone 20") and doc["name"].endswith(".jpg") and doc["state"] == "queued"
    assert send(url).json() == {"added": 0, "refused": ["This photo was already sent."]}


def test_only_the_secret_opens_the_door(laptop):
    url = door(laptop)
    base = url.rsplit("/", 1)[0]
    for path in ("/", "/wrong", "/documents", "/status", "/overview", "/static/app.js", url[len(base):] + "/../documents"):
        assert httpx.get(base + path, trust_env=False).status_code == 404, path
    assert httpx.get(url + "/phone.html", trust_env=False).status_code == 404
    assert send(base + "/wrong").status_code == 404
    assert send(url, headers={"host": "evil.example"}).status_code == 404
    assert laptop.get("/status").json()["phone"]["received"] == 0


def test_only_photos_and_pdf_files_are_taken(laptop, settings):
    url = door(laptop)
    assert send(url, "a.zip", (SAMPLES / "samples.zip").read_bytes(), "application/zip").json()["added"] == 0
    assert send(url, "a.jpg", b"not a picture").json()["refused"] == ["This picture is damaged, too large or not a supported type."]
    settings.max_file_mb = 1
    assert send(url, data=PHOTO + b"\0" * 1_100_000).json()["refused"] == ["Larger than 1 MB."]
    assert httpx.post(url, content=iter([b"x"]), trust_env=False).status_code == 413  # no length given


def test_the_door_closes(laptop, monkeypatch):
    url = door(laptop)
    second = door(laptop)
    assert url != second
    laptop.app_state.phone._used -= P.IDLE_MINUTES * 60 + 1
    assert laptop.get("/status").json()["phone"]["on"] is False
    assert laptop.get("/phone/qr.svg").status_code == 404
    third = door(laptop)
    laptop.post("/phone/close")
    try:
        assert send(third).status_code == 404
    except httpx.TransportError:
        pass  # already gone
    assert laptop.app_state.store.document(1) is None
    monkeypatch.setattr(P, "own_addresses", list)
    assert "Wi-Fi" in laptop.post("/phone", data={}).json()["problem"]


def test_another_website_cannot_open_the_door(laptop):
    assert laptop.post("/phone", data={}, headers={"origin": "http://evil.example"}).status_code == 403


def test_the_qr_code_can_be_read(laptop):
    import re

    import cv2
    import numpy as np
    url = door(laptop)
    svg = laptop.get("/phone/qr.svg").text
    n = int(re.search(r'viewBox="0 0 (\d+)', svg)[1])
    dots = np.full((n, n), 255, np.uint8)
    for x, y in re.findall(r"M(\d+) (\d+)h1", svg):
        dots[int(y), int(x)] = 0
    assert cv2.QRCodeDetector().detectAndDecode(np.kron(dots, np.ones((8, 8), np.uint8)))[0] == url


def test_wifi_comes_before_a_vpn():
    net = lambda a, p, n: {"IPAddress": a, "PrefixLength": p, "InterfaceAlias": n}
    networks = [net("10.9.0.2", 32, "Some_VPN"), net("172.20.1.5", 20, "Wi-Fi"), net("192.168.56.1", 24, "VirtualBox Host-Only"), net("192.168.137.1", 24, "Local Area Connection* 2"), net("127.0.0.1", 8, "Loopback")]
    assert P.reachable_first(["10.9.0.2", "172.20.1.5"], networks)[:2] == ["172.20.1.5", "192.168.137.1"]
    assert not {"10.9.0.2", "192.168.56.1"} & set(P.reachable_first(["10.9.0.2"], networks))
    assert P.reachable_first(["192.168.1.7"], []) == ["192.168.1.7"]
