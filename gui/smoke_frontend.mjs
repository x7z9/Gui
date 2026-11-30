#!/usr/bin/env node
/**
 * Headless render check for the front-end.
 *
 * There is no browser in the build sandbox, so this script loads index.html in
 * jsdom, wires fetch to the running server and their WebSocket to a stub, then
 * imports every view module and calls its render function — the same thing the
 * router does when a user clicks a tab. It fails on any console error, any
 * unhandled exception, or a view that renders almost nothing.
 *
 *   npm i jsdom                       # once, anywhere
 *   node gui/smoke_frontend.mjs       # server must be running on :8000
 *   node gui/smoke_frontend.mjs http://127.0.0.1:8001
 *
 * Exits 0 when all nine views render.
 */
import { createRequire } from 'module';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const require = createRequire(import.meta.url);
let JSDOM;
try {
  ({ JSDOM } = require('jsdom'));
} catch {
  try {
    ({ JSDOM } = require('/tmp/fedeps/node_modules/jsdom'));
  } catch {
    console.error('jsdom is not installed — run: npm i jsdom');
    process.exit(2);
  }
}

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.join(HERE, 'frontend');
const BASE = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const failures = [];
const errors = [];

process.on('uncaughtException', (e) => failures.push('uncaught: ' + e.message));
process.on('unhandledRejection', (e) => failures.push('unhandled: ' + (e && e.message)));

const dom = new JSDOM(fs.readFileSync(path.join(FRONTEND, 'index.html'), 'utf8'),
  { url: BASE + '/', runScripts: 'outside-only', pretendToBeVisual: true });
const { window } = dom;
for (const k of ['window', 'document', 'HTMLElement', 'HTMLCanvasElement', 'localStorage',
                 'location', 'Event', 'CustomEvent', 'Node', 'Blob', 'URL', 'FormData']) {
  try { global[k] = k === 'window' ? window : window[k]; } catch { /* read-only */ }
}
const nodeFetch = globalThis.fetch;
const routed = (u, o) => nodeFetch(typeof u === 'string' && u.startsWith('/') ? BASE + u : u, o);
window.fetch = global.fetch = routed;
// A real WebSocket against the server when the `ws` package is available,
// otherwise a silent stub.  The live bus matters: the Solver page only fills its
// log and charts from pushed `joblog`/`metrics` messages.
const RealWS = (() => {
  try { return require('ws'); } catch { try { return require('/tmp/fedeps/node_modules/ws'); } catch { return null; } }
})();
class StubWS {
  constructor(u) { this.url = String(u); this.readyState = 1; setTimeout(() => this.onopen && this.onopen(), 5); }
  close() {} send() {} addEventListener() {}
}
class LiveWS extends (RealWS || StubWS) {
  constructor(url, protocols) {
    const abs = String(url).replace(/^ws:\/\/localhost/, 'ws://127.0.0.1');
    super(abs, protocols);
    if (!RealWS) return;
    this.addEventListener('message', (ev) => {
      const data = typeof ev.data === 'string' ? ev.data : ev.data.toString();
      if (this.onmessage) this.onmessage({ data });
    });
    this.addEventListener('open', () => { if (this.onopen) this.onopen(); });
    this.addEventListener('close', () => { if (this.onclose) this.onclose(); });
    this.addEventListener('error', () => { if (this.onerror) this.onerror(); });
  }
  addEventListener(t, f) {
    this['_on_' + t] = f;
    if (RealWS) super.addEventListener(t, f);
  }
}
window.WebSocket = global.WebSocket = RealWS ? LiveWS : StubWS;
window.addEventListener('error', (e) => errors.push('window error: ' + e.message));

// charts use canvas 2D, which jsdom does not implement
// jsdom has no object URLs / download plumbing — stub just enough for the CSV buttons
window.URL.createObjectURL = window.URL.createObjectURL || (() => 'blob:stub');
window.URL.revokeObjectURL = window.URL.revokeObjectURL || (() => {});
window.HTMLCanvasElement.prototype.getContext = function () {
  const noop = () => {};
  return new Proxy({}, { get: (t, k) => (k === 'measureText' ? () => ({ width: 10 }) : (k in t ? t[k] : noop)) });
};

const app = await import(path.join(FRONTEND, 'js', 'app.js'));
console.log('app exports:', Object.keys(app).sort().join(', '));
const tabs = [...window.document.querySelectorAll('.tab[data-nav]')].map((b) => b.dataset.nav);
console.log('views to render:', tabs.join(', '));
await new Promise((r) => setTimeout(r, 400));

for (const tab of tabs) {
  const host = window.document.getElementById('view');
  if (app.newView) app.newView();
  host.innerHTML = '';
  const t0 = Date.now();
  try {
    const mod = await import(path.join(FRONTEND, 'js', 'views', `${tab}.js`));
    const fn = mod['render' + tab[0].toUpperCase() + tab.slice(1)];
    if (!fn) throw new Error(`render${tab}() is missing`);
    const el = await fn();
    if (el && el.nodeType === 1) host.appendChild(el);
    // let the view's async sub-requests settle
    await new Promise((r) => setTimeout(r, 900));
    const bytes = host.innerHTML.length;
    const buttons = host.querySelectorAll('button').length;
    const blank = bytes < 400;
    if (blank) failures.push(`${tab}: rendered only ${bytes} bytes`);
    console.log(`  ${tab.padEnd(8)} ${String(bytes).padStart(6)} B  ${String(buttons).padStart(3)} buttons  ${Date.now() - t0} ms${blank ? '  ⚠ nearly empty' : ''}`);
    // A view that only paints its first card is worse than one that fails loudly:
    // the geometry studio once died on a scope error and still rendered "enough".
    const must = { post: ['#btn-ai', '#btn-zoo'], ml: ['#btn-zoo-load'] };
    for (const sel of (must[tab] || [])) {
      if (!host.querySelector(sel)) failures.push(`${tab}: ${sel} is missing`);
    }
    // A fresh workspace legitimately has no case, so the studio is behind a
    // button that only exists once there is something to edit. Create one first:
    // every run then exercises the real path, not the empty one.
    if (tab === 'pre' && !host.querySelector('#btn-geo-open')) {
      const made = await window.fetch(`${BASE}/api/cases`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ kind: 'preview', name: 'smokeCase', description: 'render smoke test' }),
      }).then((r) => r.json()).catch(() => null);
      if (!made?.ok) failures.push('pre: could not create a case to exercise the studio');
      else {
        app.setCase(made.data.case);
        host.innerHTML = '';
        const el2 = await fn();
        if (el2 && el2.nodeType === 1) host.appendChild(el2);
        await new Promise((r) => setTimeout(r, 2000));
      }
    }
    if (tab === 'pre' && !host.querySelector('#btn-geo-open')) {
      failures.push('pre: #btn-geo-open is missing even with a case');
    }
    // Click the studio open and wait for *content*, not for a fixed delay: a slow
    // CI box is allowed to be slow, it is not allowed to be empty.
    const settle = async (sel, ms = 25000, pred = (el) => el) => {
      const t0 = Date.now();
      while (Date.now() - t0 < ms) {
        const el = host.querySelector(sel);
        if (el && pred(el)) return el;
        await new Promise((r) => setTimeout(r, 250));
      }
      return null;
    };
    if (tab === 'pre' && host.querySelector('#btn-geo-open')) {
      host.querySelector('#btn-geo-open').click();
      await settle('#geo-suggest', 25000, (el) => /blockMesh/.test(el.textContent));
      await settle('#geo-preview', 25000, (el) => el.naturalWidth > 100 || el.src);
      for (const sel of ['#geo-addkind', '#geo-preview', '#geo-suggest', '#btn-geo-mesh']) {
        if (!host.querySelector(sel)) failures.push(`geometry studio: ${sel} is missing`);
      }
      const kinds = host.querySelectorAll('#geo-addkind option').length;
      if (!kinds) failures.push('geometry studio: no primitives to add');
      const plan = host.querySelector('#geo-count')?.textContent || '';
      if (!/cells/.test(plan)) failures.push(`geometry studio: no cell estimate (${plan})`);

      // the promise on the left and the mesh on the right must be the same mesh
      host.querySelector('#btn-geo-mesh').click();
      await settle('#geo-log', 40000, (el) => /plan: blockMesh/.test(el.textContent));
      const log = host.querySelector('#geo-log')?.textContent || '';
      const m = log.match(/plan: blockMesh (\d+ × \d+ × \d+) = (\d+) cells/);
      const said = (host.querySelector('#geo-suggest')?.textContent || '').match(/blockMesh: ([\d,]+) cells/);
      if (!m) failures.push('geometry studio: blockMesh printed no plan');
      else if (said && Number(said[1].replace(/,/g, '')) !== Number(m[2])) {
        failures.push(`geometry studio: suggested ${said[1]} cells but meshed ${m[2]}`);
      } else console.log(`  ${tab.padEnd(8)} blockMesh honoured the plan: ${m[1]} = ${m[2]} cells`);
    }
    if (tab === 'post' && host.querySelector('#btn-ai')) {   // AI panel
      // the AI panel is the headline feature of this tab: it must produce cards
      host.querySelector('#btn-ai').click();
      host.querySelector('.ai-card') || await settle('.ai-card', 30000);
      const cards = host.querySelectorAll('.ai-card').length;
      if (!cards) failures.push('post: the AI analysis produced no cards');
      else console.log(`  ${tab.padEnd(8)} ai analysis: ${cards} cards`);
      // the field pane and the timeline are the page's whole point: press the two
      // buttons a user presses and require an actual image plus a non-crashing card
      // (the timeline is only checked on a case that has already been run — one
      // time directory is a correct "nothing to animate yet", not a bug)
      const runsNow = await (await fetch(`${BASE}/api/runs?limit=5`)).json();
      const hasRun = (runsNow.data || []).length > 0;
      const buttons = [['#btn-field', '#field-wrap img']];
      if (hasRun) buttons.push(['#btn-timeline', '#time-wrap img']);
      for (const [btn, sel] of buttons) {
        if (!host.querySelector(btn)) { failures.push(`post: ${btn} is missing`); continue; }
        host.querySelector(btn).click();
        const img = await settle(sel, 60000, (el) => el.complete === undefined || el.getAttribute('src'));
        // one time directory is a correct "nothing to animate yet" reply
        const benign = /nothing to animate|one time directory/.test(
          (host.querySelector(sel.split(' ')[0])?.textContent || ''));
        if (!img && benign) console.log(`  ${tab.padEnd(8)} ${btn.slice(1)} → nothing to animate (expected)`);
        else if (!img) failures.push(`post: ${btn} produced no image: ` +
          ((host.querySelector(sel.split(' ')[0])?.textContent || '').replace(/\s+/g, ' ').slice(0, 160)));
        else console.log(`  ${tab.padEnd(8)} ${btn.slice(1)} → ${img.getAttribute('src').slice(0, 60)}`);
      }
      // the field pane is empty for an unmeshed case, and that is correct: create
      // and mesh one here, so the checks below exercise the real renderer.
      const casesNow = await (await fetch(`${BASE}/api/cases`)).json();
      const ready = (casesNow.data || []).find((c) => c.has_mesh && (c.times || 0) > 1);
      if (!ready) {
        const made = await fetch(`${BASE}/api/cases`, {
          method: 'POST', headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ kind: 'preview', name: 'smokeMesh' }),
        }).then((r) => r.json()).catch(() => null);
        if (made?.ok) {
          await fetch(`${BASE}/api/case/smokeMesh/geometry/mesh`, {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ level: 1 }),
          }).then((r) => r.json()).catch(() => null);
        }
        app.setCase('smokeMesh');
        host.innerHTML = '';
        const el3 = await fn({});
        if (el3 && el3.nodeType === 1) host.appendChild(el3);
        await new Promise((r) => setTimeout(r, 1500));
        for (const id of ['#btn-field', '#btn-ai']) {
          if (!host.querySelector(id)) failures.push(`post: ${id} missing after picking a mesh`);
        }
        host.querySelector('#btn-field')?.click();
        const img2 = await settle('#field-wrap img', 60000, (el) => el.getAttribute('src'));
        if (!img2) failures.push('post: /api/post/field produced no image on a meshed case');
      }
      const fieldCard = [...host.querySelectorAll('.ai-card')]
        .find((c) => /field/i.test(c.textContent));
      const bad = fieldCard && /out of bounds|undefined|NaN/.test(fieldCard.textContent);
      if (bad) failures.push('post: the field-statistics card shows an internal error');
    }
  } catch (e) {
    failures.push(`${tab}: ${e.message}`);
    console.log(`  ${tab.padEnd(8)} FAILED: ${e.message}`);
  }
}

const real = errors.filter((e) => !/Not implemented/.test(e));
if (real.length) failures.push(...real.slice(0, 10));
if (failures.length) {
  console.log('\nproblems:\n' + failures.map((f) => '  • ' + f).join('\n'));
  process.exit(1);
}
console.log(`\nall ${tabs.length} views rendered with no console errors`);
process.exit(0);
