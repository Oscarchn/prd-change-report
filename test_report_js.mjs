import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import vm from 'node:vm';

function makeEl(cls = '', tag = 'div') {
  const listeners = {};
  const styleProps = {};
  const children = [];
  const el = {
    tagName: tag.toUpperCase(),
    className: cls,
    dataset: {},
    style: {
      setProperty(k, v) { styleProps[k] = v; },
      getPropertyValue(k) { return styleProps[k] || ''; },
    },
    children,
    _html: '',
    _text: '',
    clientWidth: 800,
    clientHeight: 600,
    offsetWidth: 60,
    offsetLeft: 4,
    value: '',
    classList: {
      _set: new Set(cls.split(/\s+/).filter(Boolean)),
      add(...xs) { xs.forEach(x => this._set.add(x)); },
      remove(...xs) { xs.forEach(x => this._set.delete(x)); },
      toggle(x, f) { if (f === undefined) { if (this._set.has(x)) this._set.delete(x); else this._set.add(x); } else if (f) this._set.add(x); else this._set.delete(x); },
      contains(x) { return this._set.has(x); },
    },
    addEventListener(ev, fn) { (listeners[ev] ||= []).push(fn); },
    dispatch(ev, payload) { (listeners[ev] || []).forEach(fn => fn(payload)); },
    closest() { return null; },
    matches() { return false; },
    focus() {},
    scrollIntoView() {},
    setPointerCapture() {},
    getBoundingClientRect() { return {left: 0, top: 0, right: this.clientWidth, bottom: this.clientHeight, width: this.clientWidth, height: this.clientHeight}; },
    set innerHTML(v) { this._html = String(v); },
    get innerHTML() { return this._html; },
    set textContent(v) { this._text = String(v); },
    get textContent() { return this._text; },
    get lastChild() { return {textContent: ''}; },
    after() {},
    querySelector(sel) { return this._map?.[sel] || null; },
    querySelectorAll(sel) { return this._listMap?.[sel] || []; },
  };
  return el;
}

function loadCompare() {
  const docListeners = {};
  const document = {
    documentElement: makeEl('', 'html'),
    fullscreenElement: null,
    addEventListener(ev, fn) { (docListeners[ev] ||= []).push(fn); },
    dispatch(ev, payload) { (docListeners[ev] || []).forEach(fn => fn(payload)); },
    querySelector: () => null,
    querySelectorAll: () => [],
    getElementById: () => null,
    createElement: (tag) => makeEl('', tag),
  };
  const windowObj = {
    document,
    matchMedia: () => ({matches: true}),
    IntersectionObserver: class { observe() {} unobserve() {} },
    ResizeObserver: class { observe() {} },
    requestAnimationFrame: fn => { fn(performance.now()); return 1; },
    cancelAnimationFrame: () => {},
    addEventListener: () => {},
    performance: {now: () => Date.now()},
    localStorage: {getItem: () => null, setItem: () => {}},
  };
  Object.assign(windowObj, windowObj);
  const code = fs.readFileSync(path.resolve('assets/report.js'), 'utf8');
  vm.runInNewContext(code, {
    ...windowObj,
    window: windowObj,
    document,
    matchMedia: windowObj.matchMedia,
    IntersectionObserver: windowObj.IntersectionObserver,
    ResizeObserver: windowObj.ResizeObserver,
    requestAnimationFrame: windowObj.requestAnimationFrame,
    cancelAnimationFrame: windowObj.cancelAnimationFrame,
    performance: windowObj.performance,
    localStorage: windowObj.localStorage,
    setTimeout: () => 0,
    clearTimeout: () => {},
    setInterval: () => 0,
    clearInterval: () => {},
  });
  return {Compare: windowObj.__Compare, document};
}

function makeHost() {
  const host = makeEl('cmp');
  const stage = makeEl('cmp-stage');
  const pb = makeEl('pane pb');
  pb.world = makeEl('world'); pb.ov = makeEl('ov'); pb.clientWidth = 400; pb.clientHeight = 500;
  const pa = makeEl('pane pa');
  pa.world = makeEl('world'); pa.ov = makeEl('ov'); pa.clientWidth = 400; pa.clientHeight = 500;
  const grid = makeEl('grid-cu');
  const tip = makeEl('tip');
  const toast = makeEl('toast');
  const handle = makeEl('handle');
  const btag = makeEl('btag');
  const seg = makeEl('seg');
  const si = makeEl('si');
  const output = makeEl('', 'output');
  const onionInput = makeEl('', 'input');
  const marksBtn = makeEl('tg');
  const modeBtns = ['side', 'swipe', 'onion', 'blink', 'spot'].map(m => {
    const b = makeEl('', 'button');
    b.dataset.mode = m;
    return b;
  });

  host._map = {
    '.cmp-stage': stage,
    'output': output,
    '.tip': tip,
    '.toast': toast,
    '.handle': handle,
    '.btag': btag,
    '.seg': seg,
    '.si': si,
    '.grid-cu': grid,
    '.onion input': onionInput,
    '[data-act=marks]': marksBtn,
  };
  modeBtns.forEach(b => { host._map[`.seg button[data-mode="${b.dataset.mode}"]`] = b; });
  pb.querySelector = s => s === '.world' ? pb.world : pb.ov;
  pa.querySelector = s => s === '.world' ? pa.world : pa.ov;
  pa.getBoundingClientRect = () => ({left: pb.clientWidth + 10, top: 0, right: pb.clientWidth + 10 + pa.clientWidth, bottom: pa.clientHeight, width: pa.clientWidth, height: pa.clientHeight});
  host._listMap = {
    '.pane': [pb, pa],
    '.world img': [makeEl('', 'img'), makeEl('', 'img')],
    '.seg button': modeBtns,
    '.chip': [],
    '.cu[hidden]': [],
  };
  return {host, stage, pb, pa, tip, grid};
}

test('setMode preserves user zoom/pan when moved=true', () => {
  const {Compare} = loadCompare();
  const {host, pb, pa} = makeHost();
  const view = {
    w: 800, hb: 1200, ha: 1200,
    ib: [[10, 10, 100, 30]], ia: [[10, 10, 100, 30]], link: [0],
    ch: [{kind: 'mod', b: 0, a: 0, old: 'a', new: 'b'}],
    spots: [{kind: 'mod', b: [10, 10, 100, 30], a: [10, 10, 100, 30], note: 'edit'}],
    src: ['data:image/png;base64,AA==', 'data:image/png;base64,BB=='],
  };
  const cv = new Compare(host, view);
  cv.focusChange(0);
  const zoomedScale = cv.t.s;
  assert.equal(cv.moved, true);
  assert.ok(zoomedScale > 1);

  // Simulate pane widening when leaving side-by-side mode to swipe mode
  pb.clientWidth = 800; pa.clientWidth = 800;
  cv.setMode('swipe');
  assert.equal(cv.t.s, zoomedScale);
  assert.equal(cv.moved, true);
});

test('spot mode cuts holes and renders badges for pure deletions', () => {
  const {Compare} = loadCompare();
  const {host, pa} = makeHost();
  const view = {
    w: 800, hb: 600, ha: 600,
    ib: [[20, 40, 140, 80]], ia: [], link: [-1],
    ch: [{kind: 'del', b: 0, a: null, old: 'removed', new: null}],
    spots: [{kind: 'del', b: [20, 40, 140, 80], a: null, note: '删除内容'}],
    src: ['data:image/png;base64,AA==', 'data:image/png;base64,BB=='],
  };
  const cv = new Compare(host, view);
  cv.setMode('spot');
  assert.match(pa.ov.innerHTML, /class="scrim"[^>]*d="M0 0H400V500H0ZM/);
  assert.match(pa.ov.innerHTML, /class="spr k-del"/);
  assert.match(pa.ov.innerHTML, /class="bd"/);
});

test('onHover maps ghost cursor across shifted panes and clamps tooltip on narrow stages', () => {
  const {Compare} = loadCompare();
  const {host, stage, pb, pa, tip} = makeHost();
  const view = {
    w: 800, hb: 800, ha: 800,
    ib: [[50, 200, 150, 220]], ia: [[50, 300, 150, 320]], link: [0],
    ch: [], spots: [{kind: 'mod', b: [50, 200, 150, 220], a: [50, 300, 150, 320], note: 'moved'}],
    src: ['data:image/png;base64,AA==', 'data:image/png;base64,BB=='],
  };
  const cv = new Compare(host, view);
  cv.focusBoxes([50, 200, 150, 220], [50, 300, 150, 320]);
  assert.equal(cv.d[0][0], 0);
  assert.equal(cv.d[0][1], 100);

  // Hover center of after item [50..150, 300..320] on narrow stage (width 280)
  stage.clientWidth = 280;
  pb.clientWidth = 135;
  pa.clientWidth = 135;
  const [sx0, sy0, sx1, sy1] = cv.toScreen(1, [50, 300, 150, 320]);
  const paRect = pa.getBoundingClientRect();
  cv.onHover({clientX: paRect.left + (sx0 + sx1) / 2, clientY: paRect.top + (sy0 + sy1) / 2});
  assert.ok(cv.ghost);
  assert.equal(cv.ghost.pi, 0);
  // Ghost y in before-world should align with before item center (210), not after item center (310)
  assert.ok(Math.abs(cv.ghost.w[1] - 210) < 1e-6);
  // Tooltip tx must never clamp below 6 on narrow stages
  const match = /translate\(([-\d.]+)px,/.exec(tip.style.transform || '');
  assert.ok(match && Number(match[1]) >= 6);
});

test('fullscreenchange only refits the viewer that toggled fullscreen', () => {
  const {Compare, document} = loadCompare();
  const a = makeHost();
  const b = makeHost();
  const view = {
    w: 800, hb: 800, ha: 800, ib: [], ia: [], link: [], ch: [], spots: [],
    src: ['data:image/png;base64,AA==', 'data:image/png;base64,BB=='],
  };
  const cvA = new Compare(a.host, view);
  const cvB = new Compare(b.host, view);
  cvB.zoomBy(2);
  const bScaleBefore = cvB.t.s;

  document.fullscreenElement = a.host;
  document.dispatch('fullscreenchange', {});
  assert.equal(cvB.t.s, bScaleBefore);
});
