"""HESB Lens in a window of its own, as other programs have, instead of in the browser.

The pages are drawn by WebView2, a part of Windows 10 and 11. When it is missing, HESB Lens opens in the browser.
Closing the window stops HESB Lens."""
import ctypes
import logging
import os
import sys
import threading
import threading
import webbrowser
from pathlib import Path

log = logging.getLogger(__name__)
NAME = "HESB Lens"
ICON = Path(__file__).parent / "web" / "static" / "hesb-lens.ico"
UNSAVED = "• "  # app.js puts this before the title of a page with changes that are not saved
WAITING = """<!DOCTYPE html><html lang="en"><meta charset="utf-8"><title>HESB Lens</title><style>
html{height:100%}body{height:100%;margin:0;display:grid;place-content:center;justify-items:center;gap:22px;background:#f7f7fc;color:#23213a;font:600 17px "Segoe UI",sans-serif}
svg{width:76px}p{margin:0}</style><body>MARK<p>Opening HESB Lens…</p></body></html>"""


def say(text: str, ask: bool = False) -> bool:
    """A message of Windows. With ask, the person chooses OK or Cancel; the answer is True for OK."""
    log.warning("Message to the person: %s", text)
    if sys.platform != "win32":
        print(text)
        return True
    return ctypes.windll.user32.MessageBoxW(None, text, NAME, (0x1 if ask else 0x0) | 0x30 | 0x10000) == 1


def available() -> bool:
    """Can this computer show the window?"""
    if sys.platform != "win32":
        return False
    try:
        from webview.platforms import winforms
        return bool(winforms.is_chromium)
    except Exception:  # whatever is wrong with it, the browser still works
        log.exception("The window cannot be shown")
        return False


def same_site(address: str, home: str) -> bool:
    return address == home or address.startswith(home + "/")


class AppWindow:
    def __init__(self, home: str):
        import webview
        from webview.platforms import edgechromium

        def new_window(browser, sender, args):
            """A picture that opens beside the page gets a small window. Other websites belong in the browser."""
            args.Handled = True
            address = str(args.Uri)
            if same_site(address, home):
                threading.Thread(target=self._beside, args=(address,), daemon=True).start()
            else:
                webbrowser.open(address)

        edgechromium.EdgeChrome.on_new_window_request = new_window
        self.webview, self.home = webview, home
        webview.settings["ALLOW_DOWNLOADS"] = True  # asks where to save the Excel file
        webview.settings["ALLOW_FILE_URLS"] = False
        if os.environ.get("HESB_LENS_TEST_PORT"):  # only for installer/try_window.py
            webview.settings["REMOTE_DEBUGGING_PORT"] = int(os.environ["HESB_LENS_TEST_PORT"])
        if Path(sys.executable).name.lower().startswith("python"):  # else the taskbar shows it as Python
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("HESBLens.HESBLens")
        mark = (ICON.parent / "mark.svg").read_text(encoding="utf-8")
        self.window = webview.create_window(NAME, html=WAITING.replace("MARK", mark), width=1360, height=860, min_size=(760, 560),
                                            maximized=True, background_color="#F7F7FC", text_select=True, zoomable=True)
        self.window.events.before_show += lambda: self._prepare(self.window)
        self.window.events.closing += self._may_close
        self.window.events.closed += self._close_others

    def _beside(self, address: str):
        other = self.webview.create_window(f"{NAME} picture", address, width=760, height=900, min_size=(320, 320), text_select=True, zoomable=True)
        other.events.before_show += lambda: self._prepare(other)

    def _close_others(self):
        for other in list(self.webview.windows):
            other.destroy()

    @staticmethod
    def _prepare(window):
        def ready(sender, args):
            if args.IsSuccess:
                settings = window.native.webview.CoreWebView2.Settings
                settings.AreBrowserAcceleratorKeysEnabled = True  # Ctrl+P, Ctrl+F, F5
                settings.AreDefaultContextMenusEnabled = True     # copy and paste with the right mouse button
        window.native.webview.CoreWebView2InitializationCompleted += ready

    def _may_close(self):
        """Runs before the window closes. False keeps it open."""
        core = self.window.native.webview.CoreWebView2
        if core is not None and str(core.DocumentTitle).startswith(UNSAVED):
            return say("You have changes on this page that are not saved.\n\nClose HESB Lens without saving them?", ask=True)
        return True

    def show(self):
        """Another click on the icon brings this window to the front."""
        handle, user32 = self.window.native.Handle.ToInt32(), ctypes.windll.user32
        if user32.IsIconic(handle):
            user32.ShowWindow(handle, 9)
        user32.SetForegroundWindow(handle)

    def open(self, path: str = "/"):
        self.window.load_url(self.home + path)

    def close(self):
        self.window.destroy()

    def run(self, work):
        """Shows the window until the person closes it. work runs beside it."""
        folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / NAME / "window"
        folder.mkdir(parents=True, exist_ok=True)
        self.webview.start(work, private_mode=False, storage_path=str(folder), icon=str(ICON))
