// Loads every local script of static/index.html, in page order, inside one vm context with a
// permissive browser stub. Catches load-order errors (e.g. a top-level statement that needs a
// variable declared by a later script) and syntax errors after files are split or moved.
// Run: node test_static_load.js
const fs = require('fs');
const vm = require('vm');
const html = fs.readFileSync('static/index.html', 'utf8');
const scripts = [...html.matchAll(/<script[^>]*\ssrc="\/static\/([^"?]+)/g)].map(m => m[1]);
if (!scripts.length) throw new Error('no local scripts found in index.html');

function stub(name) {
  const fn = function () {};
  return new Proxy(fn, {
    get(t, p) {
      if (p === Symbol.toPrimitive) return () => '';
      if (p === 'then') return undefined;
      if (p === 'length') return 0;
      if (p === 'dataset' || p === 'style' || p === 'classList') return stub(name + '.' + String(p));
      return stub(name + '.' + String(p));
    },
    set() { return true; },
    apply() { return stub(name + '()'); },
    construct() { return stub('new ' + name); },
  });
}
const storage = { getItem: () => null, setItem() {}, removeItem() {} };
const doc = stub('document');
const win = {
  addEventListener() {}, location: { origin: 'http://localhost', hash: '', search: '' },
  localStorage: storage, Telegram: undefined, matchMedia: () => ({ matches: false, addEventListener() {} }),
  setTimeout, clearTimeout, setInterval() { return 0; }, clearInterval() {},
};
const context = {
  window: win, document: doc, localStorage: storage, sessionStorage: storage,
  location: win.location, navigator: { language: 'ru', userAgent: 'node' },
  console, setTimeout, clearTimeout, setInterval() { return 0; }, clearInterval() {},
  fetch: async () => ({ json: async () => ({}) }), AbortController, URL, Promise, Date, Math, JSON,
  requestAnimationFrame: () => 0, cancelAnimationFrame() {}, Image: function () {},
  Audio: function () { return stub('Audio'); }, MutationObserver: function () { return stub('MO'); },
  ResizeObserver: function () { return stub('RO'); }, IntersectionObserver: function () { return stub('IO'); },
};
context.self = context.globalThis = win;
vm.createContext(context);
for (const file of scripts) {
  // each classic script shares one global scope, exactly like in the page
  vm.runInContext(fs.readFileSync('static/' + file, 'utf8'), context, { filename: file });
}
console.log('static scripts load in page order: passed (' + scripts.join(', ') + ')');
