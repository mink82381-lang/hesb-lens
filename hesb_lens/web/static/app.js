"use strict";
const $ = (id) => document.getElementById(id);
const post = (url, data) => fetch(url, { method: "POST", body: data });

/* ---- Photos from the phone ---- */
let phoneOpen = false, phoneSeen = 0, phoneBefore = -1;
function watchPhone(p) {
  if (!phoneOpen) {  // another page is open: offer the new photo, but never take the person away from their work
    if (phoneBefore < 0 || !p.on) phoneBefore = p.received;
    if (p.received > phoneBefore) {
      let a = document.querySelector(".phone-new");
      if (!a) document.body.append(a = Object.assign(document.createElement("a"), { className: "button primary phone-new" }));
      a.href = `/documents/${p.newest}`; a.textContent = "New photo from the phone. Open it";
    }
    return;
  }
  if (!p.on) return closePhone("The phone connection has closed.");
  if (p.received > phoneSeen) {
    const one = p.received === phoneSeen + 1;
    phoneSeen = p.received;
    if (one && !$("trial")) return location.assign(`/documents/${p.newest}`);  // watch it being read
    $("phone-text").textContent = `${p.received} photos received.`;
  }
}
function closePhone(text) { phoneOpen = false; $("phone-live").hidden = $("phone-close").hidden = true; $("phone-open").hidden = false;
  $("phone-problem").hidden = !text; $("phone-problem").textContent = text || ""; }
async function openPhone(address) {
  const f = new FormData(); f.set("address", address || "");
  const into = document.querySelector(".into select"); if (into) f.set("folder", into.value);
  $("phone-open").disabled = true;
  let r;
  try { r = await (await post("/phone", f)).json(); } catch { $("phone-open").disabled = false; return closePhone("HESB Lens did not answer. Try again."); }
  $("phone-open").disabled = false;
  if (r.problem) return closePhone(r.problem);
  closePhone(); showPhone(0); $("phone-code").dataset.address = r.address;
  $("phone-others").hidden = !r.others.length;
  $("phone-others").textContent = r.others.length ? `Still nothing? This laptop has more than one network (now ${r.address}). Try ` : "";
  for (const a of r.others) $("phone-others").append(Object.assign(document.createElement("button"), { type: "button", className: "plain", textContent: a, onclick: () => openPhone(a) }), " ");
}
function showPhone(received) {
  phoneOpen = true; phoneSeen = received;
  $("phone-code").src = `/phone/qr.svg?${Date.now()}`;
  $("phone-live").hidden = $("phone-close").hidden = false; $("phone-open").hidden = true;
  $("phone-text").textContent = received ? `${received} photo${received === 1 ? "" : "s"} received. Ready for the next one.` : "Waiting for the first photo.";
  poll();
}
if ($("phone")) {
  $("phone-open").onclick = () => openPhone();
  $("phone-close").onclick = async () => { closePhone(); await post("/phone/close", new FormData()); };
  fetch("/status").then((r) => r.json()).then((s) => s.phone.on && !phoneOpen && showPhone(s.phone.received)).catch(() => {});
}

/* ---- Backup ---- */
function watchBackup(b) {
  const note = $("saving"), panel = $("backup-state");
  if (note && !b.restore) { note.hidden = b.level !== "bad"; if (note.querySelector("span")) note.querySelector("span").textContent = b.problem; }
  if (!panel) return;
  if (b.working) $("backup-working").textContent = `${b.working}. Leave the drive plugged in.`;
  const now = [b.level, b.problem, b.here, !!b.working, b.last && b.last.at].join("|");
  if (panel.dataset.now && panel.dataset.now !== now && !document.activeElement?.closest(".places")) return location.reload();
  panel.dataset.now = now;
}
for (const f of document.querySelectorAll("form[data-restore]")) f.onsubmit = (e) => {
  const button = f.querySelector("button");
  if (button.className !== "danger") { e.preventDefault(); button.className = "danger"; button.textContent = "Yes, bring this one back"; f.querySelector("small").hidden = false; return; }
  button.disabled = true; button.textContent = "Checking every file…";
};

/* ---- AI state and reading progress ---- */
let edited = false, sessionTotal = 0, wasBusy = false, timer = 0;
async function poll() {
  clearTimeout(timer);
  const watched = $("second") || $("explaining");
  let s;
  try { s = await (await fetch("/status" + (watched ? `?doc=${watched.dataset.id}` : ""))).json(); }
  catch { $("ai").textContent = "HESB Lens has stopped. Close it and open it again."; $("ai").className = "ai off"; return void (timer = setTimeout(poll, 5000)); }
  const waiting = s.counts.queued + s.counts.reading;
  dispatchEvent(new CustomEvent("lens-status", { detail: waiting }));
  $("ai").className = "ai" + (s.without_ai || s.ai.ready ? "" : " off");
  $("ai").textContent = s.without_ai ? "Reading without the AI" : !s.ai.ready ? s.ai.problem : s.starting ? "The AI is starting" : `AI ready: ${s.ai.model}`;
  if ($("progress")) {
    sessionTotal = waiting ? Math.max(sessionTotal, waiting) : 0;
    $("progress").hidden = !waiting;
    if (waiting) {
      $("fill").style.transform = `scaleX(${(sessionTotal - waiting) / sessionTotal})`;
      const paused = !s.without_ai && !s.ai.ready && !s.now;
      $("progress-text").textContent = paused ? `${waiting} waiting. ${s.ai.problem}` :
        `${waiting} left.` + (s.now ? ` ${s.now.name}: ${s.now.step}.` + (s.first[s.now.id] ? ` First view: ${s.first[s.now.id]}, still checking.` : "") : "");
      $("progress-help").hidden = !paused;
    }
    if (wasBusy && !waiting && !$("trial")) return location.assign("/documents");
  }
  if (!$("progress") && waiting) $("ai").textContent = `Reading, ${waiting} left`;
  if (wasBusy && !waiting && document.querySelector(".work .metrics, .work .list") && !$("print") && !$("measure")) return location.reload();
  const w = $("waiting");
  if (w && !waiting && !wasBusy) return location.reload();
  if (w && w.dataset.seen && w.dataset.seen !== String(s.now && s.now.id) && w.dataset.seen === w.dataset.id) return location.reload();
  if (w && s.now) w.dataset.seen = s.now.id;
  if (w && s.now && String(s.now.id) === w.dataset.id) w.textContent = `${s.starting ? "The AI is still starting, so this document takes longer" : s.now.step}. This page updates by itself.`;
  if ($("early")) {
    const seen = s.first[$("waiting").dataset.id];
    $("early").hidden = seen === undefined;
    if (seen !== undefined) {
      const img = $("early").querySelector("img");
      if (img.hidden) { img.src = `/documents/${$("waiting").dataset.id}/preview.jpg`; img.hidden = false; }
      $("early").querySelector("ul").replaceChildren(...seen.split(" · ").filter(Boolean).map((x) => Object.assign(document.createElement("li"), { textContent: x })));
    }
  }
  if ($("second") && s.looked && !edited) return location.reload();
  if (!waiting && s.second && (s.without_ai || s.ai.ready)) $("ai").textContent += `. Checking ${s.second} doubtful document${s.second === 1 ? "" : "s"} again`;
  const e = $("explaining");
  if (e && s.explained) {
    if (!edited) return location.reload();
    e.textContent = "English names and groups are ready. Save your changes to see them.";
  }
  if (!waiting && s.explaining && (s.without_ai || s.ai.ready)) $("ai").textContent += `. Explaining ${s.explaining} document${s.explaining === 1 ? "" : "s"}`;
  wasBusy = waiting > 0;
  if ($("trial")) refreshTrial(`${s.counts.queued} ${s.now ? s.now.id : ""} ${s.second} ${Object.values(s.counts)}`);
  watchPhone(s.phone); watchBackup(s.backup);
  timer = setTimeout(poll, phoneOpen ? 700 : waiting ? 500 : s.starting || s.phone.on || (s.backup.working && $("backup-state")) ? 1500 : watched || s.second ? 1200 : 6000);
}
poll();
if ($("no-ai")) $("no-ai").onclick = async () => { const f = new FormData(); f.set("use", "off"); await post("/ai", f); poll(); };

addEventListener("keydown", (e) => {
  const box = document.querySelector(".search input");
  if (box && (e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); box.focus(); }
});

/* ---- Live test ---- */
let trialSeen = "";
async function refreshTrial(state) {
  if (state === trialSeen) return;
  const before = document.activeElement?.closest("[data-verdict]");
  trialSeen = state;
  try {
    const html = new DOMParser().parseFromString(await (await fetch("/live-test")).text(), "text/html");
    if (!html.getElementById("trial")) return location.reload();  // finished in another window
    for (const id of ["trial", "trial-score"]) $(id).replaceChildren(...html.getElementById(id).childNodes);
    if (before) document.querySelector(`[data-receipt="${before.dataset.receipt}"][data-field="${before.dataset.field}"][data-verdict="${before.dataset.verdict}"]`)?.focus();
  } catch { trialSeen = "again"; }
}
if ($("trial")) $("trial").addEventListener("click", async (e) => {
  const b = e.target.closest("[data-verdict]");
  if (!b) return;
  const f = new FormData();
  f.set("field", b.dataset.field); f.set("verdict", b.getAttribute("aria-pressed") === "true" ? "" : b.dataset.verdict);
  b.disabled = true;
  try { if (!(await post(`/live-test/answers/${b.dataset.receipt}`, f)).ok) throw new Error(); trialSeen = "judged"; b.disabled = false; b.focus(); await refreshTrial("judged now"); }
  catch { b.disabled = false; $("trial-problem").hidden = false; }
});

/* ---- Settings ---- */
if ($("use-ai")) $("use-ai").onclick = async () => {
  const on = $("use-ai").getAttribute("aria-pressed") !== "true", f = new FormData();
  f.set("use", on ? "on" : "off");
  if ((await post("/ai", f)).ok) { $("use-ai").setAttribute("aria-pressed", on); poll(); }
};
if ($("motion")) {
  $("motion").setAttribute("aria-pressed", localStorage.getItem("motion") !== "off");
  $("motion").onclick = () => {
    const on = $("motion").getAttribute("aria-pressed") !== "true";
    localStorage.setItem("motion", on ? "on" : "off"); $("motion").setAttribute("aria-pressed", on);
  };
}

/* ---- Upload ---- */
const drop = $("upload");
if (drop) {
  const input = $("files");
  for (const e of ["dragenter", "dragover"]) drop.addEventListener(e, () => drop.classList.add("over"));
  for (const e of ["dragleave", "drop"]) drop.addEventListener(e, () => drop.classList.remove("over"));
  input.onchange = async () => {
    if (!input.files.length) return;
    const box = $("result"), data = new FormData(drop);
    box.hidden = false; box.textContent = "Uploading…"; input.disabled = true;
    try {
      const response = await post("/upload", data);
      if (!response.ok) throw new Error();
      const r = await response.json();
      if (r.open && !$("trial")) return location.assign(`/documents/${r.open}`);  // one receipt: watch it being read
      box.textContent = `${r.added} document${r.added === 1 ? "" : "s"} added.` + (r.skipped.length ? ` ${r.skipped.length} skipped:` : "");
      if (r.skipped.length) {
        const list = document.createElement("ul");
        for (const x of r.skipped) { const li = document.createElement("li"); li.textContent = `${x.name}: ${x.reason} `;
          if (x.id) { const a = document.createElement("a"); a.href = `/documents/${x.id}`; a.textContent = "Open the document"; li.append(a); }
          list.append(li); }
        box.append(list);
      }
    } catch { box.textContent = "The upload did not work. Check that HESB Lens is still running, then try again."; }
    input.disabled = false; input.value = "";
    poll();
  };
}

/* ---- Folders ---- */
if ($("moving")) {
  const boxes = [...document.querySelectorAll("input[name=doc]")];
  const count = () => { const n = boxes.filter((b) => b.checked).length; $("moving").hidden = !n; $("pick-all").checked = n === boxes.length;
    $("moving").firstElementChild.textContent = `Put ${n} document${n === 1 ? "" : "s"} into`; };
  $("pick-all").onchange = () => { boxes.forEach((b) => (b.checked = $("pick-all").checked)); count(); };
  boxes.forEach((b) => (b.onchange = count)); count();
}
const into = document.querySelector(".into select");
if (into) into.onchange = () => { if (phoneOpen) openPhone($("phone-code").dataset.address); };
if ($("bi-address")) $("bi-address").onfocus = (e) => e.target.select();

if ($("print")) $("print").onclick = () => print();

/* ---- Review ---- */
const form = $("answers");
function show(lines) {
  document.querySelectorAll("rect.on").forEach((r) => r.classList.remove("on"));
  const found = lines.map((n) => document.querySelector(`rect[data-line="${n}"]`)).filter(Boolean);
  found.forEach((r) => r.classList.add("on"));
  $("hint").textContent = found.length ? "Marked: the printed text this answer was checked against." : "This answer has no matching text on the page.";
  if (found.length) {
    const box = $("pages"), a = found[0].getBoundingClientRect(), b = box.getBoundingClientRect();
    if (a.top < b.top || a.bottom > b.bottom || a.left < b.left || a.right > b.right)
      box.scrollBy({ top: a.top - b.top - b.height / 3, left: a.left - b.left - 40 });
  }
}
if (form) {
  form.addEventListener("focusin", (e) => {
    const row = e.target.closest("[data-lines]");
    form.querySelectorAll(".active").forEach((x) => x.classList.remove("active"));
    if (!row) return;
    row.classList.add("active");
    show(row.dataset.lines ? row.dataset.lines.split(",") : []);
  });
  const title = document.title;
  const changed = () => { edited = true; document.title = `• ${title}`; };  // the window asks before it closes a page with this mark
  form.addEventListener("input", (e) => {
    if (!edited && $("second")) { post(`/documents/${$("second").dataset.id}/hold`, new FormData()); $("second").hidden = true; }
    changed();
    const chip = e.target.closest(".field, tr")?.querySelector(".chip");
    if (chip) { chip.className = "chip changed"; chip.textContent = "Changed"; }
  });
  form.addEventListener("click", (e) => {
    if (e.target.closest(".remove")) {
      if (!edited && $("second")) { post(`/documents/${$("second").dataset.id}/hold`, new FormData()); $("second").hidden = true; }
      e.target.closest("tr").remove(); changed(); }
  });
  $("add-item").onclick = () => {
    $("items").tBodies[0].append($("new-item").content.cloneNode(true));
    $("items").tBodies[0].lastElementChild.querySelector("[name=item_description]").focus();
  };
  form.addEventListener("keydown", (e) => {
    if (e.key !== "Enter" || e.target.tagName === "BUTTON") return;
    if (e.ctrlKey || e.metaKey) { e.preventDefault(); form.requestSubmit(form.querySelector("[value=approve]")); }
    else if (["INPUT", "TEXTAREA"].includes(e.target.tagName)) e.preventDefault();  // Enter alone must not approve by accident
  });
  /* The first click on Approve lists what nobody has looked at yet. The second click approves. */
  let warned = "";
  const unchecked = () => {
    const names = [...form.querySelectorAll(".field")].filter((f) => !f.dataset.seen && f.querySelector(".chip.needs-review")).map((f) => f.querySelector("label").textContent);
    for (const row of $("items").tBodies[0].rows) {
      const name = row.querySelector("[name=item_description]").value.trim() || "without a name";
      if (!row.querySelector("[name=item_amount]").value.trim()) names.push(`item ${name} has no amount`);
      else if (!row.dataset.seen && row.querySelector(".chip.needs-review")) names.push(`item ${name}`);
    }
    return names.join(", ");
  };
  form.addEventListener("submit", (e) => {
    const left = e.submitter?.value === "approve" ? unchecked() : "";
    if (left && left !== warned) {
      e.preventDefault();
      warned = left;
      $("unchecked").hidden = false;
      $("unchecked").textContent = `Please compare these with the picture first: ${left}. If they are right, click Approve again.`;
      $("unchecked").scrollIntoView({ block: "center" });
      return;
    }
    edited = false; document.title = title;
  });
  /* Check one by one: only the doubtful answer is shown, beside its place on the picture. Nothing is approved by this. */
  const doubtful = () => [...form.querySelectorAll(".field.needs-review, #items tbody tr.needs-review")];
  const word = (n) => `Check ${n} doubtful answer${n === 1 ? "" : "s"} one by one`;
  let list = [], at = 0;
  const step = () => {
    list.forEach((x) => x.classList.toggle("current", x === list[at]));
    const x = list[at];
    form.classList.toggle("on-item", x.tagName === "TR");
    $("stepper").querySelector("p").textContent = `${at + 1} of ${list.length}`;
    $("stepper").querySelector("h2").textContent = x.tagName === "TR" ? "Is this item right?" : `Is the ${x.querySelector("label").textContent.toLowerCase()} right?`;
    $("step-next").querySelector("[data-go='-1']").disabled = !at;
    label();
    x.querySelector("input:not([type=hidden]), textarea").focus({ preventScroll: true });
  };
  const label = () => { const x = list[at]; $("step-next").querySelector("[data-go='1']").textContent = x.querySelector(".chip.changed") ? "Keep my change" : "This is right"; };
  const leave = (done) => {
    form.classList.remove("one", "on-item"); list.forEach((x) => x.classList.remove("current"));
    $("stepper").hidden = $("step-next").hidden = true;
    const left = doubtful().filter((x) => !x.dataset.seen).length;
    $("start-check").hidden = !left; $("start-check").querySelector("span").textContent = word(left);
    if (done) {
      $("unchecked").hidden = false; $("unchecked").textContent = "You have looked at every doubtful answer. Approve it when you are ready.";
      form.querySelector("[value=approve]").focus(); $("unchecked").scrollIntoView({ block: "center" });
    }
  };
  if (doubtful().length) { $("start-check").hidden = false; $("start-check").querySelector("span").textContent = word(doubtful().length); }
  $("start-check").onclick = () => {
    list = doubtful().filter((x) => !x.dataset.seen); at = 0;
    if (!list.length) return leave(true);
    if ($("second")) { post(`/documents/${$("second").dataset.id}/hold`, new FormData()); $("second").hidden = true; }
    form.classList.add("one"); $("start-check").hidden = true; $("stepper").hidden = $("step-next").hidden = false;
    step();
  };
  $("step-next").onclick = (e) => {
    const go = e.target.dataset.go;
    if (go === "0") return leave(false);
    if (go === "1") { list[at].dataset.seen = 1; if (at + 1 === list.length) return leave(true); at += 1; step(); }
    if (go === "-1" && at) { at -= 1; step(); }
  };
  form.addEventListener("input", () => { if (form.classList.contains("one")) label(); });
  addEventListener("beforeunload", (e) => { if (edited) e.preventDefault(); });
  $("zoom").onclick = () => {
    const big = $("pages").classList.toggle("big");
    $("zoom").textContent = big ? "Zoom out" : "Zoom in"; $("zoom").setAttribute("aria-pressed", big);
  };
}
const ask = $("ask");
if (ask) ask.onsubmit = async (e) => {
  e.preventDefault();
  const reply = $("reply"), button = ask.querySelector("button");
  button.disabled = true; reply.textContent = "The AI is reading the picture…";
  try {
    const r = await (await post(ask.action, new FormData(ask))).json();
    if (r.error) reply.textContent = r.error;
    else if (!r.found) reply.textContent = "The AI could not find this on the document.";
    else {
      reply.textContent = r.answer + " ";
      if (r.supported) show(r.lines.map(String));
      else { const m = document.createElement("mark"); m.textContent = "Not confirmed by the printed text"; reply.append(m); }
    }
  } catch { reply.textContent = "The question could not be answered. Try again."; }
  button.disabled = false;
};

/* ---- Ask about all receipts ---- */
const askAll = $("ask-all");
if (askAll) {
  const send = async (ignore = "") => {
    const button = askAll.querySelector("button"), box = $("answer-all"), data = new FormData(askAll);
    data.set("ignore", ignore); button.disabled = true; box.textContent = "Looking through your receipts…"; box.className = "quiet";
    try {
      const r = await post("/ask", data);
      if (!r.ok) throw new Error();
      box.replaceChildren(...new DOMParser().parseFromString(await r.text(), "text/html").body.childNodes); box.className = "";
    } catch { box.textContent = "The question could not be answered. Check that HESB Lens is still running, then try again."; }
    button.disabled = false;
  };
  askAll.onsubmit = (e) => { e.preventDefault(); send(); };
  for (const b of document.querySelectorAll(".example")) b.onclick = () => { $("question").value = b.textContent; send(); };
  $("answer-all").onclick = (e) => { const b = e.target.closest("[data-ignore]"); if (b) send(b.dataset.ignore); };
}
/* ---- Company rules ---- */
if ($("new-rule")) {
  const kind = $("new-rule").elements.kind, value = $("new-rule").elements.value;
  (kind.onchange = () => {
    for (const x of $("new-rule").querySelectorAll("[data-for]")) x.hidden = !x.dataset.for.split(" ").includes(kind.value);
    value.placeholder = { most: "50", words: "cigarettes, beer", age: "60" }[kind.value] || "";
    value.closest("label").querySelector("span").textContent = { most: "Amount", words: "Items, with commas between them", age: "Days" }[kind.value] || "Value";
  })();
}

/* energy-saving measures: only the questions that belong to the status, and a second press before one is deleted */
if ($("measure")) {
  const status = $("measure").elements.status;
  (status.onchange = () => {
    for (const x of $("measure").querySelectorAll("[data-for]")) {
      x.hidden = x.dataset.for !== status.value;
      if (x.querySelector("input:not([type=checkbox])")) x.querySelector("input").required = !x.hidden;
    }
  })();
  for (const f of document.querySelectorAll("form[data-ask]")) f.onsubmit = (e) => {
    const button = f.querySelector("button");
    if (button.className === "danger") return;
    e.preventDefault();
    button.className = "danger";
    button.textContent = "Delete";
  };
}
