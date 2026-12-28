// Scrolling walks a camera through nine lit rooms, from midnight to morning. The film is rendered in Blender and
// fetched whole, so every seek is local; until it is here, stills of the same frames stand in. With reduced motion,
// data saving on, or no script, the page is a still picture and a plain list.
(() => {
  'use strict';
  const $ = (s, r = document) => r.querySelector(s), $$ = (s, r = document) => [...r.querySelectorAll(s)];
  const root = document.documentElement, calm = matchMedia('(prefers-reduced-motion: reduce)'), thrifty = !!(navigator.connection && navigator.connection.saveData);
  const clamp = (v, a = 0, b = 1) => Math.min(b, Math.max(a, v)), mix = (a, b, x) => a + (b - a) * x, soft = x => { x = clamp(x); return x * x * (3 - 2 * x); };
  root.classList.add('js');

  const walk = $('.walk'), stage = $('.stage'), view = $('.view'), film = $('video', view), hero = $('.hero'), vow = $('.vow'), rail = $('.rail'), nav = $('.nav'), mark = $('.mark');
  const signs = $$('.signs li'), dots = $$('.rail a');
  // frame of the film at which each gate is at reading distance, and the scroll position (in screens) that shows it
  const GATE = i => 48 + 25 * i, END = 300, IN = .95, STEP = .62, OUT = .9, HOLD = .85, RUN = IN + 8 * STEP + OUT + HOLD;
  const plan = [[0, 0], [.08, 0], ...signs.map((_, i) => [IN + i * STEP, GATE(i)]), [IN + 8 * STEP + OUT, END], [RUN, END]];
  const frameAt = p => {
    let i = 1; while (i < plan.length - 1 && p > plan[i][0]) i++;
    const [p0, f0] = plan[i - 1], [p1, f1] = plan[i]; let x = clamp((p - p0) / (p1 - p0));
    if (i > 2 && i < 11) x = mix(x, soft(x), .75); else if (i === 2) x = x * x * (2 - x) * .5 + x * .5;
    return mix(f0, f1, x);
  };
  walk.style.setProperty('--run', RUN);
  dots.forEach((a, i) => { const m = document.createElement('span'); m.className = 'mark'; m.id = 'gate-' + (i + 1); m.style.top = ((IN + i * STEP) * 100) + 'svh'; walk.append(m); });

  let tall = false, live = false, ready = false, asked = '', shown = -1, stills = [];
  const wants = () => innerWidth / innerHeight < .9;
  const pose = () => {
    $$('.still', view).forEach(e => e.remove());
    stills = [...signs.map((_, i) => GATE(i)), END].map((f, i) => { const m = new Image(); m.className = 'still'; m.alt = ''; m.decoding = 'async'; m.src = 'media/' + (tall ? 'm' : 'w') + (i + 1) + '.webp'; film.before(m); return { f, m }; });
  };
  const load = async () => {
    const url = tall ? film.dataset.tall : film.dataset.wide;
    if (asked === url || !live) return;
    asked = url; ready = false; film.style.opacity = 0;
    pose();
    try {
      const data = await (await fetch(url)).blob();
      if (asked !== url) return;
      if (film.src) URL.revokeObjectURL(film.src);
      film.src = URL.createObjectURL(data);
      await new Promise((ok, no) => { film.onloadeddata = ok; film.onerror = no; film.load(); });
      try { await film.play(); film.pause(); } catch { /* some browsers paint seeks only after a first play */ }
      ready = true; shown = -1; ask();
    } catch { asked = ''; }
  };

  let cur = 0, due = 0, then = 0, at = -2;
  const place = () => clamp(-walk.getBoundingClientRect().top / (stage.offsetHeight || innerHeight), 0, RUN);
  const show = (el, o, y) => { el.style.opacity = o.toFixed(3); el.style.visibility = o < .01 ? 'hidden' : 'visible'; el.style.transform = y ? 'translateY(' + y.toFixed(1) + 'px)' : ''; };
  const draw = now => {
    due = 0; if (!live) return;
    const p = place(), want = frameAt(p), dt = Math.min(.1, (now - then) / 1000 || .016); then = now;
    cur = Math.abs(want - cur) > 110 ? want : mix(cur, want, 1 - Math.exp(-dt * 10));
    if (Math.abs(want - cur) < .03) cur = want;
    const h = 1 - soft((p - .04) / .32);
    show(hero, h, -40 * (1 - h)); hero.style.pointerEvents = h > .5 ? '' : 'none';
    signs.forEach((el, i) => { const d = cur - GATE(i), o = 1 - soft((Math.abs(d) - 7) / 5.5); show(el, o, d > 0 ? -d * 1.6 : -d * 2.2); });
    const v = soft((cur - 272) / 18); show(vow, v, 26 * (1 - v)); vow.style.pointerEvents = v > .5 ? 'auto' : 'none';
    view.style.setProperty('--ox', (cur < 48 ? mix(75, 50, soft(cur / 48)) : mix(50, 78, soft((cur - 252) / 36))).toFixed(1) + '%');
    view.style.setProperty('--push', soft((cur - 258) / 34).toFixed(3));
    const g = cur < 36 ? -1 : cur > 262 ? 9 : clamp(Math.round((cur - 48) / 25), 0, 8);
    if (g !== at) { at = g; dots.forEach((a, i) => a.classList.toggle('on', i === g)); const off = g < 0 || g > 8; rail.style.opacity = off ? 0 : 1; rail.style.visibility = off ? 'hidden' : ''; rail.style.color = g > 6 ? '#1c0a04' : ''; bar(); }
    if (ready) {
      const f = Math.round(cur);
      if (!film.seeking && f !== shown) { shown = f; film.currentTime = f ? Math.min((f + .5) / 24, film.duration - .03) : .02; }
      film.style.opacity = 1;
    } else stills.forEach((s, i) => s.m.classList.toggle('on', cur > 24 && Math.abs(s.f - cur) === Math.min(...stills.map(t => Math.abs(t.f - cur)))));
    if (cur !== want || (ready && shown !== Math.round(cur))) ask();
  };
  const ask = () => { if (!due) due = requestAnimationFrame(draw); };
  film.addEventListener('seeked', ask);

  // the bar takes the colour of the room below it
  const parts = $$('main > *, footer'), links = $$('.nav .far[href^="#"]').map(a => ({ a, el: document.getElementById(a.hash.slice(1)) }));
  const bar = () => {
    let el = parts[0]; parts.forEach(s => { if (s.getBoundingClientRect().top < 40) el = s; });
    const k = el === walk ? (live ? (at > 6 ? 'clear' : 'clear white') : scrollY < innerHeight * .8 ? 'clear white' : '') : { n: 'n white', f: 'f white', p: 'p' }[el.dataset.bar] || '';
    nav.className = 'nav ' + k;
    let mid = null; parts.forEach(s => { if (s.getBoundingClientRect().top < innerHeight * .5) mid = s; }); const top = l => l.el === mid || (mid === walk && mid.contains(l.el) && at > -1); links.forEach(l => top(l) ? l.a.setAttribute('aria-current', 'true') : l.a.removeAttribute('aria-current'));
  };

  const mode = () => {
    live = !calm.matches && !thrifty; tall = wants();
    root.classList.toggle('live', live);
    if (live) { walk.prepend(mark); mark.style.top = (IN * 100) + 'svh'; } else { $('.signs').before(mark); mark.style.cssText = ''; [hero, vow, ...signs].forEach(e => e.removeAttribute('style')); film.style.opacity = 0; }
    at = -2; cur = frameAt(place()); bar(); ask();
    if (live) { if (document.readyState === 'complete') load(); else addEventListener('load', load, { once: true }); }
  };
  mode(); calm.addEventListener('change', mode);
  addEventListener('scroll', () => { ask(); bar(); }, { passive: true });
  let t; addEventListener('resize', () => { clearTimeout(t); t = setTimeout(() => { if (wants() !== tall) mode(); else { bar(); ask(); } }, 150); });

  // one sentence in, one line of the ledger out
  const say = $('.say'), lines = JSON.parse($('#lines').textContent), picks = $$('.pick button');
  picks.forEach((b, i) => b.addEventListener('click', () => {
    picks.forEach(x => x.setAttribute('aria-pressed', x === b)); $('blockquote', say).textContent = lines[i][0]; $('.r', say).textContent = lines[i][1];
    say.classList.remove('new'); void say.offsetWidth; say.classList.add('new');
  }));

  // ninety-nine sentences, two versions
  const doors = $$('.doors i'), num = $('.score b'), sw = $$('.sw button'); let tick = 0;
  const light = n => {
    sw.forEach(b => b.setAttribute('aria-pressed', +b.dataset.n === n)); doors.forEach((d, i) => d.classList.toggle('on', i < n));
    const from = +num.textContent || 0, t0 = performance.now(), id = ++tick;
    if (calm.matches) { num.textContent = n; return; }
    const run = now => { if (id !== tick) return; const x = clamp((now - t0) / 800); num.textContent = Math.round(mix(from, n, 1 - (1 - x) ** 3)); if (x < 1) requestAnimationFrame(run); };
    requestAnimationFrame(run); setTimeout(() => { if (id === tick) num.textContent = n; }, 1000);
  };
  sw.forEach(b => b.addEventListener('click', () => { played = true; light(+b.dataset.n); }));
  let played = calm.matches;
  const look = new IntersectionObserver(es => es.forEach(e => {
    if (!e.isIntersecting) return; look.unobserve(e.target); e.target.classList.add('in');
    if (e.target.classList.contains('doors') && !played) { num.textContent = 0; light(31); setTimeout(() => { if (!played) light(85); }, 1500); }
  }), { threshold: .3 });
  look.observe($('.bars')); look.observe($('.doors'));

  const cp = $('.cmd button'); cp.addEventListener('click', async () => { try { await navigator.clipboard.writeText($('.cmd code').textContent); cp.textContent = cp.dataset.done; setTimeout(() => { cp.textContent = cp.dataset.say; }, 1800); } catch { getSelection().selectAllChildren($('.cmd code')); } });
})();
