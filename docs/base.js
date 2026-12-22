(() => {
  'use strict';
  const calm = matchMedia('(prefers-reduced-motion: reduce)');
  // Videos load when near, play when visible, and stay paused once the reader pauses them.
  const vids = [...document.querySelectorAll('video[data-loop]')];
  const load = v => { if (v.dataset.ready) return; v.dataset.ready = 1; v.querySelectorAll('source[data-src]').forEach(s => { s.src = s.dataset.src; }); v.load(); };
  const sync = v => {
    const on = v.dataset.seen === '1' && v.dataset.held !== '1' && !document.hidden;
    if (on) { load(v); v.play().catch(() => {}); } else v.pause();
    const b = v.parentElement.querySelector('.toggle');
    if (b) { const held = v.dataset.held === '1'; b.setAttribute('aria-pressed', held); b.setAttribute('aria-label', held ? b.dataset.play : b.dataset.pause); }
  };
  vids.forEach(v => { v.muted = true; if (calm.matches) { v.dataset.held = '1'; v.poster = v.dataset.still || v.poster; } const b = v.parentElement.querySelector('.toggle'); if (b) b.onclick = () => { v.dataset.held = v.dataset.held === '1' ? '0' : '1'; sync(v); }; sync(v); });
  const near = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting && !calm.matches) load(e.target); }), { rootMargin: '600px' });
  const seen = new IntersectionObserver(es => es.forEach(e => { e.target.dataset.seen = e.isIntersecting ? '1' : '0'; sync(e.target); }), { threshold: .12 });
  vids.forEach(v => { near.observe(v); seen.observe(v); });
  document.addEventListener('visibilitychange', () => vids.forEach(sync));
  document.querySelectorAll('[data-copy]').forEach(b => {
    const label = b.textContent; let t;
    b.addEventListener('click', async () => {
      clearTimeout(t);
      const src = document.getElementById(b.dataset.copy);
      try { await navigator.clipboard.writeText(src.textContent.trim()); b.textContent = b.dataset.done; }
      catch { const r = document.createRange(); r.selectNodeContents(src); const s = getSelection(); s.removeAllRanges(); s.addRange(r); }
      t = setTimeout(() => { b.textContent = label; }, 2200);
    });
  });
})();

// Headings condense out of a liquid blob the first time they are seen.
(() => {
  'use strict';
  if (matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window)) return;
  const NS = 'http://www.w3.org/2000/svg', svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('width', 0); svg.setAttribute('height', 0); svg.setAttribute('aria-hidden', 'true'); svg.style.position = 'absolute';
  document.body.append(svg);
  let n = 0;
  const melt = h => {
    const id = 'melt' + n++, f = document.createElementNS(NS, 'filter');
    f.id = id; f.setAttribute('x', '-10%'); f.setAttribute('width', '120%'); f.setAttribute('y', '-30%'); f.setAttribute('height', '160%'); f.setAttribute('color-interpolation-filters', 'sRGB');
    const b = document.createElementNS(NS, 'feGaussianBlur'), m = document.createElementNS(NS, 'feColorMatrix');
    m.setAttribute('type', 'matrix'); f.append(b, m); svg.append(f); h.style.filter = 'url(#' + id + ')'; h.style.opacity = 1;
    const big = parseFloat(getComputedStyle(h).fontSize) * .17, t0 = performance.now();
    const step = t => {
      const p = Math.min(1, (t - t0) / 1100), e = 1 - Math.pow(1 - p, 3), s = big * (1 - e), k = 1 + 17 * (1 - e) ** .5;
      b.setAttribute('stdDeviation', Math.max(.01, s).toFixed(2));
      m.setAttribute('values', '1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 ' + k.toFixed(2) + ' ' + (-(k - 1) * .42).toFixed(3));
      if (p < 1) requestAnimationFrame(step); else done();
    };
    const done = () => { h.style.filter = ''; f.remove(); };
    setTimeout(done, 1500); // a throttled tab must never leave a heading blurred
    requestAnimationFrame(step);
  };
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) { io.unobserve(e.target); melt(e.target); } }), { threshold: .2 });
  const all = document.querySelectorAll('h1,h2');
  all.forEach(h => { h.style.opacity = 0; io.observe(h); });
  addEventListener('beforeprint', () => all.forEach(h => { h.style.opacity = 1; h.style.filter = ''; }));
})();
