"""Reads queued documents in the background, so the laptop stays usable.

The AI works on one document at a time, because it uses the whole graphics chip. Three things make reading quick:
- the AI starts as soon as a file is open, while the processor reads its printed text;
- while the AI reads one document, the printed text of the next one is already read on the processor;
- every document gets its first answers before any document gets a second look."""
import logging
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor

from . import ocr
from .ai import AIFailed, AIUnavailable, LocalAI, written_so_far
from .config import Settings
from .db import Store
from .ingest import Rejected
from .pipeline import first_view, normalise, prepare, read_document, read_page, tidy_seller
from .understand import Explained, explain

log = logging.getLogger(__name__)


class Worker(threading.Thread):
    def __init__(self, store: Store, settings: Settings):
        super().__init__(daemon=True, name="reader")
        self.store, self.settings = store, settings
        self.ai = LocalAI(settings)
        self.without_ai = not settings.ai_enabled
        self.wake = threading.Event()
        self.busy = threading.Lock()  # held while the AI works, because it can do one thing at a time
        self._ahead = ThreadPoolExecutor(1, "ahead")
        self._next: tuple | None = None  # (document id, future of its printed text)
        self._last: tuple | None = None  # (document id, printed text) of the newest first look
        self.first_views: dict[int, dict] = {}  # document id: what the text rules see, shown until the AI is done
        self._stopping = False
        self._prepared, self._ocr_warm, self._ai_tried = -60.0, False, False
        self._loading = 0.0  # when loading the AI began, 0 when it is not loading
        self._status, self._checked = {"ready": False, "problem": "Checking the AI"}, 0.0
        self._status_lock = threading.Lock()

    def ai_status(self, max_age: float = 5) -> dict:
        with self._status_lock:
            if time.monotonic() - self._checked > max_age:
                self._status, self._checked = LocalAI(self.settings).status(), time.monotonic()
            return self._status

    def starting(self) -> bool:
        """The AI is still being loaded. A loaded AI answers at once, so the first moments do not count."""
        since = self._loading
        return bool(since) and not self.without_ai and time.monotonic() - since > 1.5

    def prepare(self) -> None:
        """Load both readers in the background while the person is still choosing a file."""
        if self.without_ai or time.monotonic() - self._prepared < 60:
            return
        self._prepared = time.monotonic()
        threading.Thread(target=self._prepare, daemon=True, name="prepare").start()

    def _prepare(self) -> None:
        try:
            ai, self._loading = LocalAI(self.settings), time.monotonic()
            ai.load()
            if not self._ai_tried and self.store.peek_queued() is None and self.store.reading_now() is None:
                self._ai_tried = True
                ai.try_out(ocr.trial_page())
            self._loading = 0.0
            if not self._ocr_warm:
                self._ocr_warm = True
                ocr.warm_up()
        except Exception:  # only a head start: the reader reports real problems
            log.exception("Could not prepare the readers")
        finally:
            self._loading = 0.0

    def stop(self) -> None:
        self._stopping = True
        self._ahead.shutdown(wait=False, cancel_futures=True)
        self.wake.set()

    def free_memory(self) -> None:
        """When HESB Lens closes, give the AI's memory back at once."""
        LocalAI(self.settings).unload()

    def run(self) -> None:
        while not self._stopping:
            try:
                with self.busy:
                    worked = self.step()
            except Exception:  # keep the reader alive whatever happens
                log.exception("The reader hit an unexpected problem")
                worked = False
            if not worked:
                self.wake.wait(3)
                self.wake.clear()

    def step(self) -> bool:
        """Read one document. When all are read, look at a doubtful one again, then explain one. Returns False when there is nothing to do, or the AI is not ready."""
        if not self.without_ai and not self.ai_status(2)["ready"]:
            return False  # wait for Ollama instead of quietly giving weaker results
        doc = self.store.next_queued()
        if doc is None:
            return self._second_look() or self._explain_one()
        progress = lambda step: self.store.set_step(doc["id"], step)
        try:
            ready, early = self._start(doc, progress)
            self._read_ahead()
            self.ai.watch = lambda text: self._written(doc["id"], text)
            result = read_document(doc["name"], b"", self.settings, None if self.without_ai else self.ai,
                                   self.store.alias, progress, ready, pause=True, early=early)
            self.store.save_reading(doc["id"], result)
            self._last = (doc["id"], ready) if result["first"] else None
        except AIUnavailable:
            self._checked = 0
            self.store.release(doc["id"])
            return False
        except Rejected as exc:
            self.store.fail(doc["id"], str(exc))
        except Exception as exc:
            log.exception("Could not read %s", doc["name"])
            self.store.fail(doc["id"], f"This document could not be read ({type(exc).__name__}). Try again, or use a clearer photo.")
        finally:
            self.ai.watch = None
        self.first_views.pop(doc["id"], None)
        return True

    def _open(self, doc: dict, progress=None, opened=None) -> dict:
        def pictures(images):
            self._preview(doc["id"], images)
            if opened:
                opened(images)
        ready = prepare(doc["name"], (self.store.dir(doc["id"]) / "original").read_bytes(), self.settings, progress, pictures)
        self.first_views[doc["id"]] = {**self.first_views.get(doc["id"], {}), **first_view(ready, self.settings.day_first)}
        return ready

    def _start(self, doc: dict, progress) -> tuple[dict, list | None]:
        """(the printed text, what the AI already said). When the text was not read ahead, both readers work at the same time."""
        ahead, self._next = self._next, None
        if ahead and ahead[0] == doc["id"]:
            return ahead[1].result(), None
        if self.without_ai:
            progress("Reading the text")
            return self._open(doc, progress), None
        started, pictures = time.perf_counter(), Future()
        job = self._ahead.submit(self._open, doc, None, pictures.set_result)
        job.add_done_callback(lambda j: pictures.done() or pictures.set_result([]))  # the file could not be opened
        self.ai.calls.clear()
        self.ai.watch = lambda text: self._written(doc["id"], text)
        progress("The AI is reading the picture")
        early = []
        for image in pictures.result():
            try:
                early.append((image, read_page(self.ai, image, [answer for _, answer in early])))
            except AIFailed as exc:
                early.append((image, exc))
        ready = job.result()
        return {**ready, "seconds": time.perf_counter() - started}, early

    def _preview(self, doc_id: int, images: list) -> None:
        """A small picture of the first page, to look at while the AI reads."""
        try:
            small = images[0].convert("RGB")
            small.thumbnail((1000, 1000))
            small.save(self.store.dir(doc_id) / "preview.jpg", "JPEG", quality=80)
            self.first_views[doc_id] = {}
        except (OSError, IndexError):  # it is only a picture to look at
            log.exception("No preview for document %s", doc_id)

    def _written(self, doc_id: int, text: str) -> None:
        """Show what the AI has written up to now. What the text rules saw on the page stays."""
        found = written_so_far(text)
        new = {k: normalise(k, v, self.settings.day_first) if k != "items" else v for k, v in found.items()}
        if new.get("seller"):
            new["seller"] = tidy_seller(new["seller"])
        self.first_views[doc_id] = {**new, **{k: v for k, v in self.first_views.get(doc_id, {}).items() if k in ("date", "total") and v}}

    def _read_ahead(self) -> None:
        doc = self.store.peek_queued()
        if doc:
            self._next = (doc["id"], self._ahead.submit(self._open, doc))

    def _second_look(self) -> bool:
        """The AI looks again at one document whose answers are in doubt. The person already sees the first answers."""
        if self.without_ai:
            return False
        doc = self.store.next_second()
        if doc is None:
            return False
        try:
            ready = self._last[1] if self._last and self._last[0] == doc["id"] else self._open(doc)
            result = read_document(doc["name"], b"", self.settings, self.ai, self.store.alias, None, ready, first=doc["first"])
            result["seconds"] = round(result["seconds"] - ready["seconds"] + (doc["seconds"] or 0), 2)
            self.store.save_reading(doc["id"], result, second=True)
        except AIUnavailable:
            self._checked = 0
            return False
        except Exception:  # the first answers stay, and a person checks them
            log.exception("Could not look again at document %s", doc["id"])
            self.store.hold(doc["id"])
        self.first_views.pop(doc["id"], None)
        return True

    def _explain_one(self) -> bool:
        if self.without_ai:
            return False
        doc = self.store.next_unexplained()
        if doc is None:
            return False
        try:
            found = explain(self.ai, doc["doc_type"], doc["seller"], doc["names"], doc["unproven"], doc["lines"])
        except AIUnavailable:
            self._checked = 0
            return False
        except Exception as exc:
            log.exception("Could not explain document %s", doc["id"])
            found = Explained(problem=f"The items could not be explained ({type(exc).__name__}).")
        self.store.save_explained(doc, found)
        return True
