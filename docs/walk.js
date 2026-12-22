// Scrolling walks a camera through the nine gates. The picture is a film rendered from the same 3D scene as the
// opening loop; the words are real text, pinned to each gate with the same camera path the film was rendered with.
// With reduced motion, or without this script, the page is a still picture and a plain list.
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement, calm = matchMedia('(prefers-reduced-motion: reduce)'), flat = matchMedia('(max-height: 419px)'), thrifty = !!(navigator.connection && navigator.connection.saveData);
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), mix = (a, b, x) => a + (b - a) * x;
  const soft = x => { x = clamp(x); return x * x * (3 - 2 * x); };
  const pull = (x, p0, p1, m0, m1) => { x = clamp(x); const q = x * x, c = q * x; return (2 * c - 3 * q + 1) * p0 + (c - 2 * q + x) * m0 + (3 * q - 2 * c) * p1 + (c - q) * m1; };

  const walk = $('.walk'), stage = $('.stage'), rise = $('.rise'), pass = $('.pass'), hero = $('.hero'), vow = $('.vow'), stop = $('.toggle'), mark = $('.mark');
  const signs = $$('.gates li').map(el => ({ el, on: false }));
  const fix = $('.fix'), recs = $$('.recs li').map(el => ({ el, no: +el.dataset.no })), ribs = $('.ribs');

  // ---- the camera path of the film (hero/walk_scene.py)
  const A = 44, B = 204, END = 240, GAP = 2.2, V = GAP / 20;
  let tall = false, aspect = .5229;
  const camera = f => {
    const e = soft(f / A), gap = mix(1.12, GAP, e);
    const y = f <= A ? pull(f / A, .22, 4.4, 0, V * A) : f <= B ? 4.4 + V * (f - A) : pull((f - B) / 36, 22, 25.8, V * 36, V * 9);
    const z = mix(mix(.045, 1.12, soft((f - 3) / 41)), .9, soft((f - 210) / 30));
    const lens = tall ? mix(73.5, 32, e) : mix(50, 28, e), shift = (tall ? .24255 : .165) * (1 - soft((f - 2) / 42));
    return i => { const d = 7.7 + i * gap - y, k = lens / 36 / Math.max(d, .001); return { d, w: 3.2 * k, cy: .5 - ((1.2 - z) * k - shift) / aspect }; };
  };

  // ---- layout: at which frame is each gate at reading distance, and which scroll position shows which frame
  const IN = .95, STEP = .52, OUT = .95, HOLD = .75, RUN = IN + 8 * STEP + OUT + HOLD;
  let W = 0, H = 0, vh = 1, vw = 1, read = 3.3, plan = [], s0 = .74, y0 = 0;
  const measure = () => {
    W = root.clientWidth; H = stage.offsetHeight || innerHeight;
    tall = W / H < .8; aspect = tall ? 2 : .5229;
    vw = tall ? Math.max(W, H / 2) : Math.max(W, H * 1.9124); vh = vw * aspect;
    const k = 3.2 * (tall ? 32 : 28) / 36 * vw;
    read = k / Math.min(.7542 * vw, .84 * W);
    let lo = 0, hi = A + 10;
    for (let n = 0; n < 24; n++) { const m = (lo + hi) / 2; if (camera(m)(0).d > read) lo = m; else hi = m; }
    const at = i => i ? A + 20 * i - (read - 3.3) / V : lo;
    plan = [[0, 0], [.1, 1]];
    for (let i = 0; i < 9; i++) plan.push([IN + i * STEP, at(i)]);
    plan.push([IN + 8 * STEP + OUT, END], [RUN, END]);
    s0 = tall ? .98 : .66; y0 = -(tall ? .15 : .136) * H;
  };
  const frameAt = p => {
    let i = 1;
    while (i < plan.length - 1 && p > plan[i][0]) i++;
    const [p0, f0] = plan[i - 1], [p1, f1] = plan[i];
    let x = clamp((p - p0) / (p1 - p0));
    if (i > 2 && i < 11) x = mix(x, soft(x), .72);           // linger where a gate can be read
    return mix(f0, f1, x);
  };

  // ---- liquid metal for the closing line
  const NS = 'http://www.w3.org/2000/svg', make = (n, a) => { const e = document.createElementNS(NS, n); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const defs = make('svg', { width: 0, height: 0, 'aria-hidden': 'true' }), flow = make('filter', { id: 'flow', x: '-6%', width: '112%', y: '-30%', height: '160%', 'color-interpolation-filters': 'sRGB' });
  const blur = make('feGaussianBlur', { stdDeviation: 0 }), cut = make('feColorMatrix', { type: 'matrix' });
  flow.append(blur, cut); defs.append(flow); defs.style.position = 'absolute'; document.body.append(defs);
  const melt = (box, s, size) => {
    if (s < .004) { box.style.filter = ''; return; }
    const k = 1 + 17 * s ** .5;
    blur.setAttribute('stdDeviation', (size * .17 * s).toFixed(2));
    cut.setAttribute('values', '1 0 0 0 0 0 1 0 0 0 0 0 1 0 0 0 0 0 ' + k.toFixed(2) + ' ' + (-(k - 1) * .42).toFixed(3));
    box.style.filter = 'url(#flow)';
  };

  // ---- the film: fetched whole, so every seek is local
  let ready = false, asked = '', shown = -1;
  const fetchFilm = async () => {
    const url = tall ? pass.dataset.tall : pass.dataset.wide;
    if (asked === url || !root.classList.contains('live')) return;
    asked = url; ready = false;
    try {
      const data = await (await fetch(url)).blob();
      if (asked !== url) return;
      if (pass.src) URL.revokeObjectURL(pass.src);
      pass.src = URL.createObjectURL(data);
      await new Promise((ok, no) => { pass.onloadeddata = ok; pass.onerror = no; pass.load(); });
      try { await pass.play(); pass.pause(); } catch { /* some browsers paint seeks only after a first play */ }
      ready = true; shown = -1; ask();
    } catch { asked = ''; }
  };

  let cur = 0, due = 0, then = 0, playing = true;
  const place = () => clamp(-walk.getBoundingClientRect().top / (stage.offsetHeight || innerHeight), 0, RUN);
  const draw = now => {
    due = 0;
    if (!root.classList.contains('live')) return;
    const p = place(), want = frameAt(p), dt = Math.min(.1, (now - then) / 1000 || .016);
    then = now;
    cur = Math.abs(want - cur) > 90 ? want : mix(cur, want, 1 - Math.exp(-dt * 9));
    if (Math.abs(want - cur) < .03) cur = want;

    const near = soft(p / .62), s = mix(s0, 1, near), y = mix(y0, 0, near), gone = 1 - soft((p - (RUN - .42)) / .34);
    stage.style.setProperty('--s', s.toFixed(4)); stage.style.setProperty('--y', y.toFixed(1) + 'px'); stage.style.setProperty('--m', (78 + 12 * near).toFixed(1) + '%'); stage.style.opacity = gone.toFixed(3);
    const h = 1 - soft(p / .3);
    hero.style.opacity = h.toFixed(3); hero.style.visibility = h < .01 ? 'hidden' : ''; hero.style.transform = 'translateY(' + (-46 * (1 - h)).toFixed(1) + 'px)'; stop.style.opacity = h.toFixed(3); stop.style.visibility = hero.style.visibility;
    const over = ready ? soft((p - .03) / .16) : 0;
    pass.style.opacity = over.toFixed(3); rise.style.opacity = ready ? (1 - soft((over - .5) * 2)).toFixed(3) : (1 - .8 * soft((p - .5) / .4)).toFixed(3);
    if (playing !== over < 1) { playing = over < 1; if (playing) { if (rise.dataset.held !== '1') rise.play().catch(() => {}); } else rise.pause(); }

    const at = camera(cur), mid = H / 2 + y;
    signs.forEach((g, i) => {
      const { d, cy } = at(i), r = read / Math.max(d, .01), o = d > .2 ? soft((r - .75) / .16) * (1 - soft((r - 1.16) / .31)) * soft((p - .5) / .25) : 0, lift = i === 8 ? .075 : 0;
      if (o > .002) { g.el.style.opacity = o.toFixed(3); g.el.style.transform = 'translate(-50%,-50%) translateY(' + (mid + (cy - .5) * vh * s - lift * r * vw * .52 - H / 2).toFixed(1) + 'px) scale(' + (r * .92 + .08).toFixed(4) + ')'; g.on = true; }
      else if (g.on) { g.el.style.opacity = 0; g.on = false; }
    });
    const v = soft((cur - 216) / 20);
    vow.style.opacity = v.toFixed(3); melt(vow, v > 0 ? 1 - v : 0, W * .07);

    if (ready && !pass.seeking) { const f = Math.round(cur); if (f !== shown) { shown = f; pass.currentTime = (f + .5) / 24; } }
    ribsAt();
    if (cur !== want || (ready && shown !== Math.round(cur))) ask();
  };
  const ask = () => { if (!due) due = requestAnimationFrame(draw); };
  pass.addEventListener('seeked', ask);

  // ---- fifty failures: a wave runs along the ribs and stops at the ones that are told
  const bars = [];
  if (ribs) for (let i = 1; i <= 50; i++) { const b = document.createElement('i'); if (ribs.dataset.open.split(',').includes('' + i)) b.className = 'no'; ribs.append(b); bars.push(b); }
  let last = -1;
  const ribsAt = () => {
    const r = fix.getBoundingClientRect();
    if (r.top > innerHeight || r.bottom < 0) return;
    const n = recs.length, t = clamp(-r.top / (r.height - innerHeight)) * (n - .4) - .3, i = clamp(Math.round(t), 0, n - 1);
    const a = clamp(Math.floor(t), 0, n - 1), b = Math.min(n - 1, a + 1), pos = mix(recs[a].no, recs[b].no, soft((clamp(t - a) - .22) / .56));
    if (Math.abs(pos - last) < .001) return;
    last = pos;
    bars.forEach((el, k) => {
      const d = k + 1 - pos, g = Math.exp(-d * d / 9), core = Math.exp(-d * d / .5);
      el.style.setProperty('--h', (.14 + .5 * g + .36 * core).toFixed(3)); el.style.setProperty('--o', (.32 + .68 * g).toFixed(3));
      el.classList.toggle('hot', core > .5);
    });
    recs.forEach((c, k) => { const o = 1 - soft((Math.abs(t - k) - .36) / .13); c.el.style.opacity = k === i || o > 0 ? o.toFixed(3) : 0; c.el.style.transform = 'translateY(' + ((k - t) * 34).toFixed(1) + 'px)'; });
  };

  // ---- the wiring of the architecture, drawn from where the words really are
  const tree = $('.tree'), wires = $('.wires');
  const wire = () => {
    const o = tree.getBoundingClientRect();
    if (!o.width) return;
    wires.setAttribute('viewBox', '0 0 ' + o.width + ' ' + o.height);
    wires.textContent = '';
    const box = e => { const r = e.getBoundingClientRect(); return { x: r.left - o.left + r.width / 2, t: r.top - o.top, b: r.bottom - o.top }; };
    const [a, b, c] = ['.a li', '.b li', '.c li'].map(q => $$(q, tree).map(box)), hub = box($('.hub', tree)), narrow = o.width < 700;
    const lines = [], gap = 14;
    const join = (x0, y0, x1, y1, hot) => { const m = (y0 + y1) / 2; lines.push(['M' + x0 + ' ' + y0 + 'C' + x0 + ' ' + m + ' ' + x1 + ' ' + m + ' ' + x1 + ' ' + y1, hot]); };
    const spread = i => (i - 1) * Math.min(120, o.width * .11);
    a.forEach((n, i) => join(n.x, n.b + gap, hub.x + spread(i), hub.t - 4));
    b.forEach((n, i) => join(hub.x + spread(i), hub.b + 4, n.x, n.t - gap, i === 1));
    if (narrow) join(b[1].x, b[1].b + gap, b[1].x, c[0].t - gap, 1);
    else c.forEach((n, i) => join(b[[0, 0, 1, 2, 2][i]].x, b[1].b + gap, n.x, n.t - gap, i < 2));
    lines.forEach(([d, hot], i) => {
      wires.append(make('path', { d }));
      if (calm.matches) return;
      const run = make('path', { d, class: hot ? 'run hot' : 'run' });
      wires.append(run);
      run.style.setProperty('--l', -Math.ceil(run.getTotalLength() + 40)); run.style.setProperty('--t', (-i * 1.37).toFixed(2) + 's');
    });
  };

  // ---- first sight: figures count up, things rise once
  const digits = $$('.meter b'), count = v => digits.forEach(b => { [...b.children].forEach((s, i) => { s.textContent = String(Math.round(v)).padStart(3, '0')[i]; }); });
  const look = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return;
    look.unobserve(e.target); e.target.classList.add('in');
    if (calm.matches || !e.target.classList.contains('meter')) return;
    const t0 = performance.now(), run = t => { const x = clamp((t - t0) / 1900); count(202 * (1 - (1 - x) ** 4)); if (x < 1) requestAnimationFrame(run); };
    requestAnimationFrame(run); setTimeout(() => count(202), 2300);
  }), { threshold: .25 });

  // ---- where you are, in the bar
  const links = $$('.nav .far[href^="#"]').map(a => ({ a, el: document.getElementById(a.hash.slice(1)) }));
  const here = () => { let now = null; links.forEach(l => { if (l.el.getBoundingClientRect().top < innerHeight * .5) now = l; }); links.forEach(l => { if (l === now) l.a.setAttribute('aria-current', 'true'); else l.a.removeAttribute('aria-current'); }); };

  const mode = () => {
    const on = !calm.matches && !flat.matches && !thrifty;
    root.classList.toggle('live', on); root.classList.toggle('wait', !calm.matches);
    if (on) walk.prepend(mark); else $('.gates').before(mark);      // the menu entry leads to the first gate, or to the plain list
    walk.style.setProperty('--run', RUN);
    if (!on) { [stage, hero, vow, stop, rise, pass, ...signs.map(g => g.el), ...recs.map(c => c.el)].forEach(e => e.removeAttribute('style')); walk.style.setProperty('--run', 0); }
    measure(); last = -1; cur = frameAt(place()); wire(); here(); ask();
    if (on) (window.requestIdleCallback || setTimeout)(fetchFilm, { timeout: 2500 });
  };
  mode();
  $$('.r').forEach(e => look.observe(e));
  calm.addEventListener('change', mode); flat.addEventListener('change', mode);
  addEventListener('scroll', () => { ask(); here(); }, { passive: true });
  let wide = innerWidth, t;
  addEventListener('resize', () => { clearTimeout(t); t = setTimeout(() => { const was = tall; measure(); wire(); last = -1; ask(); if (was !== tall || wide !== innerWidth) { wide = innerWidth; fetchFilm(); } }, 120); });
  if (document.fonts) document.fonts.ready.then(wire);
})();
