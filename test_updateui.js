// Characterization test for updateUI() (static/seabattle.js): every DOM write and call it makes
// for a set of game states is recorded and compared with test_updateui.snapshot.json.
// Refactor updateUI freely, but the recorded writes must stay identical.
// Run: node test_updateui.js        Refresh the snapshot on purpose: UPDATE_SNAPSHOT=1 node test_updateui.js
const fs = require('fs');
const vm = require('vm');
const assert = require('assert');

const scripts = [...fs.readFileSync('static/index.html', 'utf8')
  .matchAll(/<script[^>]*\ssrc="\/static\/([^"?]+)/g)].map(m => m[1]);

let log = [];
const show = v => (typeof v === 'function' ? '[fn]' : typeof v === 'string' ? JSON.stringify(v) : String(v));
function rec(path, store) {
  store = store || {};
  const fn = function () {};
  return new Proxy(fn, {
    get(t, p) {
      if (p === Symbol.toPrimitive) return () => '';
      if (p === 'then') return undefined;
      if (p === 'length') return 0;
      if (typeof p === 'symbol') return undefined;
      if (p in store) return store[p];
      return rec(path + '.' + p);
    },
    set(t, p, v) { store[p] = v; log.push(path + '.' + String(p) + ' = ' + show(v)); return true; },
    apply(t, self, args) { log.push(path + '(' + args.map(show).join(', ') + ')'); return rec(path + '()'); },
  });
}
const elements = new Map();
const doc = {
  getElementById(id) { if (!elements.has(id)) elements.set(id, rec('#' + id)); return elements.get(id); },
  createElement(tag) { return rec('<' + tag + '>'); },
  querySelector() { return null; }, querySelectorAll() { return []; },
  documentElement: rec('html'), body: rec('body'), activeElement: null, title: '',
  addEventListener() {},
};
Object.defineProperty(doc, 'title', { get() { return ''; }, set(v) { log.push('document.title = ' + show(v)); } });
const docProxy = new Proxy(doc, { get(t, p) { return p in t ? t[p] : (typeof p === 'symbol' ? undefined : rec('document.' + p)); } });
const storage = { getItem: () => null, setItem() {}, removeItem(k) { log.push('localStorage.removeItem(' + show(k) + ')'); } };
const win = { addEventListener() {}, location: { origin: 'http://localhost', hash: '', search: '' },
  localStorage: storage, matchMedia: () => ({ matches: false, addEventListener() {} }) };
const context = {
  window: win, document: docProxy, localStorage: storage, sessionStorage: storage, location: win.location,
  navigator: { language: 'ru', userAgent: 'node', clipboard: { writeText: async () => {} } }, console,
  setTimeout() { return 1; }, clearTimeout() {}, setInterval() { return 1; }, clearInterval() {},
  fetch: async () => ({ json: async () => ({}) }), AbortController, URL, Promise, Date, Math, JSON,
  requestAnimationFrame() { return 0; }, cancelAnimationFrame() {}, Image: function () {},
  Audio: function () { return rec('Audio'); }, MutationObserver: function () { return rec('MO'); },
  ResizeObserver: function () { return rec('RO'); },
};
context.self = context.globalThis = win;
vm.createContext(context);
for (const f of scripts) vm.runInContext(fs.readFileSync('static/' + f, 'utf8'), context, { filename: f });

const board = Array.from({ length: 100 }, (_, i) => (i % 7 === 0 ? 1 : 0));
const base = { code: 'ABCD', phase: 'playing', solo: true, pnum: 1, my_turn: true, own: board, opp: board,
  own_ships: [], strip: false, ready: {}, messages: [], all_sunk: false, my_all_sunk: false,
  my_roll: null, opp_roll: null };
const cases = {
  'playing, my turn, solo': {},
  'playing, my turn, friend': { solo: false },
  'playing, opponent turn, solo': { my_turn: false },
  'playing, opponent turn, friend': { solo: false, my_turn: false },
  'placing, solo': { phase: 'placing' },
  'placing, friend, not confirmed, host': { phase: 'placing1', solo: false },
  'placing, friend, confirmed, host': { phase: 'placing1', solo: false, ready: { 1: true } },
  'placing, friend, confirmed, guest': { phase: 'placing2', solo: false, pnum: 2, ready: { 2: true } },
  'placing, strip, stake missing': { phase: 'placing', strip: true, strip_stake: false },
  'placing, strip, stake ready': { phase: 'placing', strip: true, strip_stake: true },
  'roll phase': { phase: 'roll', my_roll: 3, opp_roll: null },
  'roll decided, not acknowledged': { phase: 'playing', my_roll: 5, opp_roll: 2 },
  'game over, won': { phase: 'finished', all_sunk: true },
  'game over, lost': { phase: 'finished', my_all_sunk: true },
  'game over, strip, waiting for photo': { phase: 'finished', all_sunk: true, strip: true, opp_stake: false, strip_photo: null },
};
const result = {};
for (const [name, patch] of Object.entries(cases)) {
  log = []; elements.clear();
  context.__st = Object.assign({}, base, patch);
  vm.runInContext("state = __st; gameCode = __st.code; rematchPending = false; _stripPhotoWaitTimer = null; for (const k of Object.keys(_rollAckShown)) delete _rollAckShown[k]; if (typeof _elementCache !== 'undefined') _elementCache.clear(); updateUI();", context);
  const lines = log.filter(l => !l.startsWith('<') && !l.startsWith('#ownBoard') && !l.startsWith('#oppBoard'));
  result[name] = { hash: require('crypto').createHash('sha256').update(log.join('\n')).digest('hex').slice(0, 16),
    writes: log.length, lines };
}
const file = 'test_updateui.snapshot.json';
if (process.env.UPDATE_SNAPSHOT === '1' || !fs.existsSync(file)) {
  fs.writeFileSync(file, JSON.stringify(result, null, 1) + '\n');
  console.log('snapshot written: ' + file + ' (' + Object.keys(result).length + ' cases)');
} else {
  const expected = JSON.parse(fs.readFileSync(file, 'utf8'));
  assert.deepStrictEqual(Object.keys(result), Object.keys(expected));
  for (const name of Object.keys(expected)) assert.deepStrictEqual(result[name], expected[name], 'updateUI output changed for: ' + name);
  const total = Object.values(result).reduce((n, a) => n + a.writes, 0);
  console.log('updateUI output matches snapshot: passed (' + total + ' recorded writes)');
}
