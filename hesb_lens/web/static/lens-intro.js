/* The turning 3D H while HESB Lens opens: in its own window (window.py puts it in the first page) and on the front page in a browser. */
(() => {
  const layer = document.getElementById('lens-intro');
  if (!layer) return;
  const nativeStart = layer.hasAttribute('data-startup');
  const reduced = matchMedia('(prefers-reduced-motion: reduce)');
  let leaving = false;
  if (!nativeStart) {
    // The desktop app already showed the startup screen before the server was up.
    if (window.chrome?.webview || location.hash || reduced.matches ||
        performance.getEntriesByType('navigation')[0]?.type === 'back_forward') {
      layer.remove(); return;
    }
    try {
      if (sessionStorage.getItem('lensSeen') || localStorage.getItem('motion') === 'off') {
        layer.remove(); return;
      }
      sessionStorage.setItem('lensSeen', '1');
    } catch { /* privacy mode */ }
    const done = () => {
      if (leaving) return;
      leaving = true;
      layer.classList.add('lens-leave');
      setTimeout(() => layer.remove(), 200);
    };
    // Avoid flashing a loader for a cached page, and never block the interface.
    if (document.readyState === 'complete') { layer.remove(); return; }
    // Once it is visible it stays for a moment, so that it does not flicker. The page under it already works.
    let shown = 0;
    window.addEventListener('load', () => shown ? setTimeout(done, 900 - (performance.now() - shown)) : done(), {once:true});
    window.addEventListener('pagehide', () => layer.remove(), {once:true});
    window.addEventListener('keydown', done, {once:true});
    setTimeout(done, 4500);
    setTimeout(() => { if (!leaving) { layer.hidden = false; shown = performance.now(); } }, 100);
  }
  const mark = layer.querySelector('.lens-emblem');
  const video = mark.querySelector('video');
  const still = () => mark.classList.remove('lens-playing');
  video.addEventListener('error', still);
  video.addEventListener('playing', () => {
    if (!reduced.matches) mark.classList.add('lens-playing');
  });
  function animate(){
    if (reduced.matches) { video.pause(); still(); return; }
    if (!video.hasAttribute('src')) video.src = video.dataset.clip;
    video.muted = true;
    video.play().catch(still);
  }
  reduced.addEventListener('change', animate);
  if(!nativeStart) {
    const observer = new MutationObserver(() => {
      if (layer.isConnected) return;
      reduced.removeEventListener('change',animate);
      observer.disconnect(); video.pause(); video.removeAttribute('src'); video.load();
    });
    observer.observe(layer.parentNode,{childList:true});
  }
  animate();
})();
