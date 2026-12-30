"""The web pages. They are served to this computer only."""
import re
from contextlib import asynccontextmanager
from collections import Counter
from datetime import date
from pathlib import Path
from urllib.parse import urlencode, urlsplit

from fastapi.concurrency import run_in_threadpool
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup, escape
from PIL import Image

from .. import __version__, asking, backup, company_rules, energy, evidence, export, history, ingest, periods, savings, trials
from ..ai import UTILITY_FIELDS, AIFailed, AIUnavailable, LocalAI
from ..config import ROOT, Settings, load
from ..db import NO_FOLDER, STATES, Store
from ..phone import PhoneLink, qr_svg
from ..pipeline import FIELDS, LABELS, MONEY_FIELDS
from ..understand import CATEGORIES, GROUPS, group_totals, summary
from ..worker import Worker

HERE = Path(__file__).parent
PER_PAGE = 50


def display_date(value: str) -> str:
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)", value or "")
    return f"{m[3]}/{m[2]}/{m[1]}" if m else (value or "")


def display_money(value) -> str:
    try:
        return f"{float(value):,.2f}"
    except (TypeError, ValueError):
        return value or ""


def display_time(value: str) -> str:
    return f"{display_date(value[:10])} {value[11:16]}" if value else ""


def icon(name: str) -> Markup:
    return Markup(f'<svg aria-hidden="true" class="icon" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" '
                  f'stroke-linejoin="round"><use href="/static/icons.svg?v={__version__}#{escape(name)}"/></svg>')


def create_app(settings: Settings | None = None, start_worker: bool = True) -> FastAPI:
    settings = settings or load()
    restored = backup.finish_restore(settings.data_dir)
    store = Store(settings.data_dir)
    worker, saver = Worker(store, settings), backup.Backup(store)

    phone_folder = [NO_FOLDER]  # where photos from the phone go; chosen when the QR code is opened

    def from_phone(name: str, data: bytes) -> tuple[int | None, str]:
        good, bad = ingest.expand(name, data, settings)
        if not good:
            return None, bad[0][1] if bad else "This file could not be opened."
        doc_id = store.add(good[0].name, good[0].sha256, good[0].data, phone_folder[0])
        worker.wake.set()
        return doc_id, "" if doc_id else "This photo was already sent."

    phone = PhoneLink(settings, from_phone)

    @asynccontextmanager
    async def lifespan(app):
        if start_worker:
            worker.start()
            saver.start()
            worker.prepare()
        yield
        phone.close()
        worker.stop()
        saver.stop()
        if start_worker and settings.ai_enabled:
            await run_in_threadpool(worker.free_memory)

    app = FastAPI(title="HESB Lens", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store, app.state.worker, app.state.settings, app.state.phone, app.state.backup = store, worker, settings, phone, saver
    app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
    templates = Jinja2Templates(directory=HERE / "templates")
    templates.env.filters.update(few=energy.few_digits, two=energy.two_places, day=display_date, money=display_money, moment=display_time, size=backup.size_words, years=savings.years, month=energy.month_name, zip=zip)
    templates.env.globals.update(version=__version__, state_names=export.STATE_NAMES, type_names=export.TYPES,
                                 labels=LABELS, money_fields=MONEY_FIELDS, icon=icon)

    @app.middleware("http")
    async def only_this_computer(request: Request, call_next):
        # Other websites open in the browser must not be able to read or change anything here.
        host = (request.headers.get("host") or "").rsplit(":", 1)[0]
        if host not in ("127.0.0.1", "localhost"):
            return Response("Open HESB Lens at http://127.0.0.1", status_code=400)
        if request.method not in ("GET", "HEAD"):
            origin = request.headers.get("origin")
            if request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none") or (
                    origin and urlsplit(origin).netloc != request.headers.get("host")):
                return Response("This request came from another website.", status_code=403)
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; form-action 'self'"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        if not request.url.path.startswith("/static"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def chosen(request: Request) -> int | None:
        """The folder that the person works in: its number, 0 for documents in no folder, or None for everything."""
        value = request.cookies.get("folder", "")
        if not value.isdigit():
            return None
        return int(value) if value == "0" or int(value) in {f["id"] for f in store.folders()} else None

    def frame(request: Request) -> dict:
        """What the menu and the bar at the top need on every page."""
        found, folder = store.folders(), chosen(request)
        name = "All folders" if folder is None else next((f["name"] for f in found if f["id"] == folder), export.NO_FOLDER)
        return {"counts": store.counts(folder), "folders": found, "folder": folder, "folder_name": name, "backup": saver.state(),
                "loose": sum(store.counts(NO_FOLDER).values()) if found else 0}

    def page(request: Request, name: str, **values):
        return templates.TemplateResponse(request, name, {**frame(request), "here": name, **values})

    def get_doc(doc_id: int) -> dict:
        doc = store.document(doc_id)
        if doc is None:
            raise HTTPException(404)
        return doc

    @app.exception_handler(404)
    def missing(request: Request, exc):
        return templates.TemplateResponse(request, "message.html", {**frame(request), "here": "",
                                          "title": "Page not found", "text": "This document may have been deleted."}, status_code=404)

    def dashboard(folder: int | None) -> dict:
        """What the overview shows. Only approved documents count, as spending and as energy."""
        counts, docs = store.counts(folder), export.load(store, True, folder)
        currency = Counter(d["currency"] for d in docs).most_common(1)[0][0] if docs else settings.default_currency
        by_month = {m: float(v[1]) for (m, c), v in export.totals(docs, export.month_of).items() if c == currency}
        months = []
        if known := sorted(m for m in by_month if m != "No date"):
            last = int(known[-1][:4]) * 12 + int(known[-1][5:]) - 1
            shown = [f"{n // 12}-{n % 12 + 1:02d}" for n in range(last - 5, last + 1)]
            most = max(max(by_month.get(m, 0) for m in shown), 0.01)
            months = [{"key": m, "name": date.fromisoformat(m + "-01").strftime("%b %Y"), "amount": max(by_month.get(m, 0), 0),
                       "height": round(max(by_month.get(m, 0), 0) / most * 118)} for m in shown]
        read = counts["approved"] + counts["ready"] + counts["review"]
        parts, start = [], 0.0
        for state, colour in (("approved", "c3"), ("ready", "c2"), ("review", "c4")):
            pct = round(counts[state] / read * 100, 1) if read else 0
            parts.append({"name": export.STATE_NAMES[state], "count": counts[state], "pct": pct, "start": round(start, 1), "colour": colour})
            start += pct
        e = energy.report(docs, settings.grid)
        return {"e": e, "places": store.energy_places(folder), "limits": store.limit_warnings(folder), "bills_waiting": store.bills_waiting(folder), "read": read, "currency": currency, "spent": sum(by_month.values()), "months": months,
                "hidden": round(sum(v for m, v in by_month.items() if m not in {x["key"] for x in months}), 2), "parts": parts,
                "share": round(parts[0]["pct"]), "todo": store.documents("review", limit=3, folder=folder)[0], "latest": store.documents(limit=3, folder=folder)[0],
                "found": store.item_count(folder)}

    @app.get("/")
    def front(request: Request):
        worker.prepare()  # so that the readers are ready when a file has been chosen
        return page(request, "landing.html", d=dashboard(chosen(request)), settings=settings)

    @app.get("/overview")
    def home(request: Request):
        worker.prepare()
        return page(request, "overview.html", d=dashboard(chosen(request)))

    @app.get("/upload")
    def add(request: Request):
        worker.prepare()
        return page(request, "upload.html", recent=store.documents(limit=8, folder=chosen(request))[0], settings=settings)

    @app.post("/phone")
    def open_phone(address: str = Form(""), folder: int = Form(NO_FOLDER)):
        worker.prepare()
        phone_folder[0] = folder
        problem = phone.open(address)
        return {"problem": problem, "url": phone.url, "address": phone.address, "others": [a for a in phone.known if a != phone.address]}

    @app.post("/phone/close")
    def close_phone():
        phone.close()
        return phone.state()

    @app.get("/phone/qr.svg")
    def phone_code():
        if not phone.url:
            raise HTTPException(404)
        return Response(qr_svg(phone.url), media_type="image/svg+xml")

    @app.get("/live-test")
    def live_test(request: Request):
        worker.prepare()
        trials.settle(store, worker.without_ai)
        found = trials.results(store)
        now = next((t for t in found if not t["ended_at"]), None)
        return page(request, "live-test.html", now=now, past=[t for t in found if t["ended_at"]], trial_fields=trials.FIELDS, settings=settings)

    @app.post("/live-test")
    def start_live_test(name: str = Form("", max_length=200)):
        trials.start(store, name, __version__)
        return RedirectResponse("/live-test", 303)

    @app.post("/live-test/{trial_id}/finish")
    def finish_live_test(trial_id: int):
        trials.settle(store, worker.without_ai)
        trials.end(store, trial_id)
        return RedirectResponse(f"/live-test/{trial_id}", 303)

    @app.get("/live-test/{trial_id}")
    def live_test_result(request: Request, trial_id: int):
        found = trials.results(store, trial_id)
        if not found:
            raise HTTPException(404)
        if not found[0]["ended_at"]:
            return RedirectResponse("/live-test", 303)
        return page(request, "live-test-result.html", trial=found[0], trial_fields=trials.FIELDS)

    @app.post("/live-test/answers/{receipt_id}")
    def judge(receipt_id: int, field: str = Form(...), verdict: str = Form("")):
        if not trials.judge(store, receipt_id, field, verdict):
            raise HTTPException(400)
        return {}

    @app.get("/settings")
    def preferences(request: Request):
        return page(request, "settings.html", settings=settings, without_ai=worker.without_ai, ai_name=worker.ai_status().get("model") or settings.model)

    # --- the backup in a second place ---
    def backup_answer(request: Request, problem: str = ""):
        return page(request, "backup.html", problem=problem, backups=saver.backups(), places=saver.suggestions(), restored=restored, documents=sum(store.counts().values()))

    @app.get("/backup")
    def backup_page(request: Request):
        return backup_answer(request)

    @app.post("/backup/place")
    def backup_place(request: Request, place: str = Form("", max_length=400), other: str = Form("", max_length=400)):
        problem = saver.choose(other if other.strip() else place)
        return backup_answer(request, problem) if problem else RedirectResponse("/backup", 303)

    @app.post("/backup/stop")
    def backup_stop():
        saver.forget()
        return RedirectResponse("/backup", 303)

    @app.post("/backup/now")
    def backup_now():
        saver.ask()
        return RedirectResponse("/backup", 303)

    @app.post("/backup/restore")
    def backup_restore(request: Request, file: str = Form("", max_length=100)):
        problem = saver.prepare(file)
        return backup_answer(request, problem) if problem else RedirectResponse("/backup", 303)

    @app.post("/backup/restore/cancel")
    def backup_cancel():
        saver.cancel()
        return RedirectResponse("/backup", 303)

    def where_is(doc_id: int | None) -> str:
        """", in the folder Staff meals" for a document that is in a folder."""
        doc = store.document(doc_id) if doc_id and store.folders() else None
        return "" if not doc else f", in the folder {doc['folder']}" if doc["folder"] else ", in no folder"

    @app.get("/folders")
    def folders(request: Request, problem: int = 0, name: str = ""):
        spent = {f["id"]: [(c, v[1]) for (_, c), v in export.totals(export.load(store, True, f["id"]), lambda d: "").items()] for f in store.folders()}
        return page(request, "folders.html", spent=spent, problem=PROBLEMS.get(problem, "").format(name[:60]))

    @app.post("/folders")
    def make_folder(name: str = Form("")):
        made, problem = store.save_folder(name)
        return open_folder(made, "/upload") if made else refused(problem, name)

    PROBLEMS = {1: "Type a name for the folder.", 2: "There is already a folder called {}.", 3: "This name is used by HESB Lens itself. Choose another one."}

    def refused(problem: str, name: str):
        number = 1 if problem.startswith("Type") else 2 if problem.startswith("There") else 3
        return RedirectResponse("/folders?" + urlencode({"problem": number, "name": " ".join(name.split())[:60]}), 303)

    @app.get("/folders/{which}/open")
    def open_folder(which: str, to: str = "/overview"):
        """Work in this folder from now on, on every page. "all" shows everything again."""
        response = RedirectResponse(to if to in ("/upload", "/documents") else "/overview", 303)
        response.set_cookie("folder", str(which) if str(which).isdigit() else "all", max_age=365 * 86400, httponly=True, samesite="lax")
        return response

    @app.post("/folders/{folder_id}/rename")
    def rename_folder(folder_id: int, name: str = Form("")):
        done, problem = store.save_folder(name, folder_id)
        return refused(problem, name) if problem else RedirectResponse("/folders", 303)

    @app.post("/folders/{folder_id}/delete")
    def delete_folder(folder_id: int):
        store.delete_folder(folder_id)
        if phone_folder[0] == folder_id:
            phone_folder[0] = NO_FOLDER
        return RedirectResponse("/folders", 303)

    @app.post("/upload")
    def upload(files: list[UploadFile] = File(...), folder: int = Form(NO_FOLDER)):
        added, skipped, newest = 0, [], None
        biggest = settings.max_zip_mb * 1024 * 1024
        for file in files:
            name = file.filename or "file"
            data = file.file.read(biggest + 1)
            if len(data) > biggest:
                skipped.append({"name": name, "reason": f"Larger than {settings.max_zip_mb} MB."})
                continue
            good, bad = ingest.expand(name, data, settings)
            skipped += [{"name": n, "reason": r} for n, r in bad]
            for item in good:
                doc_id = store.add(item.name, item.sha256, item.data, folder)
                if doc_id is None:
                    skipped.append({"name": item.name, "id": (known := store.id_of(item.sha256)),
                                    "reason": f"Already uploaded{where_is(known)}. Open it and press Read again to read it once more."})
                else:
                    added, newest = added + 1, doc_id
        worker.wake.set()
        return JSONResponse({"added": added, "skipped": skipped} | ({"open": newest} if added == 1 and not skipped else {}))

    def first_views() -> dict:
        """What to show early, written the way the pages write dates and amounts."""
        def text(v: dict) -> str:
            total = f"{settings.default_currency} {display_money(v['total'])}" if v.get("total") else ""
            items = f"{v['items']} item{'' if v['items'] == 1 else 's'} so far" if v.get("items") else ""
            return " · ".join(x for x in (v.get("seller", ""), display_date(v.get("date", "")), total, items) if x)
        return {k: text(v) for k, v in list(worker.first_views.items())}

    @app.get("/status")
    def status(doc: int = 0):
        return {"version": __version__, "folder": str(ROOT), "explaining": 0 if worker.without_ai else store.unexplained(), "explained": store.explained(doc) if doc else None,
                "second": 0 if worker.without_ai else store.second_waiting(), "looked": not store.second_waiting(doc) if doc else None,
                "counts": store.counts(), "now": store.reading_now(), "first": first_views(), "ai": worker.ai_status(), "starting": worker.starting(), "without_ai": worker.without_ai,
                "phone": phone.state(), "backup": saver.state()}

    @app.post("/window")
    def to_front():
        """The icon was clicked again while HESB Lens is open."""
        show, closing = getattr(app.state, "show", None), getattr(app.state, "closing", False)
        if show and not closing:
            show()
        return {"shown": bool(show) and not closing, "closing": closing}

    @app.post("/ai")
    def ai_mode(use: str = Form(...)):
        worker.without_ai = use != "on"
        worker.wake.set()
        return {"without_ai": worker.without_ai}

    @app.get("/documents")
    def documents(request: Request, state: str = "", q: str = "", p: int = 1):
        state = state if state in STATES else ""
        p = max(1, p)
        rows, total = store.documents(state, q.strip()[:100], PER_PAGE, (p - 1) * PER_PAGE, chosen(request))
        return page(request, "documents.html", rows=rows, total=total, state=state, q=q, p=p,
                    last=max(1, -(-total // PER_PAGE)))

    @app.post("/documents/approve-ready")
    def approve_ready(request: Request):
        store.approve_ready(chosen(request))
        return RedirectResponse("/documents?state=approved", 303)

    @app.post("/documents/move")
    def move(request: Request, folder: int = Form(...), doc: list[int] = Form([]), back: str = Form("")):
        store.move(doc, folder)
        state = back if back in STATES else ""
        return RedirectResponse(f"/documents/{doc[0]}" if back == "document" and doc else "/documents" + (f"?state={state}" if state else ""), 303)

    # --- questions about all receipts ---
    @app.get("/ask")
    def ask_page(request: Request):
        worker.prepare()
        today = date.today()
        before = periods.back(today.replace(day=1), 1)
        return page(request, "ask.html", examples=("How much did we spend this month?", f"Compare {before:%B %Y} and {today:%B %Y}", "Which shop costs the most?",
                                                   "Show spending by month", "What is the most expensive receipt?", "Berapa belanja tahun ini?"))

    @app.post("/ask")
    def ask_all(request: Request, question: str = Form("", max_length=300), ignore: str = Form("", max_length=300)):
        """The answer as a piece of the page. The rules answer most questions at once; the AI is asked only about words they do not know."""
        if not question.strip():
            return JSONResponse({"error": "Type a question first."}, 400)
        now, note, helped = frame(request), "", False
        docs = export.load(store, True, now["folder"])
        try:
            plan, _ = asking.plan_for(question, docs, date.today(), None, ignore)
            if plan.unclear and not worker.without_ai:
                counts = store.counts()
                if counts["queued"] + counts["reading"]:
                    note = "The AI is reading receipts now. Ask again when it has finished, and it can help with this word."
                elif not worker.busy.acquire(timeout=20):
                    note = "The AI is busy. Ask again in a moment, and it can help with this word."
                else:
                    try:
                        plan, helped = asking.plan_for(question, docs, date.today(), LocalAI(settings), ignore)
                    finally:
                        worker.busy.release()
        except (AIUnavailable, AIFailed) as exc:
            note = f"The AI could not help with this word. {exc}"
        waiting = now["counts"]["review"] + now["counts"]["ready"]
        return templates.TemplateResponse(request, "ask-answer.html", {"a": asking.answer(plan, docs, waiting, now["folder_name"]), "note": note, "helped": helped,
                                                                       "question": question.strip(), "ignored": " ".join(ignore.split())})

    # --- the receipt detective and the company rules ---
    @app.get("/checks")
    def checks(request: Request, problem: str = ""):
        now = chosen(request)
        found = [(d, some) for d, some in store.warnings(settings.default_currency) if now is None or d["folder_id"] == now]
        rules = [{**r, "text": company_rules.words_for(r, settings.default_currency)} for r in store.rules()]
        return page(request, "checks.html", found=found[:200], hidden=max(0, len(found) - 200), rules=rules, kinds=company_rules.KINDS, groups=GROUPS, every=company_rules.EVERY,
                    limits=store.limit_warnings(now),
                    problem=problem if problem in {company_rules.clean(k, "")[1] for k in company_rules.KINDS} else "")

    @app.post("/checks/{doc_id}/fine")
    def fine(doc_id: int, warning: str = Form(...), back: str = Form("")):
        store.dismiss(doc_id, warning, settings.default_currency)
        return RedirectResponse(f"/documents/{doc_id}" if back == "document" else "/energy" if back == "energy" else "/checks", 303)

    @app.get("/history")
    def all_history(request: Request, step: str = "", p: int = 1):
        """What happened to all documents of the open folder, newest first, also to the ones that were deleted."""
        step, p = step if step in history.STEPS else "", max(1, p)
        found, total = store.newest_history(chosen(request), step, PER_PAGE, (p - 1) * PER_PAGE)
        return page(request, "history.html", events=found, total=total, step=step, steps=history.STEPS, p=p, last=max(1, -(-total // PER_PAGE)))

    @app.post("/rules")
    def make_rule(folder: int = Form(company_rules.EVERY), kind: str = Form(""), value: str = Form(""), group: str = Form("")):
        problem = store.add_rule(folder, kind, group if kind == "group" else value)
        return RedirectResponse("/checks" + ("?" + urlencode({"problem": problem}) if problem else "") + "#rules", 303)

    @app.post("/rules/{rule_id}/delete")
    def drop_rule(rule_id: int):
        store.delete_rule(rule_id)
        return RedirectResponse("/checks#rules", 303)

    @app.get("/documents/{doc_id}")
    def document(request: Request, doc_id: int):
        doc = get_doc(doc_id)
        names = [*FIELDS, *(UTILITY_FIELDS if doc["doc_type"] == "utility_bill" else ())]
        blank = {"value": "", "proposed": "", "status": "Not found", "reason": "Nothing was found for this field.",
                 "source": "", "lines": []}
        fields = {n: doc["fields"].get(n, blank) for n in names}
        known = {d["id"] for d in doc["same"]}  # these already have their own note
        warnings = [w for d, some in store.warnings(settings.default_currency) if d["id"] == doc_id for w in some if not (w.kind == "copy" and w.other in known)]
        return page(request, "document.html", doc=doc, warnings=warnings, fields=fields, categories=CATEGORIES, groups=GROUPS,
                    summary=summary(doc), item_groups=group_totals(doc["items"]), without_ai=worker.without_ai,
                    sizes=doc["reading"]["sizes"], lines=doc["reading"]["lines"], next_id=store.neighbour(doc_id, chosen(request)))

    @app.post("/documents/{doc_id}")
    async def save(request: Request, doc_id: int):
        doc = get_doc(doc_id)
        form = await request.form(max_fields=5000)
        if form.get("read_at") and form["read_at"] != doc["read_at"]:  # the AI finished its second look after this page was opened
            return RedirectResponse(f"/documents/{doc_id}", 303)
        values = {k: str(form[k]) for k in LABELS if k in form}
        columns = {k: [str(v) for v in form.getlist(f"item_{k}")] for k in ("id", "description", "english", "group", "quantity", "unit_price", "amount")
                   if f"item_{k}" in form}
        items = [dict(zip(columns, row)) for row in zip(*columns.values())]
        doc_type = str(form.get("doc_type", "receipt"))
        currency = re.sub(r"[^A-Z]", "", str(form.get("currency", "")).upper())[:3]
        approve = form.get("action") == "approve"
        store.save_person(doc_id, values, items, doc_type if doc_type in export.TYPES else "receipt",
                          currency if len(currency) == 3 else settings.default_currency,
                          str(form.get("category", "")).strip()[:60], approve, day_first=True,
                          shop=str(form["shop"]).strip()[:100] if "shop" in form else None)  # the page shows dates as day/month/year
        worker.wake.set()
        next_id = store.neighbour(doc_id, chosen(request)) if approve else doc_id
        return RedirectResponse(f"/documents/{next_id}" if next_id else "/documents?state=approved", 303)

    @app.post("/documents/{doc_id}/read-again")
    def read_again(doc_id: int):
        get_doc(doc_id)
        store.requeue(doc_id)
        worker.wake.set()
        return RedirectResponse(f"/documents/{doc_id}", 303)

    @app.post("/documents/{doc_id}/hold")
    def hold(doc_id: int):
        """A person started to type, so the AI must not replace the answers any more."""
        get_doc(doc_id)
        store.hold(doc_id)
        return {}

    @app.post("/documents/{doc_id}/explain")
    def explain_again(doc_id: int):
        get_doc(doc_id)
        store.explain_again(doc_id)
        worker.wake.set()
        return RedirectResponse(f"/documents/{doc_id}", 303)

    @app.post("/documents/{doc_id}/delete")
    def delete(doc_id: int):
        get_doc(doc_id)
        store.delete(doc_id)
        return RedirectResponse("/documents", 303)

    @app.post("/documents/{doc_id}/ask")
    def ask(doc_id: int, question: str = Form(..., max_length=300)):
        doc = get_doc(doc_id)
        if not question.strip():
            return JSONResponse({"error": "Type a question first."}, 400)
        ai, blank = LocalAI(settings), True
        for n in range(doc["pages"]):
            try:
                with Image.open(store.dir(doc_id) / f"page-{n}.jpg") as image:
                    found = ai.answer(image, question.strip())
            except (AIUnavailable, AIFailed) as exc:
                return JSONResponse({"error": str(exc)}, 503)
            blank = False
            if found["answer"]:
                offset = next((i for i, line in enumerate(doc["reading"]["lines"]) if line["page"] == n), 0)
                lines = [line for line in doc["reading"]["lines"] if line["page"] == n]
                proof = evidence.check_text(found["quote"] or found["answer"], lines, 4)
                printed = proof.status == evidence.VERIFIED
                # The answer itself must be in the quoted words, not only the quote on the page.
                same = evidence.key(found["answer"]) in evidence.key(" ".join(lines[i]["text"] for i in proof.lines))
                return {"answer": found["answer"], "found": True, "supported": printed and same,
                        "lines": [i + offset for i in proof.lines]}
        return JSONResponse({"error": "This document has no pages to read."}, 400) if blank else {"answer": "", "found": False}

    @app.get("/documents/{doc_id}/preview.jpg")
    def preview(doc_id: int):
        path = store.dir(doc_id) / "preview.jpg"
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    @app.get("/documents/{doc_id}/page/{n}.jpg")
    def picture(doc_id: int, n: int):
        path = store.dir(doc_id) / f"page-{n}.jpg"
        if not path.exists():
            raise HTTPException(404)
        return FileResponse(path, media_type="image/jpeg")

    def overview(docs: list[dict]) -> dict:
        by = lambda found, by_name=False: sorted(found.items(), key=(lambda x: x[0]) if by_name else (lambda x: -x[1][1]))
        return {"total": len(docs), "grand": export.totals(docs, lambda d: "All"),
                "groups": [*([("Folder", "Documents", by(export.totals(docs, export.folder_of)))] if len({d["folder_id"] for d in docs}) > 1 else []),
                           ("Month", "Documents", by(export.totals(docs, export.month_of), True)),
                           ("Category", "Documents", by(export.totals(docs, lambda d: d["category"] or "No category"))),
                           ("Item group", "Items", sorted(export.item_totals(docs).items(), key=lambda x: (x[0][0] == export.REST, -x[1][1]))),
                           ("Seller", "Documents", by(export.totals(docs, lambda d: d["fields"].get("seller", {}).get("value") or "No seller")))]}

    def period(start: str, end: str) -> tuple[str, str]:
        out = []
        for value in (start, end):
            try:
                out.append(date.fromisoformat(value).isoformat() if value else "")
            except ValueError:
                out.append("")
        return (out[1], out[0]) if all(out) and out[0] > out[1] else (out[0], out[1])

    def twelve_months(request: Request, last: str) -> dict:
        """What the Energy page and its printed report both show."""
        now = chosen(request)
        made, unit = store.production(now)
        docs = export.load(store, False, now)
        waiting = sum(d["doc_type"] == "utility_bill" and d["state"] != "approved" for d in docs)
        e = energy.report([d for d in docs if d["state"] == "approved"], settings.grid, made, last)
        marked = store.marked_fine()
        for w in e["unusual"]:
            w["fine"] = marked.get((w["id"], w["kind"]), "")
        return {"e": e, "unit": unit, "waiting": waiting, "limits": store.limit_warnings(now), "places": store.energy_places(now, e["last"]) if e["months"] else [], "docs": docs,
                "buildings": store.intensities(now, settings.grid, e["last"]) if e["months"] else [], "saving": store.savings(now, settings.grid, settings.default_currency)}

    def trail(e: dict, docs: list[dict], gone: list[list[dict]]) -> tuple[list[dict], list[dict]]:
        """(the history of the bills behind a report, the bills of these months that were deleted)"""
        by_id, rows, lost = {d["id"]: d["history"] for d in docs}, [], []
        when = lambda events, *steps: next((x["at"] for x in reversed(events) if x["step"] in steps), "")
        for b in sorted(e["bills"], key=lambda b: (b["month"], b["id"])):
            events = by_id[b["id"]]
            rows.append({"id": b["id"], "added": when(events, "added"), "read": when(events, "read", "second"), "approved": when(events, "approved"),
                         "changes": [x for x in events if x["who"] == history.PERSON and x["step"] not in ("added", "approved")]})
        for events in gone:
            end = events[-1]
            had = {x["what"]: x["before"] for x in end["rows"]}
            month = had.get(LABELS["period_end"], "")[:7]
            if had and (not month or e["first"] <= month <= energy.month_text(energy.number(e["last"]) + 1)):
                lost.append({**end, "seller": had.get(LABELS["seller"], ""), "start": had.get(LABELS["period_start"], ""), "end": had.get(LABELS["period_end"], ""),
                             "use": " ".join(x for x in (f"{had[LABELS['usage_kwh']]} kWh" if had.get(LABELS["usage_kwh"]) else "", had.get(LABELS["thermal_usage"], "")) if x)})
        return rows, lost

    @app.get("/energy")
    def energy_page(request: Request, last: str = "", problem: int = 0):
        """Twelve months of energy from the approved bills, in GJ, with carbon and energy per unit made."""
        place = one_place(request)
        return page(request, "energy.html", problem=problem, month_name=energy.month_name, kinds=energy.BUILDINGS, place=place,
                    building=store.buildings(place).get(place) if place is not None else None, **twelve_months(request, last))

    def one_place(request: Request) -> int | None:
        """The place that is open: the folder, or everything while there are no folders. None while several places are shown together."""
        now = chosen(request)
        return NO_FOLDER if now is None and not store.folders() else now

    @app.post("/energy/building")
    def save_building(request: Request, area: str = Form("", max_length=30), kind: str = Form("other"), last: str = Form("")):
        place, (value, fine) = one_place(request), energy.clean_quantity(area)
        good = fine and place is not None and kind in energy.BUILDINGS and (not value or float(value) > 0)
        if good:
            store.save_building(place, value, kind)
        return RedirectResponse("/energy?" + urlencode({"last": last[:7]} | ({} if good else {"problem": 2})) + "#building", 303)

    def measures_page(request: Request, form: dict, problem: str = "", status_code: int = 200):
        response = page(request, "measures.html", s=store.savings(chosen(request), settings.grid, settings.default_currency), form=form, problem=problem, categories=savings.CATEGORIES,
                        types=savings.TYPES, statuses=savings.STATUSES, units=savings.UNITS)
        response.status_code = status_code
        return response

    @app.get("/energy/measures")
    def measures(request: Request, edit: int = 0):
        """The energy-saving measures with cost, saving and payback."""
        old = next((m for m in store.measures() if m["id"] == edit), None)
        return measures_page(request, old or {**savings.BLANK, "folder_id": chosen(request)})

    @app.post("/energy/measures")
    async def save_measure(request: Request):
        form = dict(await request.form())
        number = lambda name: int(form[name]) if str(form.get(name, "")).isdigit() else 0
        m, problem = savings.clean(form)
        if not problem and store.folders() and not str(form.get("folder", "")).isdigit():
            problem = "Choose the folder of the place."
        if not problem and not store.save_measure(m, number("folder"), number("id")):
            problem = "This measure or its folder was deleted, so nothing was saved."
        if problem:
            return measures_page(request, {**m, "id": number("id"), "folder_id": number("folder") if form.get("folder") else None}, problem, 400)
        return RedirectResponse("/energy/measures", 303)

    @app.post("/energy/measures/{measure_id}/delete")
    def delete_measure(measure_id: int):
        store.delete_measure(measure_id)
        return RedirectResponse("/energy/measures", 303)

    @app.get("/energy/report")
    def energy_report(request: Request, last: str = ""):
        """The same twelve months, made for printing or saving as PDF, with every bill behind them."""
        shown = twelve_months(request, last)
        rows, lost = trail(shown["e"], shown["docs"], store.deleted(chosen(request))) if shown["e"]["months"] else ([], [])
        return page(request, "energy-report.html", organisation=settings.organisation, today=date.today().isoformat(), trail=rows, lost=lost, **shown)

    @app.post("/energy/production")
    def save_production(request: Request, unit: str = Form("", max_length=60), last: str = Form(""), month: list[str] = Form([]), quantity: list[str] = Form([])):
        good, bad = {}, False
        for m, text in zip(month, quantity):
            value, fine = energy.clean_quantity(text)
            if fine and re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", m):
                good[m] = value
            else:
                bad = True  # the figure that was stored for this month stays
        store.save_production(chosen(request), unit, good)
        return RedirectResponse("/energy?" + urlencode({"last": last[:7]} | ({"problem": 1} if bad else {})) + "#months", 303)

    @app.get("/reports")
    def reports(request: Request, start: str = "", end: str = ""):
        start, end = period(start, end)
        docs, undated = export.in_period(export.load(store, True, chosen(request)), start, end)
        return page(request, "reports.html", start=start, end=end, undated=undated,
                    energy_bills=any(d["doc_type"] == "utility_bill" for d in docs), corrections=sum(len(d["corrections"]) for d in docs), **overview(docs))

    @app.get("/report")
    def report(request: Request, start: str = "", end: str = "", doc: int = 0, all: int = 0):
        """One page made for printing or saving as PDF: a whole period, or one document."""
        start, end = period(start, end)
        docs, undated = ([get_doc(doc)], 0) if doc else export.in_period(export.load(store, not all, chosen(request)), start, end)
        docs = [d for d in docs if d["state"] in ("approved", "ready", "review")]
        docs.sort(key=lambda d: (d["fields"].get("date", {}).get("value", ""), d["id"]))
        return page(request, "report.html", docs=docs, start=start, end=end, undated=undated, single=bool(doc), summary=summary,
                    unapproved=sum(d["state"] != "approved" for d in docs), organisation=settings.organisation,
                    today=date.today().isoformat(), **overview(docs))

    @app.get("/export.xlsx")
    def excel(request: Request, all: int = 0, start: str = "", end: str = ""):
        now = frame(request)
        folder = "" if now["folder"] is None else "-" + (re.sub(r"[^A-Za-z0-9]+", "-", now["folder_name"]).strip("-") or str(now["folder"]))
        return workbook(f"HESB-Lens{folder}-{'all' if all else 'approved'}.xlsx", not all, *period(start, end), now["folder"])

    @app.get("/power-bi.xlsx")
    def power_bi():
        """The same address always gives the approved documents of all folders, so Power BI can refresh from it."""
        return workbook("HESB-Lens-power-bi.xlsx", True)

    def workbook(name: str, only_approved: bool, start: str = "", end: str = "", folder: int | None = None):
        return Response(export.build(store, only_approved, start, end, folder, settings.grid, settings.default_currency), headers={"Content-Disposition": f'attachment; filename="{name}"'},
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")

    return app
