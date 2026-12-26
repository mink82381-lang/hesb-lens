"""Send receipt photos from a phone on the same Wi-Fi.

The normal pages stay closed to every other device. This opens a second, very small door only while a person wants it:
- it can take in photos and nothing else. It never shows a receipt, an answer or a list;
- its address holds a secret that is new every time, and only the QR code on the laptop's screen shows it;
- it closes when the person closes it, after 30 minutes without a photo, and with HESB Lens itself.
The photo goes straight from the phone to this computer, not through the internet."""
import ipaddress
import json
import logging
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path, PurePosixPath

import uvicorn
from fastapi import FastAPI, File, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response

from .config import Settings
from .qrcodegen import QrCode

log = logging.getLogger(__name__)
HERE = Path(__file__).parent / "web" / "phone"
IDLE_MINUTES = 30
MOST = 200   # photos through one QR code
AT_ONCE = 20
KINDS = {".jpg", ".jpeg", ".png", ".webp", ".pdf"}
TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf"}


WIFI = re.compile(r"WI-?\s?FI|WLAN|WIRELESS", re.I)
NOT_REAL = re.compile(r"VPN|WIREGUARD|TUNNEL|TAILSCALE|ZEROTIER|VETHERNET|VMWARE|VIRTUALBOX|HYPER-V|WSL|DOCKER", re.I)


def windows_networks() -> list[dict]:
    """[{"IPAddress", "PrefixLength", "InterfaceAlias"}] from Windows itself, or [] when it does not say."""
    if sys.platform != "win32":
        return []
    ask = "ConvertTo-Json @(Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | Select-Object IPAddress, PrefixLength, InterfaceAlias)"
    try:
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ask], capture_output=True, timeout=15,
                              creationflags=subprocess.CREATE_NO_WINDOW)
        return [n for n in json.loads(done.stdout.decode("utf-8", "replace")) if isinstance(n, dict)]
    except (OSError, ValueError, TypeError, subprocess.SubprocessError):
        return []


def reachable_first(addresses: list[str], networks: list[dict]) -> list[str]:
    """Wi-Fi first. A VPN often takes over the internet connection, but no phone can reach the laptop through it."""
    known = {n.get("IPAddress"): n for n in networks}
    if not known:
        return addresses

    def rank(address: str) -> int:
        n = known.get(address, {})
        name = str(n.get("InterfaceAlias", ""))
        return 9 if n.get("PrefixLength") == 32 or NOT_REAL.search(name) else 0 if WIFI.search(name) else 1
    every = list(dict.fromkeys([*addresses, *(a for a in known if a)]))
    return [a for a in sorted(every, key=rank) if rank(a) < 9]


def own_addresses() -> list[str]:
    """This computer's addresses that a phone nearby could reach, the best one first."""
    found = []
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("192.0.2.1", 9))  # UDP: nothing is sent, it only shows which address would be used
            found.append(s.getsockname()[0])
        except OSError:
            pass  # no network
    try:
        found += socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        pass
    found = list(dict.fromkeys(found))
    good = lambda a: (ip := ipaddress.ip_address(a)).is_private and not ip.is_loopback and not ip.is_link_local
    return [a for a in reachable_first(found, windows_networks()) if good(a)]


def qr_svg(text: str) -> str:
    code = QrCode.encode_text(text, QrCode.Ecc.MEDIUM)
    n = code.get_size()
    dots = "".join(f"M{x + 4} {y + 4}h1v1h-1z" for y in range(n) for x in range(n) if code.get_module(x, y))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {n + 8} {n + 8}" shape-rendering="crispEdges">'
            f'<path fill="#fff" d="M0 0h{n + 8}v{n + 8}H0z"/><path fill="#101020" d="{dots}"/></svg>')


def photo_name(sent: str, kind: str, number: int) -> str:
    """Phones call every photo "image.jpg", so the time says more."""
    ending = PurePosixPath(sent.lower()).suffix
    ending = ending if ending in KINDS else TYPES.get(kind, "")
    return f"Phone {datetime.now():%Y-%m-%d %H.%M.%S} {number}{ending}" if ending else ""


class PhoneLink:
    def __init__(self, settings: Settings, take):
        """take(name, data) stores one file and returns (new document id or None, reason when it was refused)."""
        self.settings, self.take = settings, take
        self._lock = threading.RLock()
        self._server = self._secret = None
        self.known: list[str] = []
        self.address, self.port, self.received, self.newest, self._used = "", 0, 0, 0, 0.0

    @property
    def url(self) -> str:
        return f"http://{self.address}:{self.port}/{self._secret}" if self._server else ""

    def state(self) -> dict:
        with self._lock:
            if self._server and time.monotonic() - self._used > IDLE_MINUTES * 60:
                self.close()
            return {"on": bool(self._server), "received": self.received, "newest": self.newest}

    def open(self, address: str = "") -> str:
        """Open the door. Returns "" or what went wrong."""
        known = self.known = own_addresses()
        if not known:
            return "This computer is not on a Wi-Fi network. Connect it to the same Wi-Fi as your phone, then try again."
        address = address if address in known else known[0]
        with self._lock:
            self.close()
            listener = None
            for port in range(self.settings.phone_port, self.settings.phone_port + 5):
                listener = socket.socket()
                try:
                    listener.bind((address, port))
                    break
                except OSError:
                    listener.close()
                    listener = None
            if listener is None:
                return "The phone connection could not be opened. Restart HESB Lens, then try again."
            self._secret, self.address, self.port = secrets.token_urlsafe(16), address, port
            self.received = self.newest = 0
            self._used = time.monotonic()
            server = uvicorn.Server(uvicorn.Config(self._pages(self._secret), log_level="error", access_log=False, limit_concurrency=20))
            threading.Thread(target=server.run, args=([listener],), daemon=True, name="phone").start()
            self._server = server
        return ""

    def close(self) -> None:
        with self._lock:
            if self._server:
                self._server.should_exit = True
            self._server = self._secret = None

    def _pages(self, secret: str) -> FastAPI:
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
        host = f"{self.address}:{self.port}"
        most_bytes = AT_ONCE * self.settings.max_file_mb * 1024 * 1024

        @app.middleware("http")
        async def only_with_the_secret(request: Request, call_next):
            given = request.url.path.split("/")[1]
            if (not secrets.compare_digest(given.encode(), secret.encode()) or self._secret != secret or not self.state()["on"]
                    or request.headers.get("host") != host):
                return Response("This link has ended. Scan the QR code on the laptop again.", status_code=404, media_type="text/plain")
            if request.method == "POST":
                size = request.headers.get("content-length", "")
                if not size.isdigit() or int(size) > most_bytes:
                    return JSONResponse({"problem": f"Too large. Send at most {AT_ONCE} photos at a time."}, status_code=413)
            response = await call_next(request)
            response.headers.update({"Content-Security-Policy": "default-src 'none'; style-src 'self'; script-src 'self'; connect-src 'self'; img-src 'self' blob:; frame-ancestors 'none'",
                                     "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"})
            return response

        @app.get("/{key}")
        def page(key: str):
            parts = f'<link rel="stylesheet" href="/{secret}/phone.css"><script src="/{secret}/phone.js" defer></script>'
            return HTMLResponse((HERE / "phone.html").read_text(encoding="utf-8").replace("<!-- parts -->", parts))

        @app.get("/{key}/{name}")
        def part(key: str, name: str):
            return FileResponse(HERE / name) if name in ("phone.css", "phone.js") else Response(status_code=404)

        @app.post("/{key}")
        def send(key: str, files: list[UploadFile] = File(...)):
            biggest, added, refused = self.settings.max_file_mb * 1024 * 1024, 0, []
            for file in files[:AT_ONCE]:
                with self._lock:  # one at a time, so that the count is right
                    if self.received >= MOST:
                        refused.append("This QR code has taken in its last photo. Open a new one on the laptop.")
                        break
                    name = photo_name(file.filename or "", file.content_type or "", self.received + 1)
                    data = file.file.read(biggest + 1) if name else b""
                    if not name:
                        refused.append("Only photos and PDF files can be sent.")
                    elif len(data) > biggest:
                        refused.append(f"Larger than {self.settings.max_file_mb} MB.")
                    else:
                        doc_id, problem = self.take(name, data)
                        if doc_id is None:
                            refused.append(problem)
                        else:
                            added, self.received, self.newest = added + 1, self.received + 1, doc_id
                    self._used = time.monotonic()
            if len(files) > AT_ONCE:
                refused.append(f"Only {AT_ONCE} photos are taken at a time.")
            return {"added": added, "refused": list(dict.fromkeys(refused))}

        return app
