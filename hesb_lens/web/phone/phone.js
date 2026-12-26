"use strict";
const $ = (id) => document.getElementById(id), labels = document.querySelectorAll("label");
let sent = 0, shown = "";
function say(text, look) { $("now").hidden = false; $("now").className = look || ""; $("text").textContent = text; }
async function send(input) {
  const files = [...input.files];
  if (!files.length) return;
  if (shown) URL.revokeObjectURL(shown);
  const picture = files[0].type.startsWith("image/");
  shown = picture ? URL.createObjectURL(files[0]) : "";
  $("seen").hidden = !picture;
  if (picture) $("seen").src = shown;
  labels.forEach((l) => l.classList.add("off"));
  say(files.length === 1 ? "Sending…" : `Sending ${files.length} photos…`);
  $("now").scrollIntoView({ block: "nearest" });
  const data = new FormData();
  files.forEach((f) => data.append("files", f, f.name || "photo.jpg"));
  try {
    const response = await fetch(location.pathname, { method: "POST", body: data });
    if (response.status === 404) say("This link has ended. Scan the QR code on the laptop again.", "bad");
    else {
      const r = await response.json();
      sent += r.added || 0;
      const problem = r.problem || (r.refused || []).join(" ");
      if (problem) say(`${r.added ? `${r.added} sent. ` : ""}${problem}`, "bad");
      else say(`Sent. Look at the laptop.${sent > 1 ? ` ${sent} photos so far.` : ""}`, "good");
    }
  } catch { say("The laptop did not answer. Check that its QR code is still open and that both are on the same Wi-Fi, then try again.", "bad"); }
  labels.forEach((l) => l.classList.remove("off"));
  input.value = "";
}
for (const id of ["camera", "gallery"]) $(id).onchange = (e) => send(e.target);
