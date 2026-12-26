"""Start HESB Lens and open it in the browser."""
import socket
import sys
import threading
import webbrowser

import httpx
import uvicorn

from . import __version__
from .config import load
from .web.app import create_app


def running_version(url: str) -> str:
    """The version of the HESB Lens that already uses this address, or "" when it does not say."""
    try:
        return str(httpx.get(f"{url}/status", timeout=10, trust_env=False).json().get("version", ""))
    except (httpx.HTTPError, ValueError, AttributeError):
        return ""


def main() -> int:
    settings = load()
    url = f"http://127.0.0.1:{settings.port}"
    with socket.socket() as probe:
        if probe.connect_ex(("127.0.0.1", settings.port)) == 0:
            if running_version(url) != __version__:
                print("An older HESB Lens is still open, so the update is not in use yet.\n"
                      "Close every other HESB Lens window, then open START.cmd again.")
                return 1
            print(f"HESB Lens is already running at {url}")
            webbrowser.open(url)
            return 0
    print(f"HESB Lens is starting at {url}\nKeep this window open. Close it to stop HESB Lens.")
    threading.Timer(1.5, webbrowser.open, (url,)).start()
    uvicorn.run(create_app(settings), host="127.0.0.1", port=settings.port, log_level="warning")
    return 0


if __name__ == "__main__":
    sys.exit(main())
