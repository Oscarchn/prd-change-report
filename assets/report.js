(() => {
'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const KIND = {add: '新增', del: '删除', mod: '改'};
const reduce = matchMedia('(prefers-reduced-motion: reduce)').matches;
const clamp = (v, a, b) => Math.min(b, Math.max(a, v));
const escH = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));

/* ---------- theme ---------- */
const root = document.documentElement;
try { const t = localStorage.getItem('prd-report-theme'); if (t) root.dataset.theme = t; } catch (e) {}
$('#theme')?.addEventListener('click', () => {
  const cur = root.dataset.theme || (matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light');
  root.dataset.theme = cur === 'dark' ? 'light' : 'dark';
  try { localStorage.setItem('prd-report-theme', root.dataset.theme); } catch (e) {}
});

/* ---------- dock scroll-spy ---------- */
const links = $$('.dock .links a');
const ind = $('.dock .ind');
function moveInd(a) {
  if (!a || !ind) return;
  ind.style.width = a.offsetWidth + 'px';
  ind.style.transform = `translateX(${a.offsetLeft}px)`;
  links.forEach(l => l.classList.toggle('on', l === a));
}
const spy = new IntersectionObserver(es => es.forEach(e => {
  if (e.isIntersecting) moveInd(links.find(l => l.getAttribute('href') === '#' + e.target.id));
}), {rootMargin: '-40% 0px -55% 0px'});
links.forEach(l => { const s = document.getElementById(l.getAttribute('href').slice(1)); if (s) spy.observe(s); });
requestAnimationFrame(() => moveInd(links[0]));
addEventListener('resize', () => moveInd(links.find(l => l.classList.contains('on'))));

/* ---------- specular highlight follows the pointer ---------- */
document.addEventListener('pointermove', e => {
  const g = e.target.closest && e.target.closest('.glass');
  if (!g) return;
  const r = g.getBoundingClientRect();
  g.style.setProperty('--mx', ((e.clientX - r.left) / r.width * 100).toFixed(1) + '%');
  g.style.setProperty('--my', ((e.clientY - r.top) / r.height * 100).toFixed(1) + '%');
}, {passive: true});

/* ---------- reveal ---------- */
const rv = new IntersectionObserver(es => es.forEach(e => {
  if (e.isIntersecting) { e.target.classList.add('in'); rv.unobserve(e.target); }
}), {rootMargin: '0px 0px -6% 0px'});
$$('.reveal').forEach((el, i) => { el.style.transitionDelay = Math.min(i, 4) * 60 + 'ms'; rv.observe(el); });
// Never leave content hidden if the observer does not fire (print, full-page capture, embedded views).
setTimeout(() => $$('.reveal:not(.in)').forEach(el => { el.style.transitionDelay = '0ms'; el.classList.add('in'); }), 1400);

$$('[data-open]').forEach(b => b.addEventListener('click', () => {
  const open = b.dataset.open === '1';
  $$('#text details').forEach(d => { d.open = open; });
}));

/* ---------- compare viewer ---------- */
const MODES = [
  ['side', '并排', '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="7.5" height="14" rx="2"/><rect x="13.5" y="5" width="7.5" height="14" rx="2"/></svg>'],
  ['swipe', '滑动', '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 3v18"/></svg>'],
  ['onion', '叠化', '<svg viewBox="0 0 24 24"><circle cx="9.5" cy="12" r="6"/><circle cx="14.5" cy="12" r="6"/></svg>'],
  ['blink', '闪烁', '<svg viewBox="0 0 24 24"><path d="M13 3L5 14h6l-1 7 8-11h-6z"/></svg>'],
  ['spot', '聚光', '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="4"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3"/></svg>'],
];
const NS = 'http://www.w3.org/2000/svg';
const viewers = {};

class Compare {
  constructor(el, v) {
    this.el = el; this.v = v;
    this.mode = 'side'; this.marks = true; this.active = -1; this.moved = false; this.isFs = false;
    this.t = {s: 1, x: 0, y: 0};
    this.d = [[0, 0], [0, 0]];
    this.swipe = 0.5; this.onion = 0.5; this.hover = null; this.ghost = null;
    this.H = Math.max(v.hb, v.ha);
    this.rev = new Array(v.ia.length).fill(-1);
    v.link.forEach((j, i) => { if (j >= 0) this.rev[j] = i; });
    this.chOf = [new Map(), new Map()];
    v.ch.forEach((c, n) => { if (c.b != null) this.chOf[0].set(c.b, n); if (c.a != null) this.chOf[1].set(c.a, n); });
    this.build();
    this.lastW = 0;
    new ResizeObserver(() => {
      const w = this.stage.clientWidth;
      if (w !== this.lastW) {
        const oldW = this.lastW;
        this.lastW = w;
        if (!this.moved && this.active < 0) this.fit(false);
        else this.preserveCenter(oldW || w, this.paneH());
      } else this.draw();
    }).observe(this.stage);
  }

  build() {
    const v = this.v, el = this.el;
    el.dataset.mode = this.mode;
    const n = v.spots.length;
    const changed = v.mode !== 'same' || v.ch.length;
    el.innerHTML = `
<div class="cmp-bar">
  <div class="seg">${MODES.map(([k, name, ic], i) => `<button data-mode="${k}" title="${name}（按 ${i + 1}）">${ic}<span>${name}</span></button>`).join('')}<i class="si"></i></div>
  <label class="onion">改前<input type="range" min="0" max="100" value="50" aria-label="改后透明度">改后</label>
  <span class="sp"></span>
  <button class="tg on" data-act="marks" title="标出变化（M）">标记</button>
  <div class="zoom"><button class="zb" data-act="out" title="缩小">−</button><output>100%</output><button class="zb" data-act="in" title="放大">+</button><button class="zb" data-act="fit" title="回到全图（0）">全图</button></div>
  <button class="fs" data-act="fs" title="全屏（F）">全屏</button>
</div>
<div class="cmp-stage">
  <div class="pane pb"><div class="world"><img alt="改前" draggable="false" decoding="async" src="${escH(v.src[0])}" width="${v.w}" height="${v.hb}"></div><svg class="ov"></svg><span class="ptag">改前</span></div>
  <div class="pane pa"><div class="world"><img alt="改后" draggable="false" decoding="async" src="${escH(v.src[1])}" width="${v.w}" height="${v.ha}"></div><svg class="ov"></svg><span class="ptag">改后</span></div>
  <div class="handle"><b></b></div>
  <div class="btag"><i></i><span>改前</span></div>
  <div class="tip"></div><div class="toast"></div>
</div>
${n ? `<div class="rail"><button class="nav" data-act="prev" title="上一处（←）">‹</button><div class="list">${v.spots.map((s, i) =>
  `<button class="chip k-${s.kind}" data-spot="${i}" title="${escH(KIND[s.kind] + '：' + s.note)}"><span class="n">${i + 1}</span><span>${escH(s.note || KIND[s.kind])}</span></button>`).join('')}</div><button class="nav" data-act="next" title="下一处（→）">›</button></div>` : ''}
<div class="cmp-hint">${changed ? '捏合或 ⌘/Ctrl + 滚轮缩放 · 拖动平移 · 双击放大 · 键盘 1–5 切换看法' : '两版画面完全一样。'}</div>
${n ? `<div class="closeups"><h5>变化特写<i></i></h5><div class="grid-cu"></div></div>` : ''}`;
    this.stage = $('.cmp-stage', el);
    this.panes = $$('.pane', el).map(p => ({el: p, world: $('.world', p), ov: $('.ov', p)}));
    this.zoomOut = $('output', el);
    this.tip = $('.tip', el); this.toast = $('.toast', el);
    this.handle = $('.handle', el); this.btag = $('.btag', el);
    this.seg = $('.seg', el);
    $$('.world img', el).forEach((im, i) => { im.style.width = v.w + 'px'; im.style.height = (i ? v.ha : v.hb) + 'px'; });
    this.renderCloseups();
    this.bind();
    this.setMode('side');
  }

  renderCloseups() {
    const g = $('.grid-cu', this.el);
    if (!g) return;
    const v = this.v, LIMIT = 8;
    const cssUrl = s => `url("${String(s).replace(/["\\]/g, '\\$&')}")`;
    g.style.setProperty('--img-b', cssUrl(v.src[0]));
    g.style.setProperty('--img-a', cssUrl(v.src[1]));
    const cards = v.spots.map((s, i) => {
      const pad = 26;
      const has = b => b && b[3] - b[1] >= 2;
      const boxes = [s.b, s.a].filter(has);
      let cw = Math.max(...boxes.map(b => b[2] - b[0])) + pad * 2;
      cw = clamp(Math.max(cw, 320), 1, v.w);
      let ch = Math.max(...boxes.map(b => b[3] - b[1])) + pad * 2;
      ch = Math.min(Math.max(ch, 90), cw * 0.8);
      const crop = (b, ih, label) => {
        if (!has(b)) return `<div class="crop none" data-l="${label}" style="aspect-ratio:${cw}/${ch}">${label === '改前' ? '改前没有这块' : '改后已删除'}</div>`;
        const cx = (b[0] + b[2]) / 2, x0 = clamp(cx - cw / 2, 0, Math.max(0, v.w - cw));
        const y0 = clamp(b[1] - pad, 0, Math.max(0, ih - ch));
        const px = v.w > cw ? x0 / (v.w - cw) * 100 : 0, py = ih > ch ? y0 / (ih - ch) * 100 : 0;
        const cls = label === '改前' ? 'cb' : 'ca';
        return `<div class="crop ${cls}" data-l="${label}" style="aspect-ratio:${cw.toFixed(1)}/${ch.toFixed(1)};background-size:${(v.w / cw * 100).toFixed(3)}% auto;background-position:${px.toFixed(3)}% ${py.toFixed(3)}%"></div>`;
      };
      const shape = cw > 1000 ? ' wide stack' : (cw > 560 ? ' wide' : '');
      return `<button class="cu k-${s.kind}${shape}" data-spot="${i}"${i >= LIMIT ? ' hidden' : ''}><div class="t"><span class="n">${i + 1}</span><span>${escH(KIND[s.kind] + ' · ' + (s.note || ''))}</span></div><div class="two">${crop(s.b, v.hb, '改前')}${crop(s.a, v.ha, '改后')}</div></button>`;
    });
    g.innerHTML = cards.join('');
    if (v.spots.length > LIMIT) {
      const more = document.createElement('button');
      more.className = 'pill more';
      more.textContent = `展开全部 ${v.spots.length} 个特写`;
      more.onclick = () => { $$('.cu[hidden]', g).forEach(c => { c.hidden = false; }); more.remove(); };
      g.after(more);
    }
  }

  bind() {
    const el = this.el;
    el.addEventListener('click', e => {
      const m = e.target.closest('.seg button[data-mode]'); if (m) return this.setMode(m.dataset.mode);
      const sp = e.target.closest('[data-spot]');
      if (sp) {
        this.focusSpot(+sp.dataset.spot);
        if (sp.classList.contains('cu')) this.stage.scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'center'});
        return;
      }
      const a = e.target.closest('[data-act]'); if (!a) return;
      ({marks: () => this.toggleMarks(), in: () => this.zoomBy(1.4), out: () => this.zoomBy(1 / 1.4), fit: () => this.fit(true),
        fs: () => this.fullscreen(), prev: () => this.step(-1), next: () => this.step(1)})[a.dataset.act]?.();
    });
    $('.onion input', el).addEventListener('input', e => { this.onion = e.target.value / 100; this.applyMode(); });
    el.addEventListener('keydown', e => {
      if (e.target.tagName === 'INPUT') return;
      const k = e.key;
      if (k >= '1' && k <= '5') this.setMode(MODES[+k - 1][0]);
      else if (k === 'ArrowRight') this.step(1);
      else if (k === 'ArrowLeft') this.step(-1);
      else if (k === '0') this.fit(true);
      else if (k === '+' || k === '=') this.zoomBy(1.4);
      else if (k === '-') this.zoomBy(1 / 1.4);
      else if (k === 'f' || k === 'F') this.fullscreen();
      else if (k === 'm' || k === 'M') this.toggleMarks();
      else return;
      e.preventDefault();
    });
    const st = this.stage;
    st.addEventListener('wheel', e => this.onWheel(e), {passive: false});
    st.addEventListener('dblclick', e => {
      const p = this.local(e);
      if (this.t.s * this.v.w > this.paneW() * 2.6) this.fit(true);
      else this.zoomAt(p.x, p.y, 2.2, true);
    });
    let drag = null;
    st.addEventListener('pointerdown', e => {
      if (e.button !== 0) return;
      if (e.target.closest('.handle')) {
        drag = {swipe: true};
      } else {
        drag = {x: e.clientX, y: e.clientY, moved: false};
        this.panes.forEach(p => p.el.classList.add('drag'));
      }
      st.setPointerCapture(e.pointerId);
      this.el.focus({preventScroll: true});
    });
    st.addEventListener('pointermove', e => {
      if (drag && drag.swipe) {
        const r = st.getBoundingClientRect();
        this.swipe = clamp((e.clientX - r.left - 10) / (r.width - 20), 0, 1);
        this.applyMode();
        return;
      }
      if (drag) {
        const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
        if (Math.abs(dx) + Math.abs(dy) > 2) { drag.moved = true; this.moved = true; }
        drag.x = e.clientX; drag.y = e.clientY;
        this.t.x += dx; this.t.y += dy;
        this.schedule();
        return;
      }
      this.onHover(e);
    });
    const end = () => { drag = null; this.panes.forEach(p => p.el.classList.remove('drag')); };
    st.addEventListener('pointerup', end);
    st.addEventListener('pointercancel', end);
    st.addEventListener('pointerleave', () => { this.hover = null; this.ghost = null; this.tip.classList.remove('on'); this.schedule(); });
    document.addEventListener('fullscreenchange', () => {
      const nowFs = document.fullscreenElement === this.el;
      if (nowFs === this.isFs) return;
      this.isFs = nowFs;
      requestAnimationFrame(() => this.fitKeep());
    });
  }

  /* geometry */
  paneW() { return this.panes[1].el.clientWidth; }
  paneH() { return this.panes[1].el.clientHeight; }
  local(e) {
    const pi = this.paneAt(e);
    const r = this.panes[pi].el.getBoundingClientRect();
    return {x: e.clientX - r.left, y: e.clientY - r.top, pi};
  }
  paneAt(e) {
    if (this.mode === 'side') {
      const r = this.panes[0].el.getBoundingClientRect();
      return e.clientX <= r.right + 5 && e.clientY <= r.bottom + 5 ? 0 : 1;
    }
    if (this.mode === 'swipe') {
      const r = this.panes[1].el.getBoundingClientRect();
      return e.clientX - r.left < this.swipe * r.width ? 0 : 1;
    }
    if (this.mode === 'blink') return this.blinkA ? 1 : 0;
    return 1;
  }
  toWorld(pi, x, y) { const {s} = this.t; return [(x - this.t.x) / s - this.d[pi][0], (y - this.t.y) / s - this.d[pi][1]]; }
  toScreen(pi, b) {
    const {s, x, y} = this.t, [dx, dy] = this.d[pi];
    return [(b[0] + dx) * s + x, (b[1] + dy) * s + y, (b[2] + dx) * s + x, (b[3] + dy) * s + y];
  }

  fit(anim) {
    const W = this.paneW(), H = this.paneH();
    if (!W) return;
    const s = Math.min(W / this.v.w, 2);
    const t = {s, x: (W - this.v.w * s) / 2, y: this.H * s < H ? (H - this.H * s) / 2 : 0};
    this.active = -1; this.moved = false; this.markChips();
    if (anim) this.tween(t, [[0, 0], [0, 0]]);
    else { this.t = t; this.d = [[0, 0], [0, 0]]; this.apply(); }
  }
  clampT() {
    const W = this.paneW(), H = this.paneH(), {s} = this.t;
    const cw = this.v.w * s, chh = this.H * s, m = 60;
    this.t.x = cw <= W ? clamp(this.t.x, -m, W - cw + m) : clamp(this.t.x, W - cw - m, m);
    this.t.y = chh <= H ? clamp(this.t.y, -m, H - chh + m) : clamp(this.t.y, H - chh - m, m);
  }
  zoomAt(px, py, f, anim, pi = 1) {
    const s2 = clamp(this.t.s * f, 0.04, 8);
    const [wx, wy] = this.toWorld(pi, px, py);
    const [dx, dy] = this.d[pi];
    this.moved = true;
    const t = {s: s2, x: px - (wx + dx) * s2, y: py - (wy + dy) * s2};
    if (anim) this.tween(t, this.d);
    else { this.t = t; this.schedule(); }
  }
  zoomBy(f) { this.zoomAt(this.paneW() / 2, this.paneH() / 2, f, true); }
  onWheel(e) {
    const p = this.local(e);
    if (e.ctrlKey || e.metaKey) {
      e.preventDefault();
      this.zoomAt(p.x, p.y, Math.exp(-e.deltaY * 0.0105), false, p.pi);
      return;
    }
    const before = [this.t.x, this.t.y];
    const k = e.deltaMode === 1 ? 32 : 1;
    this.t.x -= e.deltaX * k; this.t.y -= e.deltaY * k;
    this.clampT();
    if (Math.abs(this.t.x - before[0]) + Math.abs(this.t.y - before[1]) > 0.5) { this.moved = true; e.preventDefault(); this.schedule(); }
  }

  /* focus a change: zoom in and line both versions up on it */
  focusBoxes(bb, ab) {
    const W = this.paneW(), H = this.paneH(), pad = 56;
    const real = b => b && b[3] - b[1] >= 2;
    const ref = real(ab) ? ab : (real(bb) ? bb : (ab || bb));
    if (!ref) return;
    let bw = 0, bh = 0;
    [bb, ab].forEach(b => { if (b) { bw = Math.max(bw, b[2] - b[0]); bh = Math.max(bh, b[3] - b[1]); } });
    const s = clamp(Math.min(W / (bw + pad * 2), H / (bh + pad * 2)), 0.08, 3);
    const cx = (ref[0] + ref[2]) / 2, cy = (ref[1] + ref[3]) / 2;
    let dB = [0, 0];
    if (bb && ab && ref === ab) dB = [cx - (bb[0] + bb[2]) / 2, cy - (bb[1] + bb[3]) / 2];
    this.moved = true;
    this.tween({s, x: W / 2 - cx * s, y: H / 2 - cy * s}, [dB, [0, 0]]);
    const shift = Math.hypot(dB[0], dB[1]);
    if (shift > 8) this.say(`改前画面已平移 ${Math.round(shift)}px，对齐到同一处`);
  }
  focusSpot(i) {
    const s = this.v.spots[i]; if (!s) return;
    this.active = i; this.markChips();
    this.focusBoxes(s.b, s.a);
  }
  focusChange(ci) {
    const c = this.v.ch[ci]; if (!c) return;
    this.active = -1; this.markChips();
    this.flash = ci;
    this.focusBoxes(c.b != null ? this.v.ib[c.b] : null, c.a != null ? this.v.ia[c.a] : null);
    clearTimeout(this.flashT); this.flashT = setTimeout(() => { this.flash = null; this.schedule(); }, 1800);
  }
  step(dir) {
    const n = this.v.spots.length; if (!n) return;
    this.focusSpot(this.active < 0 ? (dir > 0 ? 0 : n - 1) : (this.active + dir + n) % n);
  }
  markChips() {
    $$('.chip', this.el).forEach((c, i) => {
      c.classList.toggle('on', i === this.active);
      if (i === this.active) c.scrollIntoView({block: 'nearest', inline: 'center', behavior: reduce ? 'auto' : 'smooth'});
    });
  }
  say(msg) {
    this.toast.textContent = msg; this.toast.classList.add('on');
    clearTimeout(this.toastT); this.toastT = setTimeout(() => this.toast.classList.remove('on'), 2200);
  }

  tween(to, dTo) {
    cancelAnimationFrame(this.tw);
    const from = {...this.t}, dFrom = this.d.map(a => [...a]);
    const t0 = performance.now(), dur = reduce ? 0 : 520;
    const ls0 = Math.log(from.s), ls1 = Math.log(to.s);
    const stepF = now => {
      const k = dur ? Math.min(1, (now - t0) / dur) : 1;
      const e = k < 1 ? 1 - Math.pow(1 - k, 4) : 1;
      this.t = {s: Math.exp(ls0 + (ls1 - ls0) * e), x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e};
      this.d = dFrom.map((a, i) => [a[0] + (dTo[i][0] - a[0]) * e, a[1] + (dTo[i][1] - a[1]) * e]);
      this.apply();
      if (k < 1) this.tw = requestAnimationFrame(stepF);
    };
    this.tw = requestAnimationFrame(stepF);
  }
  schedule() {
    if (this.raf) return;
    this.raf = requestAnimationFrame(() => { this.raf = 0; this.apply(); });
  }
  apply() {
    const {s, x, y} = this.t;
    this.panes.forEach((p, i) => {
      const [dx, dy] = this.d[i];
      p.world.style.transform = `translate3d(${x + dx * s}px,${y + dy * s}px,0) scale(${s})`;
    });
    this.zoomOut.value = Math.round(s * 100) + '%';
    this.draw();
  }

  /* modes */
  preserveCenter(oldW, oldH) {
    const newW = this.paneW(), newH = this.paneH();
    if (!newW || !oldW) return;
    const [cx, cy] = this.toWorld(1, oldW / 2, oldH / 2);
    const [dx, dy] = this.d[1];
    this.t.x = newW / 2 - (cx + dx) * this.t.s;
    this.t.y = newH / 2 - (cy + dy) * this.t.s;
    this.clampT();
    this.apply();
  }
  setMode(m) {
    const oldW = this.paneW(), oldH = this.paneH();
    this.mode = m; this.el.dataset.mode = m;
    $$('.seg button', this.el).forEach(b => b.classList.toggle('on', b.dataset.mode === m));
    const on = $(`.seg button[data-mode="${m}"]`, this.el), si = $('.si', this.el);
    requestAnimationFrame(() => { si.style.width = on.offsetWidth + 'px'; si.style.transform = `translateX(${on.offsetLeft - 4}px)`; });
    clearInterval(this.blinkT);
    this.blinkA = true;
    if (m === 'blink') this.blinkT = setInterval(() => { this.blinkA = !this.blinkA; this.applyMode(); }, reduce ? 1200 : 650);
    this.hover = null; this.ghost = null; this.tip.classList.remove('on');
    this.applyMode();
    requestAnimationFrame(() => { const w = this.stage.clientWidth; this.lastW = w; this.fitKeep(oldW, oldH); });
  }
  fitKeep(oldW, oldH) {
    if (this.active >= 0) { const s = this.v.spots[this.active]; this.focusBoxes(s.b, s.a); }
    else if (this.moved && oldW) this.preserveCenter(oldW, oldH || this.paneH());
    else this.fit(false);
  }
  applyMode() {
    const [pb, pa] = this.panes.map(p => p.el), m = this.mode;
    pa.style.clipPath = m === 'swipe' ? `inset(0 0 0 ${(this.swipe * 100).toFixed(2)}%)` : '';
    pa.style.opacity = m === 'onion' ? this.onion : (m === 'blink' ? (this.blinkA ? 1 : 0) : 1);
    pb.style.visibility = m === 'spot' ? 'hidden' : '';
    if (m === 'swipe') this.handle.style.left = `calc(10px + ${(this.swipe * 100).toFixed(2)}% - ${this.swipe * 20}px)`;
    if (m === 'blink') {
      this.btag.classList.toggle('a', this.blinkA);
      this.btag.lastChild.textContent = this.blinkA ? '改后' : '改前';
    }
    this.draw();
  }
  toggleMarks() {
    this.marks = !this.marks;
    $('[data-act=marks]', this.el).classList.toggle('on', this.marks);
    this.draw();
  }

  /* hover: point at text in one version, see it in the other */
  onHover(e) {
    if (!this.v.ib.length && !this.v.ia.length) return;
    const p = this.local(e), pi = p.pi;
    const [wx, wy] = this.toWorld(pi, p.x, p.y);
    const boxes = pi ? this.v.ia : this.v.ib;
    let best = -1, area = Infinity;
    for (let i = 0; i < boxes.length; i++) {
      const b = boxes[i];
      if (wx >= b[0] && wx <= b[2] && wy >= b[1] && wy <= b[3]) {
        const a = (b[2] - b[0]) * (b[3] - b[1]);
        if (a < area) { area = a; best = i; }
      }
    }
    const gpi = 1 - pi;
    this.ghost = this.mode === 'side' ? {pi: gpi, w: [wx + this.d[pi][0] - this.d[gpi][0], wy + this.d[pi][1] - this.d[gpi][1]]} : null;
    this.hover = null;
    let tip = '';
    if (best >= 0) {
      const other = pi ? this.rev[best] : this.v.link[best];
      this.hover = pi ? [other >= 0 ? this.v.ib[other] : null, boxes[best]] : [boxes[best], other >= 0 ? this.v.ia[other] : null];
      const ci = this.chOf[pi].get(best);
      if (ci != null) {
        const c = this.v.ch[ci];
        tip = c.kind === 'mod' ? `<b>改</b>${escH(c.old)} → ${escH(c.new)}` : `<b>${KIND[c.kind]}</b>${escH(c.kind === 'add' ? c.new : c.old)}`;
      } else if (other >= 0 && this.mode === 'side') {
        tip = '<b>两版都有</b>另一边已同时高亮';
      }
    }
    if (tip) {
      const r = this.stage.getBoundingClientRect();
      this.tip.innerHTML = tip;
      const tx = clamp(e.clientX - r.left + 14, 6, Math.max(6, r.width - 330)), ty = clamp(e.clientY - r.top + 16, 6, Math.max(6, r.height - 60));
      this.tip.style.transform = `translate(${tx}px,${ty}px)`;
      this.tip.style.left = '0'; this.tip.style.top = '0';
      this.tip.classList.add('on');
    } else this.tip.classList.remove('on');
    this.schedule();
  }

  /* overlay drawing in screen space keeps strokes and badges crisp at any zoom */
  draw() {
    const v = this.v, m = this.mode;
    this.panes.forEach((p, pi) => {
      const W = p.el.clientWidth, H = p.el.clientHeight;
      const vis = r => r[2] >= -20 && r[0] <= W + 20 && r[3] >= -20 && r[1] <= H + 20;
      const parts = [];
      if (m === 'spot' && pi === 1) {
        const holes = [];
        const delLines = [];
        const ox = this.d[0][0] - this.d[1][0], oy = this.d[0][1] - this.d[1][1];
        v.spots.forEach((s, i) => {
          if (s.a && s.a[3] - s.a[1] >= 2) {
            holes.push(s.a);
          } else if (s.a) {
            holes.push([s.a[0], s.a[1] - 14, s.a[2], s.a[1] + 14]);
            delLines.push({b: s.a, i, kind: s.kind});
          } else if (s.b) {
            const mapped = [s.b[0] + ox, s.b[1] + oy, s.b[2] + ox, s.b[3] + oy];
            holes.push(mapped);
            delLines.push({b: mapped, i, kind: s.kind, box: true});
          }
        });
        if (!holes.length) v.ch.forEach(c => { if (c.a != null) holes.push(v.ia[c.a]); });
        if (holes.length) {
          let d = `M0 0H${W}V${H}H0Z`;
          holes.forEach(b => {
            const r = this.toScreen(1, b), q = 10;
            const x0 = r[0] - q, y0 = r[1] - q, x1 = r[2] + q, y1 = r[3] + q, rr = 8;
            d += `M${x0 + rr} ${y0}H${x1 - rr}Q${x1} ${y0} ${x1} ${y0 + rr}V${y1 - rr}Q${x1} ${y1} ${x1 - rr} ${y1}H${x0 + rr}Q${x0} ${y1} ${x0} ${y1 - rr}V${y0 + rr}Q${x0} ${y0} ${x0 + rr} ${y0}Z`;
          });
          parts.push(`<path class="scrim" fill-rule="evenodd" d="${d}"/>`);
        }
        delLines.forEach(dl => {
          const r = this.toScreen(1, dl.b);
          if (!vis(r)) return;
          if (dl.box) parts.push(`<rect class="spr k-${dl.kind}" stroke-dasharray="6 5" style="color:var(--${dl.kind})" x="${r[0]}" y="${r[1]}" width="${r[2] - r[0]}" height="${r[3] - r[1]}" rx="7"/>`);
          else parts.push(`<line class="ins k-${dl.kind}" stroke="currentColor" style="color:var(--${dl.kind})" x1="${r[0]}" y1="${r[1]}" x2="${r[2]}" y2="${r[1]}"/>`);
          const bx = clamp(r[0] - 4, 12, W - 12), by = clamp(r[1] - 4, 12, H - 12);
          parts.push(`<g class="bd"><circle cx="${bx}" cy="${by}" r="10.5" style="fill:var(--${dl.kind})"/><text x="${bx}" y="${by + .5}">${dl.i + 1}</text></g>`);
        });
      }
      if (this.marks && m !== 'spot') {
        const items = pi ? v.ia : v.ib, key = pi ? 'a' : 'b';
        v.ch.forEach((c, ci) => {
          const idx = c[key]; if (idx == null) return;
          const r = this.toScreen(pi, items[idx]); if (!vis(r)) return;
          const fl = this.flash === ci ? ' style="stroke-width:3;fill-opacity:.3"' : '';
          parts.push(`<rect class="m k-${c.kind}" x="${r[0] - 2}" y="${r[1] - 1}" width="${r[2] - r[0] + 4}" height="${r[3] - r[1] + 2}" rx="3"${fl}/>`);
        });
        v.spots.forEach((s, i) => {
          const b = pi ? s.a : s.b; if (!b) return;
          const r = this.toScreen(pi, b);
          if (!vis(r)) return;
          if (b[3] - b[1] < 2) {
            parts.push(`<line class="ins k-${s.kind}" stroke="currentColor" style="color:var(--${s.kind})" x1="${r[0]}" y1="${r[1]}" x2="${r[2]}" y2="${r[1]}"/>`);
          } else {
            parts.push(`<rect class="spr k-${s.kind}${i === this.active ? ' on' : ''}" style="color:var(--${s.kind})" x="${r[0] - 4}" y="${r[1] - 4}" width="${r[2] - r[0] + 8}" height="${r[3] - r[1] + 8}" rx="7"/>`);
          }
          const bx = clamp(r[0] - 4, 12, W - 12), by = clamp(r[1] - 4, 12, H - 12);
          parts.push(`<g class="bd"><circle cx="${bx}" cy="${by}" r="10.5" style="fill:var(--${s.kind})"/><text x="${bx}" y="${by + .5}">${i + 1}</text></g>`);
        });
      }
      if (this.hover && this.hover[pi]) {
        const r = this.toScreen(pi, this.hover[pi]);
        parts.push(`<rect class="hl" x="${r[0] - 3}" y="${r[1] - 2}" width="${r[2] - r[0] + 6}" height="${r[3] - r[1] + 4}" rx="4"/>`);
      }
      if (this.ghost && this.ghost.pi === pi) {
        const r = this.toScreen(pi, [this.ghost.w[0], this.ghost.w[1], this.ghost.w[0], this.ghost.w[1]]);
        parts.push(`<circle class="ghost" cx="${r[0]}" cy="${r[1]}" r="11"/><circle class="ghost2" cx="${r[0]}" cy="${r[1]}" r="2.5"/>`);
      }
      p.ov.innerHTML = parts.join('');
    });
  }

  fullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else this.el.requestFullscreen?.();
  }
}

$$('.cmp[data-src]').forEach(el => {
  const data = JSON.parse(document.getElementById(el.dataset.src).textContent);
  viewers[el.id] = new Compare(el, data);
});

/* text-change rows point into their viewer */
document.addEventListener('click', e => {
  const row = e.target.closest('.chg[data-ci]'); if (!row) return;
  const box = row.closest('[data-for]'), cv = box && viewers[box.dataset.for];
  if (!cv) return;
  cv.focusChange(+row.dataset.ci);
  row.classList.remove('hit'); void row.offsetWidth; row.classList.add('hit');
  cv.stage.scrollIntoView({behavior: reduce ? 'auto' : 'smooth', block: 'center'});
});
document.addEventListener('keydown', e => {
  if ((e.key === 'Enter' || e.key === ' ') && e.target.matches && e.target.matches('.chg[data-ci]')) { e.preventDefault(); e.target.click(); }
});
window.__viewers = viewers;
window.__Compare = Compare;
})();
