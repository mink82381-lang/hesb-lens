"use strict";
/* The front page: menu, folding answers and the moving background. All movement shares one clock. It stops outside the hero,
   when the person prefers less motion, and while receipts are being read, because the AI needs the graphics chip. */
(() => {
const $ = (s, root = document) => root.querySelector(s), $$ = (s, root = document) => Array.from(root.querySelectorAll(s));
const mobile = $("#menu"), header = $("header");
function menu(open) { mobile.setAttribute("aria-expanded", open); header.classList.toggle("open", open); }
mobile.onclick = (e) => { e.stopPropagation(); menu(!header.classList.contains("open")); };
document.addEventListener("click", () => menu(false));
document.addEventListener("keydown", (e) => { if (e.key === "Escape") menu(false); });
function folds(selector, oneOpen, changed) {
  const buttons = $$("button", $(selector));
  buttons.forEach((b, i) => b.onclick = () => {
    const open = b.getAttribute("aria-expanded") === "true";
    buttons.forEach((x) => x.setAttribute("aria-expanded", false));
    if (oneOpen || !open) b.setAttribute("aria-expanded", true);
    if (changed) changed(i);
  });
}
folds("#faqs", false);
folds("#steps", true, (n) => $$(".stepArt .stepMock").forEach((m, i) => m.hidden = i !== n));

const motion = matchMedia("(prefers-reduced-motion: reduce)"), compact = matchMedia("(max-width:720px)"), hover = matchMedia("(hover:hover) and (pointer:fine)");
let busy = false, still = false;
try { still = localStorage.getItem("motion") === "off"; } catch { /* storage is blocked: keep the default */ }
const wanted = () => motion.matches || still || busy;
let paused = wanted();
const hero = $("#home"), stage = $("#home .stage"), sky = $(".atmosphere"), frame = $("#home .glassframe"), dust = $("#dust"), ctx = dust.getContext("2d");
const links = $$("#links a"), layers = $(".layers");
let stars = [], drawGlass, rx = 0, ry = 0, px = 0, py = 0, mx = -1e3, my = -1e3, running = false, last = 0, time = 0;
function measure() {
  const w = hero.clientWidth, h = hero.offsetHeight, ratio = Math.min(1.5, devicePixelRatio);
  sky.style.setProperty("--edge", stage.offsetTop + "px");
  dust.width = w * ratio; dust.height = h * ratio; ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  stars = Array.from({ length: compact.matches ? 25 : 86 }, (_, i) => ({ x: Math.random() * w, y: Math.random() * stage.offsetTop * 1.4, z: 1 + i % 3, a: 0, b: 0 }));
  onScroll();
}
function particles() {
  ctx.clearRect(0, 0, dust.width, dust.height);
  stars.forEach((s, i) => {
    const x = s.x + sin(i + time * .21) * s.z * 6, y = s.y + cos(i * 4 + time * .19) * s.z * 7 + scrollY * .035 * s.z;
    const dx = x - mx, dy = y - my, force = max(0, 1 - Math.hypot(dx, dy) / 140);
    s.a += (dx * force * .6 - s.a) * .08; s.b += (dy * force * .6 - s.b) * .08;
    if (abs(x - innerWidth / 2) < innerWidth * .31 && y < stage.offsetTop * .9) return;
    ctx.fillStyle = ["#8975ff", "#a3ceff", "white", "white"][i % 4]; ctx.globalAlpha = (.23 + .12 * sin(i * 32 + time)) * (i % 3 === 2 ? 1.6 : 1);
    ctx.beginPath(); ctx.arc(x + s.a, y + s.b, s.z * .72, 0, PI * 2); ctx.fill();
  });
}
function animate(now) {
  if (!running) return;
  if (now - last > (compact.matches ? 32 : 15)) {
    time += min(.05, (now - last) / 1000); last = now;
    rx += (px - rx) * .07; ry += (py - ry) * .07;
    const scroll = min(1, scrollY / stage.offsetTop);
    frame.style.setProperty("--rx", (1.85 - ry) * (1 - scroll) + "deg");
    frame.style.setProperty("--ry", rx * 1.65 * (1 - scroll) + "deg");
    $(".sculpt").style.transform = `translate3d(${rx * 13}px,${ry * 9 + scroll * 26}px,0)`;
    $(".one").style.translate = `${-rx * 10}px ${-ry * 7 + scroll * 30}px`;
    $$(".float").forEach((el, i) => el.style.transform = `translate(${rx * (i ? 13 : 9)}px,${ry * (i ? 10 : 14)}px)`);
    if (drawGlass && scrollY < stage.offsetTop) drawGlass(time, rx, ry, scroll);
    particles();
  }
  requestAnimationFrame(animate);
}
function syncMotion() {
  document.documentElement.classList.toggle("paused", paused);
  const visible = scrollY < hero.offsetHeight && !document.hidden;
  hero.classList.toggle("sleep", !visible);
  if (!paused && visible && !running) { running = true; last = performance.now(); requestAnimationFrame(animate); }
  if (paused || !visible) running = false;
  if (paused) {
    for (const el of [frame, $(".sculpt"), $(".one"), ...$$(".float")]) el.removeAttribute("style");
    particles();
  }
}
function onScroll() {
  header.classList.toggle("floating", scrollY > 28);
  const current = links.filter((a) => $(a.hash).getBoundingClientRect().top <= innerHeight * .37).sort((a, b) => $(b.hash).offsetTop - $(a.hash).offsetTop)[0] || links[0];
  links.forEach((a) => a.classList.toggle("active", a === current));
  const line = $("#links i"); line.style.width = current.offsetWidth + "px"; line.style.left = current.offsetLeft + "px";
  const r = layers.getBoundingClientRect(), s = (innerHeight - r.top) / (innerHeight + r.height);
  if (s >= 0 && s <= 1) {
    layers.style.setProperty("--spread", paused ? 1 : .15 + .9 * sin(PI * s));
    layers.style.setProperty("--shine", paused ? "100%" : -120 + 240 * s + "%");
  }
  syncMotion();
}
addEventListener("resize", measure); addEventListener("scroll", onScroll, { passive: true });
document.addEventListener("visibilitychange", syncMotion);
const again = () => { if (paused !== wanted()) { paused = wanted(); syncMotion(); } };
motion.addEventListener("change", again);
addEventListener("lens-status", (e) => { busy = e.detail > 0; again(); });
document.addEventListener("pointermove", (e) => {
  if (!hover.matches || paused) return;
  mx = e.clientX; my = e.clientY + scrollY;
  px = mx / innerWidth * 2 - 1; py = e.clientY / innerHeight * 2 - 1;
  const card = e.target.closest("article");
  if (card) { const r = card.getBoundingClientRect(); card.style.setProperty("--x", mx - r.left + "px"); card.style.setProperty("--y", e.clientY - r.top + "px"); }
});
document.documentElement.addEventListener("pointerleave", () => { px = py = 0; mx = my = -1e3; });
const observe = new IntersectionObserver((entries) => entries.forEach(({ target, isIntersecting }) => {
  if (!isIntersecting) return;
  observe.unobserve(target);
  target.classList.add("reveal");
  if (target.id === "stats" && !paused) {
    const start = performance.now();
    const tick = (now) => {
      const p = min(1, max(0, now - start) / 1100);
      $$("[data-n]").forEach((el) => el.textContent = Math.round(el.dataset.n * (1 - (1 - p) ** 3)));
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  }
}), { threshold: .08 });
$$(".title,.bento article,#stats,#steps,#benefits,.closeout").forEach((el, i) => { if (el.matches("article")) el.style.setProperty("--delay", (i % 3) * .07 + "s"); observe.observe(el); });
measure(); document.fonts.ready.then(measure);
if (!compact.matches && !paused) try { drawGlass = mountGlass($("#glass")); } catch { /* no WebGL: the picture of the ribbon stays */ }
})();
