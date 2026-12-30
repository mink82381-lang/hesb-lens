"""Uses the real HESB Lens window on Windows, as a person would, and takes pictures of the screen.

    python installer/try_window.py PICTURES_FOLDER PROGRAM [ARGUMENTS]
Needs playwright (it only connects to the window), websockets, httpx and pillow. HESB Lens must be closed before."""
import ctypes
import json
import os
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

import httpx
from PIL import ImageGrab
from websockets.sync.client import connect as socket
from playwright.sync_api import Error as PlaywrightError, sync_playwright

pictures, command = Path(sys.argv[1]), sys.argv[2:]
pictures.mkdir(parents=True, exist_ok=True)
URL, user32 = "http://127.0.0.1:8765", ctypes.windll.user32
user32.SetProcessDPIAware()
user32.SystemParametersInfoW(0x1043, 0, ctypes.c_void_p(1), 2)  # "Animation effects" on; Windows Server has them off
env = {**os.environ, "HESB_LENS_TEST_PORT": "9333"}


def windows() -> list[tuple[int, str, str]]:
    """Every visible window with a title: its handle, class and title."""
    found = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def one(handle, _):
        title, name = ctypes.create_unicode_buffer(300), ctypes.create_unicode_buffer(300)
        user32.GetWindowTextW(handle, title, 300), user32.GetClassNameW(handle, name, 300)
        if user32.IsWindowVisible(handle) and title.value:
            found.append((handle, name.value, title.value))
        return True
    user32.EnumWindows(one, 0)
    return found


def ours(kind: str) -> list[int]:
    return [h for h, name, title in windows() if title == "HESB Lens" and name.startswith(kind)]


def until(what, seconds: float, name: str):
    end, last = time.monotonic() + seconds, ""
    while time.monotonic() < end:
        try:
            if value := what():
                return value
        except Exception as exc:  # not there yet
            last = str(exc)[:300]
        time.sleep(0.2)
    picture("problem")
    print(subprocess.run(["powershell", "-Command", "Get-CimInstance Win32_Process | Where-Object Name -match 'webview|python|HESB' | ForEach-Object { $_.Name + ' ' + $_.CommandLine.Substring(0, [Math]::Min(700, $_.CommandLine.Length)) }"], capture_output=True, text=True).stdout)
    raise SystemExit(f"PROBLEM: {name}\nWindows: {windows()}\n{last}")


def picture(name: str):
    image = ImageGrab.grab()
    image.save(pictures / f"{name}.png")
    if os.environ.get("PRINT_PICTURES"):  # for a computer whose files cannot be fetched
        import base64, io
        small = io.BytesIO()
        image.convert("RGB").save(small, "JPEG", quality=70)
        print(f"PICTURE {name} {base64.b64encode(small.getvalue()).decode()}", flush=True)


def status():
    return httpx.get(f"{URL}/status", timeout=5, trust_env=False).json()


def closed():
    try:
        status()
    except httpx.HTTPError:
        return not [w for w in windows() if w[2].startswith("HESB Lens")]
    return False


def start():
    return subprocess.Popen(command, env=env)


def good(text: str):
    print("[OK]", text, flush=True)


def go(page, address: str):
    """HESB Lens may be on its way to another page by itself, for example to a document that was just read."""
    for last in (False, False, True):
        try:
            page.goto(address)
            return page.wait_for_load_state("networkidle")
        except PlaywrightError as exc:
            if last or "interrupted by another navigation" not in str(exc):
                raise
            page.wait_for_timeout(1500)


before = {title for _, _, title in windows()}
began = time.monotonic()
start()
form = until(lambda: ours("WindowsForms"), 60, "the window did not open")[0]
good(f"The window is there after {time.monotonic() - began:.1f} s")
picture("1-opening")
LOOK = """(() => { const v = document.querySelector('#lens-intro[data-startup] video'); return v && JSON.stringify({time: v.currentTime,
 playing: !!document.querySelector('.lens-playing'), still: matchMedia('(prefers-reduced-motion: reduce)').matches}) })()"""


timeline = []


def turning():
    """The 3D H of the opening screen: how far it has turned. The screen is gone when the pages are ready."""
    tab = next(t for t in httpx.get("http://127.0.0.1:9333/json", trust_env=False, timeout=5).json() if t["type"] == "page")
    with socket(tab["webSocketDebuggerUrl"], origin=None) as line:
        line.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": LOOK}}))
        found = json.loads(line.recv(timeout=5))["result"]["result"].get("value")
    timeline.append(f"{time.monotonic() - began:.1f} s {tab['url'][:30]} {found}")
    if found is None:
        assert tab["url"].startswith(URL), tab["url"]
        print("\n".join(timeline))
        raise SystemExit("PROBLEM: the opening screen was gone before the H turned")
    found = json.loads(found)
    return found if found["playing"] and found["time"] > 0.4 else None


seen = until(turning, 30, "the 3D H does not turn")
picture("1b-turning")
print("\n".join(timeline))
good(f"The opening screen after {time.monotonic() - began:.1f} s: {seen}")
until(status, 120, "the pages did not start")
with sync_playwright() as p:
    def connect():
        found = p.chromium.connect_over_cdp("http://127.0.0.1:9333")
        return found if found.contexts and found.contexts[0].pages else found.close()
    browser = until(connect, 30, "no connection to the window")
    page = browser.contexts[0].pages[0]
    page.wait_for_url(URL + "/**", timeout=60_000)
    page.wait_for_load_state("networkidle")
    good(f"The front page is there after {time.monotonic() - began:.1f} s: {page.title()}")
    time.sleep(2)
    picture("2-front-page")
    new = [t for _, name, t in windows() if t not in before and name in ("ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "Chrome_WidgetWin_1")]
    assert not new, f"a black window or a browser window opened too: {new}"
    good("No black window and no browser window")

    user32.ShowWindow(form, 6)  # minimised
    start()
    until(lambda: not user32.IsIconic(form), 60, "a second click did not bring the window back")
    time.sleep(3)
    assert len(ours("WindowsForms")) == 1
    good("A second click brings the same window back")

    httpx.post(f"{URL}/ai", data={"use": "off"}, trust_env=False)  # this looks at the window, not at the AI
    go(page, f"{URL}/upload")
    page.set_input_files("#files", str(Path(__file__).resolve().parent.parent / "samples" / "receipt.png"))
    until(lambda: (lambda c: c["review"] + c["ready"] + c["approved"])(status()["counts"]), 120, "the sample was not read")
    go(page, f"{URL}/documents/1")
    page.wait_for_load_state("networkidle")
    time.sleep(1)
    picture("3-document")
    good("A receipt was added and read in the window")

    go(page, f"{URL}/overview")
    page.evaluate("open('/documents/1/page/0.jpg', '_blank')")
    until(lambda: [w for w in windows() if w[2] == "HESB Lens picture"], 20, "the picture did not open in a small window")
    time.sleep(1)
    picture("4-picture-window")
    page.wait_for_timeout(500)  # lets playwright notice the new window
    good("A picture opens in a small window")  # it stays open, and must close together with HESB Lens

    go(page, f"{URL}/documents/1")
    page.locator("form [name=seller]").first.fill("A changed name")
    assert page.title().startswith("• ")
    user32.PostMessageW(form, 0x0010, 0, 0)  # the X of the window
    dialog = until(lambda: ours("#32770"), 20, "it closed without asking about the changes")[0]
    time.sleep(1)
    picture("6-not-saved")
    user32.PostMessageW(dialog, 0x0111, 2, 0)  # Cancel
    time.sleep(2)
    assert ours("WindowsForms") and status()
    good("It asks before it closes a page with changes, and Cancel keeps it open")
    go(page, f"{URL}/overview")  # leaving the page asks as well; playwright says yes
    page.wait_for_load_state("networkidle")
    browser.close()

began = time.monotonic()
user32.PostMessageW(form, 0x0010, 0, 0)
until(closed, 40, "it did not stop")
good(f"Closing the window stops HESB Lens ({time.monotonic() - began:.1f} s)")
start()  # at once, while the one before may still be tidying up
until(lambda: ours("WindowsForms") and status(), 120, "it did not open again")
time.sleep(3)
good("It opens again at once")

# Playwright changes how files are saved, so this window is steered without it
tab = until(lambda: next((t for t in httpx.get("http://127.0.0.1:9333/json", trust_env=False).json() if t["type"] == "page" and t["url"].startswith(URL)), None), 60, "no page")
known = {h for h, _, _ in windows()}
with socket(tab["webSocketDebuggerUrl"], origin=None) as line:
    line.send(json.dumps({"id": 1, "method": "Runtime.evaluate", "params": {"expression": "location.href = '/export.xlsx?all=1'"}}))
    dialog = until(lambda: [h for h, name, _ in windows() if name == "#32770" and h not in known], 30, "no question where to save the Excel file")[0]
time.sleep(2)
picture("5-save-excel")
downloads = Path.home() / "Downloads"
user32.PostMessageW(dialog, 0x0111, 1, 0)  # Save
file = until(lambda: next(iter(downloads.glob("HESB-Lens-all*.xlsx")), None), 30, "the Excel file was not saved")
time.sleep(2)
assert file.read_bytes()[:2] == b"PK"
picture("7-saved")
good(f"Excel asks where to save, and the file is there: {file.name}")
user32.PostMessageW(ours("WindowsForms")[0], 0x0010, 0, 0)
until(closed, 40, "it did not stop the second time")
print("The window works.")
