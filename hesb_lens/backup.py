"""Copies of all data in a second place, made without anyone having to remember, and the way back.

A backup is one ZIP file with the database and every document. It is written under another name first, read back, and only then
called a backup, so a drive that is pulled out halfway never leaves a file that looks fine. Nothing in it is encrypted.

Bringing a backup back happens in two steps. The backup is unpacked and checked while HESB Lens runs; the folders change places at
the next start, before the database is opened. What was there before is moved aside and never deleted."""
import ctypes
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from contextlib import closing
from datetime import datetime
from pathlib import Path

from . import __version__
from .config import ROOT
from .db import Store
from .history import now
from .ingest import opens

log = logging.getLogger(__name__)

FOLDER = "HESB Lens backup"             # made inside the place that the person chose
MARK = "hesb-lens-place.json"           # lies in that folder, so the same drive is known again under another letter
ABOUT = "hesb-lens-backup.json"         # inside every ZIP
DB = "hesb-lens.db"
NAME = re.compile(r"HESB-Lens-\d{4}-\d\d-\d\d-\d\d\.\d\d\.\d\d(-\d+)?\.zip")
PART = re.compile(r" .+ to .+\.pdf$")   # the name that split_bills gives
INSIDE = re.compile(r"data/documents/\d{1,12}/[A-Za-z0-9][\w.-]{0,80}")
READY, ASIDE = "restore-ready", "before-restore-"
TEMP = "tmp-backup-"
LOOK_EVERY = 20                         # seconds between two looks
WAIT = 120                              # at least this long between two automatic backups
KEEP_NEWEST, KEEP_DAYS = 3, 7           # the newest ones, and the last one of each of the newest days
CLOUDS = {"onedrive": "OneDrive", "dropbox": "Dropbox", "google drive": "Google Drive", "my drive": "Google Drive"}


class Problem(Exception):
    """A sentence for the person."""


class DeletedMeanwhile(Problem):
    """The copy of the database still has a document that is gone. The backup starts again."""


def size_words(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.1f} MB" if n >= 1e5 else f"{max(1, round(n / 1e3))} KB"


def drives() -> list[tuple[str, str]]:
    """[(root, name)] of every drive in use on Windows, for example ("E:\\", "KINGSTON")."""
    if sys.platform != "win32":
        return []
    found, k = [], ctypes.windll.kernel32
    k.SetThreadErrorMode(1, None)  # an empty card reader must not open a window
    in_use = k.GetLogicalDrives()
    for n in range(26):
        root, label = f"{chr(65 + n)}:\\", ctypes.create_unicode_buffer(261)
        if in_use >> n & 1 and k.GetDriveTypeW(ctypes.c_wchar_p(root)) in (2, 3, 4) and k.GetVolumeInformationW(
                ctypes.c_wchar_p(root), label, 261, None, None, None, None, 0):
            found.append((root, label.value))
    return found


def cloud(path: Path) -> str:
    """The name of the online storage that this folder belongs to, or ""."""
    return next((name for part in path.parts for word, name in CLOUDS.items() if part.lower().startswith(word)), "")


def _is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def _device(path: Path) -> int:
    try:
        return path.stat().st_dev
    except OSError:
        return -1


def _read_json(path: Path) -> dict:
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
        return found if isinstance(found, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, value: dict) -> None:
    part = path.with_name(path.name + ".part")
    part.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(part, path)


def _content(db: Path) -> tuple[str, dict[int, tuple[str, str]]]:
    """(a fingerprint of everything in the database, {document: (its fingerprint, its name)}). Raises when the database is damaged."""
    seen = hashlib.sha256()
    with closing(sqlite3.connect(db)) as c:
        if c.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("damaged")
        for line in c.iterdump():
            seen.update(line.encode("utf-8", "surrogatepass"))
        return seen.hexdigest(), {i: (sha, name) for i, sha, name in c.execute("SELECT id, sha256, name FROM documents")}


def _fine(data: bytes | None, sha: str, name: str) -> bool:
    """Is this the file that was added? One bill out of a PDF with several has the fingerprint of the whole PDF, see
    ingest.split_bills, so for such a bill the file only has to open.
    A stored name is cut at 200 characters, so the end of such a name says nothing."""
    if not data:
        return False
    return hashlib.sha256(data).hexdigest() == sha or bool(PART.search(name) or len(name) == 200) and opens(data)


def _version(text: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", text)[:3])


def about(path: Path) -> dict | None:
    """What a backup says about itself, or None when it is no whole backup."""
    try:
        with zipfile.ZipFile(path) as z:
            found = json.loads(z.read(ABOUT))
        return {"file": path.name, "size": path.stat().st_size, "made_at": str(found["made_at"]), "documents": int(found["documents"]),
                "version": str(found["version"]), "source": str(found["source"]), "computer": str(found.get("computer", "")), "missing": [int(i) for i in found.get("missing", [])],
                "files": {int(i): str(sha) for i, sha in found.get("files", {}).items()}}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, zipfile.BadZipFile):
        return None


class Backup(threading.Thread):
    def __init__(self, store: Store):
        super().__init__(daemon=True, name="backup")
        self.store = store
        self.file = store.folder / "backup.json"  # not in the database: a backup that is brought back must not change the place
        self.memory = {"place": "", "place_id": "", "inside": "", "source": uuid.uuid4().hex, "last": None} | _read_json(self.file)
        self.lock = threading.RLock()
        self.wake = threading.Event()
        self.problem, self.changed, self.here, self.working = "", False, False, ""
        self._seen, self._found, self._next, self._stopping, self._asked, self.paused = None, "", 0.0, False, False, False
        for left in store.folder.glob(TEMP + "*"):  # HESB Lens was closed in the middle of a backup
            shutil.rmtree(left, ignore_errors=True)

    # --- the thread ---
    def run(self) -> None:
        while not self._stopping:
            asked, self._asked = self._asked, False
            self.look(asked)
            self.wake.wait(LOOK_EVERY)
            self.wake.clear()

    def stop(self) -> None:
        self._stopping = True
        self.wake.set()

    def ask(self) -> None:
        """The person wants a backup now. The thread makes it, and the page shows how far it is."""
        self._asked, self.working = True, "Making a backup"
        self.wake.set()

    def look(self, at_once: bool = False) -> bool:
        """See what changed and make a backup when one is due. at_once: the person asked for it."""
        with self.lock:
            try:
                return self._look(at_once)
            except Problem as exc:
                self.problem = str(exc)
            except sqlite3.DatabaseError:
                log.exception("The database could not be read for a backup")
                self.problem = "The database could not be read, so nothing was copied. Your older backups were kept."
            except OSError as exc:
                log.exception("The backup failed")
                self.problem = self._why(exc)
            except Exception as exc:  # keep looking whatever happens
                log.exception("The backup failed")
                self.problem = f"Something unexpected went wrong ({type(exc).__name__})."
            finally:
                self.working = ""
            self.changed, self._next = True, time.monotonic() + WAIT
            return False

    def _look(self, at_once: bool) -> bool:
        if not self.memory["place"]:
            self.problem, self.here = "", False
            return False
        folder, self.paused = self.find(), False
        self.here, last = folder is not None, self.memory["last"]
        stats = self._stats()
        if stats != self._seen:  # the files are read only when something was written
            with tempfile.TemporaryDirectory(dir=self.store.folder, prefix=TEMP) as temp:
                self._found = self._snapshot(Path(temp) / DB)[0]
            self._seen = stats
        gone = self.here and last and not self._whole(folder / last["file"], last["size"])
        self.changed = not last or last["content"] != self._found or bool(gone)
        if not self.here:
            self.problem, self._next = self._missing(), 0.0  # a backup at once when it is plugged in again
            return False
        if not at_once:
            if not self.changed:
                self.problem = ""
                return False
            if time.monotonic() < self._next:
                return False
            if self.empty_beside_backups():
                self.problem, self.paused = "", True
                return False
        for n in range(3):
            try:
                self._make(folder)
                return True
            except DeletedMeanwhile:
                if n == 2:
                    raise

    # --- the place ---
    def choose(self, text: str) -> str:
        """Use this folder from now on. Returns what is wrong with it, or ""."""
        text = text.strip().strip('"')
        path = Path(text).expanduser()
        if not text or not path.is_absolute():
            return "Type the whole address of a folder, for example E:\\ or C:\\Users\\you\\OneDrive."
        if not _is_dir(path):
            return f"HESB Lens cannot open {text}. Plug the drive in, or check the address."
        for own in (self.store.folder, ROOT):
            if path.resolve().is_relative_to(own.resolve()):
                return "This folder is inside HESB Lens itself, so it would be lost together with it. Choose another place."
        folder = path if path.name == FOLDER else path / FOLDER
        with self.lock:
            try:
                folder.mkdir(exist_ok=True)
                mark = _read_json(folder / MARK)
                if not mark.get("id"):
                    mark = {"id": uuid.uuid4().hex, "about": "HESB Lens uses this file to know this place again."}
                _write_json(folder / MARK, mark)  # also shows that this place can be written to
            except OSError as exc:
                return f"HESB Lens cannot write in {text} ({exc.strerror or type(exc).__name__}). Choose another place."
            root = next((r for r, _ in drives() if folder.is_relative_to(r)), "")
            self.memory |= {"place": str(folder), "place_id": mark["id"], "inside": str(folder.relative_to(root)) if root else "", "last": None}
            _write_json(self.file, self.memory)
            self.problem, self.here, self.changed, self._next = "", True, True, 0.0
        self.wake.set()
        return ""

    def forget(self) -> None:
        """No automatic backup any more. The backups that were made stay where they are."""
        with self.lock:
            self.memory |= {"place": "", "place_id": "", "inside": "", "last": None}
            _write_json(self.file, self.memory)
            self.problem, self.changed, self.here = "", False, False

    def find(self) -> Path | None:
        """The backup folder, also when Windows gave the drive another letter. None when it is not there."""
        mine = lambda folder: _read_json(folder / MARK).get("id") == self.memory["place_id"]
        folder = Path(self.memory["place"])
        if not self.memory["place"]:
            return None
        if mine(folder):
            return folder
        for root, _ in drives() if self.memory["inside"] else []:
            other = Path(root) / self.memory["inside"]
            if mine(other):
                self.memory["place"] = str(other)
                _write_json(self.file, self.memory)
                return other
        return None

    def _missing(self) -> str:
        folder = Path(self.memory["place"])
        if self.memory["inside"] and _is_dir(folder.parent):
            return f"The drive at {folder.parent} is another one, or its backup folder was deleted."
        return f"The backup place is not there: {folder}. If it is a USB drive, plug it in."

    def suggestions(self) -> list[dict]:
        """Places on this computer that could be used: other drives first, then online folders."""
        home, found = _device(self.store.folder), []
        for root, name in drives():
            if _device(Path(root)) != home:
                found.append({"path": root, "name": f"{name or 'Drive'} ({root[:2]})", "cloud": ""})
        for key in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            path = os.environ.get(key, "")
            if path and _is_dir(Path(path)) and path not in [f["path"] for f in found]:
                found.append({"path": path, "name": "OneDrive", "cloud": "OneDrive"})
        return found

    # --- making a backup ---
    def _stats(self) -> tuple:
        def stat(name):
            try:
                s = (self.store.folder / name).stat()
                return s.st_mtime_ns, s.st_size
            except OSError:
                return None
        return stat(DB), stat(DB + "-wal")

    def _snapshot(self, to: Path) -> tuple[str, dict[int, tuple[str, str]]]:
        """A copy of the database at one moment, while HESB Lens goes on working."""
        with closing(sqlite3.connect(self.store.path, timeout=30)) as source, closing(sqlite3.connect(to)) as copy:
            source.backup(copy)
            copy.execute("PRAGMA journal_mode=DELETE")  # so that it is one file
        return _content(to)

    @staticmethod
    def _whole(path: Path, size: int) -> bool:
        try:
            return path.stat().st_size == size
        except OSError:
            return False

    def _make(self, folder: Path) -> None:
        started, stats = time.monotonic(), self._stats()
        self.working = "Making a backup"
        for left in folder.glob("HESB-Lens-*.zip.part"):  # from a drive that was pulled out
            left.unlink(missing_ok=True)
        with tempfile.TemporaryDirectory(dir=self.store.folder, prefix=TEMP) as temp:
            db = Path(temp) / DB
            content, documents = self._snapshot(db)
            needed = db.stat().st_size + sum(f.stat().st_size for i in documents for f in self._files(i))
            free = shutil.disk_usage(folder).free
            if free < needed * 1.02 + 1e6:
                raise Problem(f"There is not enough room in the backup place. A backup needs {size_words(needed)}, and {size_words(free)} is free.")
            moment = datetime.now().astimezone()
            base = f"HESB-Lens-{moment:%Y-%m-%d-%H.%M.%S}"
            name = next(n for n in (f"{base}{f'-{i}' if i else ''}.zip" for i in range(1000)) if not (folder / n).exists())
            part = folder / f"{name}.part"
            try:
                with part.open("wb") as raw:
                    with zipfile.ZipFile(raw, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
                        z.write(db, f"data/{DB}")
                        missing, files = [], {}
                        for n, (i, (sha, name_of)) in enumerate(documents.items(), 1):
                            self.working = f"Making a backup, {n} of {len(documents)} documents"
                            files[i], good = self._add(z, i, sha, name_of)
                            if not good:
                                missing.append(i)
                        if (ROOT / "settings.toml").exists():
                            z.write(ROOT / "settings.toml", "settings.toml")
                        z.writestr(ABOUT, json.dumps({"version": __version__, "made_at": now(), "documents": len(documents), "content": content, "missing": missing, "files": files,
                                                      "source": self.memory["source"], "computer": os.environ.get("COMPUTERNAME", "")}))
                    raw.flush()
                    os.fsync(raw.fileno())
                self.working = "Checking the backup"
                with zipfile.ZipFile(part) as z:
                    if z.testzip():
                        raise Problem("The backup could not be read back correctly, so it was thrown away. The drive may be damaged: try another one.")
                os.replace(part, folder / name)
            except BaseException:
                try:
                    part.unlink(missing_ok=True)
                except OSError:
                    pass  # the drive is gone; the next backup cleans up
                raise
        self.memory["last"] = {"at": now(), "file": name, "size": (folder / name).stat().st_size, "documents": len(documents), "content": content, "missing": missing}
        _write_json(self.file, self.memory)
        self._seen, self._found = stats, content
        self.changed, self.problem = self._stats() != stats, ""
        self._next = time.monotonic() + max(WAIT, 20 * (time.monotonic() - started))  # large data is copied less often
        try:
            self._tidy(folder)
        except OSError:
            log.exception("Old backups could not be removed")

    def _files(self, doc_id: int) -> list[Path]:
        folder = self.store.dir(doc_id)
        return sorted(f for f in folder.iterdir() if f.is_file()) if folder.is_dir() else []

    def _add(self, z: zipfile.ZipFile, doc_id: int, sha: str, name_of: str) -> tuple[str, bool]:
        """(the fingerprint of the stored file as it goes into the backup, False when that file is missing or damaged). The rest of the backup must not wait for it."""
        with self.store.files_lock:  # not while this document is being written or deleted
            files = [(f.name, f.read_bytes()) for f in self._files(doc_id)]
            still = self.store.id_of(sha) == doc_id
        original = dict(files).get("original")
        good = _fine(original, sha, name_of)
        if not good and not still:
            raise DeletedMeanwhile("A document was deleted while the backup was being made. HESB Lens tries again in a moment.")
        for name, data in files:
            z.writestr(f"data/documents/{doc_id}/{name}", data, zipfile.ZIP_DEFLATED if name.endswith(".json") else zipfile.ZIP_STORED)
        return hashlib.sha256(original or b"").hexdigest(), good

    def _tidy(self, folder: Path) -> None:
        """Only backups of this HESB Lens are removed, never those of another computer."""
        mine = [b for b in self._list(folder) if b["source"] == self.memory["source"]]
        keep, days = {b["file"] for b in mine[:KEEP_NEWEST]}, set()
        for b in mine:
            day = b["made_at"][:10]
            if day not in days and len(days) < KEEP_DAYS:
                days.add(day)
                keep.add(b["file"])
        for b in mine:
            if b["file"] not in keep:
                (folder / b["file"]).unlink()

    @staticmethod
    def _list(folder: Path) -> list[dict]:
        found = [about(f) for f in folder.iterdir() if NAME.fullmatch(f.name)]
        return sorted((b for b in found if b), key=lambda b: (b["made_at"], b["file"]), reverse=True)

    def _why(self, exc: OSError) -> str:
        if self.memory["place"] and self.find() is None:
            self.here = False
            return "The backup place went away while the backup was being made. " + self._missing()
        return f"The backup could not be written ({exc.strerror or type(exc).__name__}). If the place is a USB drive with FAT32, one file there cannot be larger than 4 GB."

    # --- what the pages show ---
    def backups(self) -> list[dict]:
        """Every backup in the chosen place, the newest first."""
        folder = self.find()
        try:
            return [b | {"mine": b["source"] == self.memory["source"]} for b in self._list(folder)] if folder else []
        except OSError:
            return []

    def empty_beside_backups(self) -> bool:
        """A new HESB Lens without documents, and a place that holds some: the person probably wants them back."""
        return not sum(self.store.counts().values()) and any(b["documents"] for b in self.backups())

    def state(self) -> dict:
        """level: off (no place chosen), good, soon (changes wait for the next backup) or bad (they are in no backup)."""
        place, last = self.memory["place"], self.memory["last"]
        level = "off" if not place else "bad" if self.problem and self.changed else "soon" if self.changed else "good"
        path = Path(place) if place else None
        return {"level": level, "place": place, "problem": self.problem, "here": self.here, "paused": self.paused, "working": self.working, "last": last and {k: last[k] for k in ("at", "documents", "size", "missing")},
                "cloud": cloud(path) if path else "", "same_disk": bool(path) and self.here and not cloud(path) and _device(path) == _device(self.store.folder),
                "restore": self.waiting()}

    # --- bringing one back ---
    def waiting(self) -> dict | None:
        """The backup that takes over at the next start."""
        return _read_json(self.store.folder / READY / ABOUT) or None

    def cancel(self) -> None:
        with self.lock:
            ready = self.store.folder / READY
            if ready.exists():
                (ready / ABOUT).unlink(missing_ok=True)  # first, so that half a folder is never used
                shutil.rmtree(ready, ignore_errors=True)

    def prepare(self, name: str) -> str:
        """Unpack a backup beside the present data and check every file. Returns what is wrong, or "" when it is ready for the next start."""
        with self.lock:
            folder = self.find()
            path = folder / name if folder and NAME.fullmatch(name) else None
            info = about(path) if path else None
            if not info:
                return "This backup cannot be opened. It may be damaged, or the drive is not there. Choose another one."
            if _version(info["version"]) > _version(__version__):
                return f"This backup was made by HESB Lens {info['version']}, and this is {__version__}. Install the newer version first."
            self.cancel()
            work = Path(tempfile.mkdtemp(dir=self.store.folder, prefix=TEMP))
            try:
                self._unpack(path, work, info["missing"], info["files"])
                _write_json(work / ABOUT, {"made_at": info["made_at"], "documents": info["documents"], "aside": f"{ASIDE}{datetime.now():%Y-%m-%d-%H.%M.%S}"})
                os.replace(work, self.store.folder / READY)
                return ""
            except Problem as exc:
                return str(exc)
            except (sqlite3.DatabaseError, zipfile.BadZipFile, EOFError, ValueError):
                return "This backup is damaged, so nothing was changed. Choose an older one."
            except OSError as exc:
                log.exception("The backup could not be unpacked")
                return f"The backup could not be unpacked ({exc.strerror or type(exc).__name__}). Nothing was changed."
            finally:
                shutil.rmtree(work, ignore_errors=True)

    def _unpack(self, path: Path, to: Path, missing: list[int], files: dict[int, str]) -> None:
        with zipfile.ZipFile(path) as z:
            wanted = [i for i in z.infolist() if i.filename == f"data/{DB}" or INSIDE.fullmatch(i.filename)]
            needed, free = sum(i.file_size for i in wanted), shutil.disk_usage(to).free
            if free < needed * 1.02 + 1e8:
                raise Problem(f"This computer has too little room. The backup needs {size_words(needed)}, and {size_words(free)} is free.")
            (to / "documents").mkdir()
            for i in wanted:
                out = to / i.filename.removeprefix("data/")
                out.parent.mkdir(exist_ok=True)
                with z.open(i) as source, out.open("wb") as target:
                    shutil.copyfileobj(source, target)  # raises BadZipFile when a file is damaged
        if not (to / DB).exists():
            raise Problem("This backup is damaged, so nothing was changed. Choose an older one.")
        for doc_id in _content(to / DB)[1]:
            if doc_id in missing:  # it was already missing when the backup was made
                continue
            original = to / "documents" / str(int(doc_id)) / "original"
            if not original.exists() or hashlib.sha256(original.read_bytes()).hexdigest() != files.get(doc_id):
                raise Problem("This backup is damaged: a document is missing. Nothing was changed. Choose an older one.")


def finish_restore(data: Path) -> dict | None:
    """Before the database is opened: put a prepared backup in place. It can stop at any moment and goes on at the next start."""
    ready = data / READY
    info = _read_json(ready / ABOUT)
    if not re.fullmatch(ASIDE + r"[\d.-]+", str(info.get("aside", ""))):
        return None
    aside = data / info["aside"]
    aside.mkdir(exist_ok=True)
    for name, others in ((DB, (DB + "-wal", DB + "-shm")), ("documents", ())):
        if not (ready / name).exists():
            continue  # already in place
        for old in (*others, name):
            if (data / old).exists():
                _move(data / old, aside / old)
        _move(ready / name, data / name)
    shutil.rmtree(ready, ignore_errors=True)
    return info


def _move(old: Path, new: Path) -> None:
    for n in range(20):  # a virus scanner can hold a file for a moment
        try:
            return os.replace(old, new)
        except PermissionError:
            if n == 19:
                raise
            time.sleep(0.25)
