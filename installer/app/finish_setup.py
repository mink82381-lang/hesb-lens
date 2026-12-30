"""The second half of the setup: Ollama (runs the AI), the AI itself, and one real test.

HESB-Lens-Setup.exe starts this after it has unpacked the program. SETUP.cmd starts it again,
for example after the internet was cut off. Every step first looks at what is already there,
so running it twice does no harm. It never touches the documents in data\\.
"""
import hashlib
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

import certifi
import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from hesb_lens.config import load  # noqa: E402

# The official installer of Ollama 0.40.26, the version HESB Lens was tried with.
OLLAMA_VERSION = "0.40.26"
OLLAMA_URL = f"https://github.com/ollama/ollama/releases/download/v{OLLAMA_VERSION}/OllamaSetup.exe"
OLLAMA_SHA256 = "c9863bd8abebee1edc956b10513ee80e553e8a9e23c23b3b2ba342e9d4ffcd66"
OLLAMA_SIZE = 2_109_369_192
OLDEST_OLLAMA = (0, 40, 25)   # older ones were not tried with the faster AI

WEBVIEW2_URL = "https://go.microsoft.com/fwlink/p/?LinkId=2124703"   # Microsoft's own small installer
AI_SOURCE = "hf.co/unsloth/Qwen3.5-4B-MTP-GGUF:Q4_K_M"   # Qwen3.5 4B, Apache 2.0
GB = 1_000_000_000


class Stop(Exception):
    """Setup cannot go on. The text says what the person can do."""


def say(text=""):
    """Whole words on every line of the 80 column window, with the same indent."""
    for line in text.split("\n"):
        indent = " " * (len(line) - len(line.lstrip()))
        print("\n".join(textwrap.wrap(line, 78, subsequent_indent=indent, break_long_words=False)) or line, flush=True)


def step(number, text):
    say(f"\n[{number} of 4] {text}")


def number_of(version: str) -> tuple:
    return tuple(int(p) if p.isdigit() else 0 for p in version.split("-")[0].split(".")[:3])


def progress(done: int, total: int, started: float, already: int = 0):
    speed = (done - already) / max(time.monotonic() - started, 0.1)
    left = (total - done) / speed if speed > 0 else 0
    print(f"\r      {done / GB:5.2f} of {total / GB:.2f} GB   {100 * done / total:3.0f}%   about {max(1, round(left / 60))} min left   ",
          end="", flush=True)


# --- this computer ---------------------------------------------------------------------------

def graphics_memory_gb() -> float:
    """Memory of the largest NVIDIA graphics card, 0 when there is none."""
    tool = shutil.which("nvidia-smi")
    if not tool:
        return 0
    try:
        out = subprocess.run([tool, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout
        return max((float(x) / 1024 for x in out.split() if x.replace(".", "").isdigit()), default=0)
    except (OSError, subprocess.SubprocessError):
        return 0


def be_patient():
    """Without a graphics card one page can take longer than the usual 5 minutes, so HESB Lens waits longer."""
    file = ROOT / "settings.toml"
    text = file.read_text(encoding="utf-8")
    if "ai_timeout_seconds = 300 " in text:
        file.write_text(text.replace("ai_timeout_seconds = 300 ", "ai_timeout_seconds = 1800 "), encoding="utf-8")


def look_at_computer(need_ollama: bool, need_ai: bool):
    card = graphics_memory_gb()
    if card >= 5.5:
        say(f"      NVIDIA graphics card with {card:.0f} GB: good.")
    elif card:
        say(f"      NVIDIA graphics card with {card:.0f} GB. HESB Lens was tested with 6 GB, so it can be slower here.")
    else:
        say("      No NVIDIA graphics card was found. HESB Lens will work, but reading one bill can take minutes.")
        be_patient()
    # The program folder of Ollama and the AI both go to the user's own drive unless OLLAMA_MODELS says otherwise.
    need = (7 if need_ollama else 0) + (4 if need_ai else 0)
    free = shutil.disk_usage(Path.home()).free / GB
    if need and free < need:
        raise Stop(f"There is not enough free space: {free:.0f} GB free, about {need} GB needed on the drive of {Path.home()}.")
    if need:
        say(f"      Free space: {free:.0f} GB, about {need} GB needed: good.")


# --- WebView2, which draws the window of HESB Lens ----------------------------------------------

def has_window_part() -> bool:
    if sys.platform != "win32":
        return True
    import winreg
    key = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\WOW6432Node\\" + key), (winreg.HKEY_LOCAL_MACHINE, "SOFTWARE\\" + key), (winreg.HKEY_CURRENT_USER, "SOFTWARE\\" + key)):
        try:
            with winreg.OpenKey(root, path) as found:
                if winreg.QueryValueEx(found, "pv")[0] not in ("", "0.0.0.0"):
                    return True
        except OSError:
            pass
    return False


def get_window_part():
    """Windows 11 has it, and nearly every Windows 10. Without it HESB Lens opens in the browser, so this never stops the setup."""
    if has_window_part():
        return
    say("      Installing Microsoft Edge WebView2, the part of Windows that shows the HESB Lens window.")
    with tempfile.TemporaryDirectory() as folder:
        file = Path(folder) / "MicrosoftEdgeWebview2Setup.exe"
        try:
            with httpx.stream("GET", WEBVIEW2_URL, follow_redirects=True, timeout=60, verify=trust()) as reply:
                reply.raise_for_status()
                file.write_bytes(reply.read())
            # The file changes with every version, so its signature is checked, not a fixed SHA-256
            signed = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                     "$s = Get-AuthenticodeSignature -LiteralPath $env:HESB_FILE; if ($s.Status -eq 'Valid') { $s.SignerCertificate.Subject }"],
                                    env={**os.environ, "HESB_FILE": str(file)}, capture_output=True, text=True, timeout=120).stdout
            if "O=Microsoft Corporation" in signed:
                subprocess.run([str(file), "/silent", "/install"], timeout=900)
        except (httpx.HTTPError, OSError, subprocess.SubprocessError) as exc:
            say(f"      It did not work ({type(exc).__name__}).")
    if not has_window_part():
        say("      It is still missing. HESB Lens will open in the browser instead.")


# --- Ollama ----------------------------------------------------------------------------------

def ollama_version(url: str) -> str:
    try:
        return httpx.get(f"{url}/api/version", timeout=3, trust_env=False).json().get("version", "")
    except (httpx.HTTPError, ValueError, AttributeError):
        return ""


def ollama_folder() -> Path | None:
    places = [Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama", Path(os.environ.get("ProgramFiles", "")) / "Ollama"]
    found = shutil.which("ollama")
    if found:
        places.insert(0, Path(found).parent)
    return next((p for p in places if (p / "ollama.exe").is_file()), None)


def wait_for_ollama(url: str, seconds: int) -> str:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if version := ollama_version(url):
            return version
        time.sleep(1)
    return ""


def start_ollama(url: str) -> str:
    folder = ollama_folder()
    if not folder:
        return ""
    app = folder / "ollama app.exe"
    command = [str(app)] if app.is_file() else [str(folder / "ollama.exe"), "serve"]
    quiet = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    subprocess.Popen(command, creationflags=quiet, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return wait_for_ollama(url, 60)


def trust() -> ssl.SSLContext:
    """The certificates of Windows (a company network may need them) and the usual public ones."""
    context = ssl.create_default_context()
    context.load_verify_locations(certifi.where())
    return context


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def download(url: str, target: Path, size: int, sha256: str, tries: int = 5):
    """Goes on where an interrupted download stopped. The file is used only when its checksum is right."""
    for attempt in range(1, tries + 1):
        have = target.stat().st_size if target.exists() else 0
        if have > size:
            target.unlink()
            have = 0
        if have < size:
            try:
                headers = {"Range": f"bytes={have}-"} if have else {}
                with httpx.stream("GET", url, headers=headers, follow_redirects=True, timeout=60, verify=trust()) as reply:
                    reply.raise_for_status()
                    if reply.status_code != 206:
                        have = 0
                    started, done, shown = time.monotonic(), have, 0.0
                    with target.open("ab" if have else "wb") as f:
                        for block in reply.iter_bytes(1 << 20):
                            f.write(block)
                            done += len(block)
                            if time.monotonic() - shown > 1:
                                shown = time.monotonic()
                                progress(done, size, started, have)
                say()
            except httpx.HTTPError as exc:
                say(f"\n      The connection was lost ({type(exc).__name__}). Attempt {attempt} of {tries}.")
                time.sleep(min(3 * attempt, 10))
                continue
        if target.stat().st_size == size and checksum(target) == sha256:
            return
        if target.stat().st_size >= size:
            say("      The downloaded file was damaged. It is downloaded again.")
            target.unlink()
    raise Stop("Ollama could not be downloaded. Check the internet connection, then open SETUP.cmd in the HESB Lens folder. "
               "It goes on from here.")


def install_ollama(url: str) -> str:
    folder = Path(tempfile.gettempdir()) / "hesb-lens-setup"
    folder.mkdir(exist_ok=True)
    file = folder / f"OllamaSetup-{OLLAMA_VERSION}.exe"
    download(OLLAMA_URL, file, OLLAMA_SIZE, OLLAMA_SHA256)
    say("      Installing Ollama. This takes a minute or two.")
    # The same switches as Ollama's own install.ps1. It installs for this user only, without an administrator.
    code = subprocess.run([str(file), "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"]).returncode
    if code:
        raise Stop(f"The Ollama installer stopped with code {code}. Install Ollama yourself from https://ollama.com/download, then open SETUP.cmd again.")
    shutil.rmtree(folder, ignore_errors=True)
    return wait_for_ollama(url, 30) or start_ollama(url)


def get_ollama(url: str) -> str:
    version = ollama_version(url) or start_ollama(url)
    if version and number_of(version) >= OLDEST_OLLAMA:
        say(f"      Ollama {version} is already here.")
        return version
    if version:
        say(f"      Ollama {version} is older than the one HESB Lens was tested with. It is updated to {OLLAMA_VERSION}; its models stay.")
    else:
        say("      Ollama is the free program that runs the AI. Downloading it from Ollama (2.1 GB).")
    version = install_ollama(url)
    if not version:
        raise Stop("Ollama is installed but does not answer. Restart the computer, then open SETUP.cmd in the HESB Lens folder.")
    say(f"      Ollama {version} is ready.")
    return version


# --- the AI ----------------------------------------------------------------------------------

def has_model(url: str, name: str) -> bool:
    try:
        models = httpx.get(f"{url}/api/tags", timeout=10, trust_env=False).json().get("models") or []
    except (httpx.HTTPError, ValueError):
        return False
    return any(m.get("name") in (name, name + ":latest") for m in models)


def pull(url: str, name: str, tries: int = 5):
    """Ollama downloads the AI itself and goes on where it stopped."""
    import json
    problem = ""
    for attempt in range(1, tries + 1):
        parts, started, shown, first = {}, time.monotonic(), 0.0, None
        try:
            with httpx.stream("POST", f"{url}/api/pull", json={"model": name}, timeout=httpx.Timeout(10, read=300), trust_env=False) as reply:
                for line in reply.iter_lines():
                    if not line.strip():
                        continue
                    news = json.loads(line)
                    if news.get("error"):
                        raise ValueError(news["error"])
                    if news.get("status") == "success":
                        say()
                        return
                    if news.get("total"):
                        parts[news.get("digest")] = (news.get("completed", 0), news["total"])
                        done, total = (sum(x) for x in zip(*parts.values()))
                        first = done if first is None else first
                        if time.monotonic() - shown > 1:
                            shown = time.monotonic()
                            progress(done, total, started, first)
            problem = "it stopped early"
        except (httpx.HTTPError, ValueError) as exc:
            problem = str(exc) or type(exc).__name__
        say(f"\n      Not finished yet: {problem[:200]}. Attempt {attempt} of {tries}.")
        time.sleep(min(3 * attempt, 10))
    raise Stop("The AI could not be downloaded. Check the internet connection, then open SETUP.cmd in the HESB Lens folder. It goes on from here.")


def make_faster_ai(name: str):
    folder = ollama_folder()
    program = str(folder / "ollama.exe") if folder else shutil.which("ollama")
    if not program:
        raise Stop("The program ollama.exe was not found. Restart the computer, then open SETUP.cmd again.")
    done = subprocess.run([program, "create", name, "-f", str(ROOT / "tools" / "faster-ai.Modelfile")],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if done.returncode:
        raise Stop(f"The AI was downloaded but could not be set up: {done.stderr.strip()[-300:]}")


def get_ai(url: str, settings) -> None:
    if has_model(url, settings.fast_model):
        say("      The AI is already here.")
        return
    say("      Downloading Qwen3.5 4B, the free AI that reads the bills (3.5 GB). This is the longest step.")
    pull(url, AI_SOURCE)
    make_faster_ai(settings.fast_model)
    if not has_model(url, settings.fast_model):
        raise Stop("The AI was set up, but Ollama does not list it. Open SETUP.cmd again.")
    say("      The AI is ready.")


# --- all of it -------------------------------------------------------------------------------

def main() -> int:
    settings = load()
    url = settings.ollama_url.rstrip("/")
    say("HESB Lens setup\nYou can use the computer while this runs. Keep this window open.")
    try:
        step(1, "Looking at this computer")
        version = ollama_version(url)
        look_at_computer(not version and not ollama_folder(), not has_model(url, settings.fast_model))
        get_window_part()
        step(2, "Ollama, which runs the AI")
        get_ollama(url)
        step(3, "The AI that reads the bills")
        get_ai(url, settings)
    except Stop as why:
        say(f"\nSETUP IS NOT FINISHED\n{why}")
        return 1
    step(4, "Testing with two sample receipts (up to 10 minutes without a graphics card)\n")
    good = subprocess.run([sys.executable, "-m", "hesb_lens.check"], cwd=ROOT).returncode == 0
    if good:
        say("\nHESB LENS IS READY. Open it from the desktop or the Start menu.")
        return 0
    say("\nEverything is installed, but the test above found something. You can still open HESB Lens. "
        "To test again, open CHECK.cmd in the HESB Lens folder.")
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        say("\nStopped. Open SETUP.cmd in the HESB Lens folder to go on.")
        sys.exit(1)
