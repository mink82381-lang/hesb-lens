"""Start HESB Lens in its own window.

python -m hesb_lens            the window; closing it stops HESB Lens
python -m hesb_lens --browser  in the browser, until this program is stopped with Ctrl+C"""
import ctypes
import logging
import os
import socket
import sys
import threading
import time
import webbrowser
from pathlib import Path

import httpx
import uvicorn

from . import __version__, window
from .config import ROOT, Settings, load

log = logging.getLogger(__name__)


def running(url: str) -> dict:
    """What the HESB Lens that already uses this address says about itself. Empty when it does not answer."""
    try:
        found = httpx.get(f"{url}/status", timeout=10, trust_env=False).json()
        return {"version": str(found.get("version", "")), "folder": str(found.get("folder", ""))}
    except (httpx.HTTPError, ValueError, AttributeError):
        return {}


def taken(port: int) -> bool:
    with socket.socket() as probe:
        return probe.connect_ex(("127.0.0.1", port)) == 0


def other_problem(found: dict) -> str:
    """Why the HESB Lens that is open cannot be used instead of this one. Empty when it is this one."""
    if found.get("version") and found.get("folder") == str(ROOT):
        return "" if found["version"] == __version__ else "An older HESB Lens is still open. Close it, then open HESB Lens again."
    if found.get("folder"):
        return ("Another copy of HESB Lens is open. It has its own bills.\n\n"
                f"Open now:\n{found['folder']}\n\nYou opened:\n{ROOT}\n\nClose the other one first, then open this one again.")
    if found:
        return "An older HESB Lens is still open. Close it and its black window, then open HESB Lens again."
    return "Another program uses the address that HESB Lens needs. Restart the computer, or change port in settings.toml."


def go_to_running(url: str) -> int | None:
    """HESB Lens is open already. Bring it to the front, or say why that is another one. None: it is just closing."""
    problem = other_problem(running(url))
    if problem:
        window.say(problem)
        return 1
    if sys.platform == "win32":
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # Windows lets only the program that was clicked do this
    try:
        answer = httpx.post(f"{url}/window", timeout=10, trust_env=False).json()
    except (httpx.HTTPError, ValueError):
        return None
    if answer.get("closing"):
        return None
    if not answer.get("shown"):
        webbrowser.open(url)
    return 0


class Alone:
    """Two quick clicks on the icon must not start HESB Lens twice, also while it is still opening or closing."""

    def __init__(self, port: int):
        self.lock = None
        if sys.platform == "win32":
            kernel32 = ctypes.WinDLL("kernel32")
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            self.lock, self.wait = kernel32.CreateMutexW(None, False, f"HESB-Lens-{port}"), kernel32.WaitForSingleObject

    def first(self, wait_ms: int) -> bool:
        return not self.lock or self.wait(self.lock, wait_ms) in (0, 0x80)  # 0x80: the one before it was stopped


class Server(threading.Thread):
    def __init__(self, settings: Settings):
        super().__init__(daemon=True, name="server")
        self.settings, self.server, self.problem = settings, None, ""
        self.show = None  # brings the window to the front

    def run(self):
        try:
            from .web.app import create_app  # takes a few seconds, so the window is there first
            app = create_app(self.settings)
            app.state.show = self.show
            self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=self.settings.port, log_level="warning",
                                                        timeout_graceful_shutdown=5))
            self.server.run()
        except (Exception, SystemExit) as exc:
            log.exception("HESB Lens could not start")
            self.problem = str(exc) or type(exc).__name__

    def ready(self, seconds: float = 120) -> bool:
        end = time.monotonic() + seconds
        while time.monotonic() < end and self.is_alive():
            if self.server and self.server.started:
                return True
            time.sleep(0.05)
        return False

    def stop(self):
        if self.server:
            self.server.config.app.state.closing = self.server.should_exit = True
            self.join(20)


def write_to_file(folder: Path) -> Path:
    """Without a black window, messages go to a file. The one of the time before is kept too."""
    folder.mkdir(parents=True, exist_ok=True)
    file = folder / "hesb-lens.log"
    try:
        if file.exists():
            os.replace(file, folder / "hesb-lens-before.log")
        sys.stdout = sys.stderr = file.open("w", encoding="utf-8", buffering=1)
    except OSError:  # the file is in use
        sys.stdout = sys.stderr = open(os.devnull, "w", encoding="utf-8")
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr, format="%(asctime)s %(name)s: %(message)s")
    return file


def in_browser(settings: Settings, url: str) -> int:
    from .web.app import create_app
    print(f"HESB Lens is starting at {url}\nStop it with Ctrl+C.")
    threading.Timer(1.5, webbrowser.open, (url,)).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, log_level="warning")
    return 0


def in_window(settings: Settings, url: str, file: Path) -> int:
    server = Server(settings)
    failed = lambda: window.say(f"HESB Lens could not start.\n\n{server.problem[:400] or 'It did not answer.'}\n\nDetails: {file}")
    if not window.available():
        server.start()
        if not server.ready():
            failed()
            return 1
        webbrowser.open(url)
        window.say("HESB Lens is open in your browser, because a part of Windows (Microsoft Edge WebView2) is missing here.\n\n"
                   "Leave this message open while you work. OK stops HESB Lens.")
        server.stop()
        return 0
    app = window.AppWindow(url)
    server.show = app.show

    def work():
        server.start()
        if server.ready():
            app.let_it_turn()
            app.open()
        else:
            failed()
            app.close()
    app.run(work)
    server.stop()
    return 1 if server.problem else 0


def main(args: list[str]) -> int:
    browser = "--browser" in args or sys.platform != "win32"
    try:
        settings = load()
    except Exception as exc:  # a mistake in settings.toml
        window.say(f"HESB Lens cannot read settings.toml.\n\n{exc}")
        return 1
    url = f"http://127.0.0.1:{settings.port}"
    alone = Alone(settings.port)
    end = time.monotonic() + 90
    while not alone.first(500):
        if taken(settings.port) and running(url) and (code := go_to_running(url)) is not None:
            return code
        if time.monotonic() > end:
            window.say("HESB Lens is still closing or opening. Wait a minute, then try again.")
            return 1
    if taken(settings.port):
        return go_to_running(url) or 0
    return in_browser(settings, url) if browser else in_window(settings, url, write_to_file(settings.data_dir))


if __name__ == "__main__":
    code = main(sys.argv[1:])
    if sys.stdout:
        sys.stdout.flush()
    os._exit(code)  # the text reader may still be busy with a page; that page is read again next time
