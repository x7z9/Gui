#!/usr/bin/env node
/**
 * Interaction smoke test — clicks the buttons a user would click.
 *
 * `smoke_frontend.mjs` only proves the nine pages *render*. This script goes
 * further: it loads each page in jsdom against a live server, then presses the
 * buttons and checks that the server actually did something (a run started, a
 * field was rendered, a CSV was produced, a model was trained…). Console errors
 * count as failures.
 *
 *   node gui/smoke_ui.mjs                        # demo engine on :8000
 *   node gui/smoke_ui.mjs http://127.0.0.1:8001   # fake-OpenFOAM server
 *
 * It creates a case called `uitest`, exercises it, and deletes it at the end.
 */
import { createRequire } from 'module';
import fs from 'fs';
import path from 'path';
import { fileURLToPath } from 'url';

const require = createRequire(import.meta.url);
let JSDOM;
try { ({ JSDOM } = require('jsdom')); }
catch { ({ JSDOM } = require('/tmp/fedeps/node_modules/jsdom')); }

const HERE = path.dirname(fileURLToPath(import.meta.url));
const FRONTEND = path.join(HERE, 'frontend');
const BASE = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const CASE = 'uitest';
const results = [];
const consoleErrors = [];
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

function check(ok, label, detail = '') {
  results.push({ ok, label, detail });
  console.log(`${ok ? '✓' : '✗'} ${label}${ok || !detail ? '' : ' — ' + detail}`);
  return ok;
}

const nodeFetch = globalThis.fetch;
const api = async (method, p, body) => {
  const r = await nodeFetch(BASE + p, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  try { return await r.json(); } catch { return { ok: false }; }
};

// ------------------------------------------------------------------ page setup
const dom = new JSDOM(fs.readFileSync(path.join(FRONTEND, 'index.html'), 'utf8'),
  { url: BASE + '/', runScripts: 'outside-only', pretendToBeVisual: true });
const { window } = dom;
for (const k of ['window', 'document', 'HTMLElement', 'HTMLCanvasElement', 'localStorage',
                 'location', 'Event', 'CustomEvent', 'Node', 'Blob', 'URL', 'FormData']) {
  try { global[k] = k === 'window' ? window : window[k]; } catch { /* read-only */ }
}
window.fetch = global.fetch = (u, o) =>
  nodeFetch(typeof u === 'string' && u.startsWith('/') ? BASE + u : u, o);
// real websocket when `ws` is installed, otherwise a stub
const RealWS = (() => {
  try { return require('ws'); } catch { try { return require('/tmp/fedeps/node_modules/ws'); } catch { return null; } }
})();
class StubWS {
  constructor(u) { this.url = String(u); this.readyState = 1; setTimeout(() => this.onopen && this.onopen(), 5); }
  close() {} send() {} addEventListener() {}
}
class LiveWS extends (RealWS || StubWS) {
  constructor(url, protocols) {
    super(String(url).replace(/^ws:\/\/localhost/, 'ws://127.0.0.1'), protocols);
    if (!RealWS) return;
    super.addEventListener('message', (ev) => {
      const data = typeof ev.data === 'string' ? ev.data : ev.data.toString();
      if (this.onmessage) this.onmessage({ data });
    });
    super.addEventListener('open', () => { if (this.onopen) this.onopen(); });
    super.addEventListener('close', () => { if (this.onclose) this.onclose(); });
  }
}
window.WebSocket = global.WebSocket = RealWS ? LiveWS : StubWS;
// jsdom has no object URLs / download plumbing — stub just enough for the CSV buttons
window.URL.createObjectURL = window.URL.createObjectURL || (() => 'blob:stub');
window.URL.revokeObjectURL = window.URL.revokeObjectURL || (() => {});
window.HTMLCanvasElement.prototype.getContext = function () {
  const noop = () => {};
  return new Proxy({}, { get: (t, k) => (k === 'measureText' ? () => ({ width: 10 }) : (k in t ? t[k] : noop)) });
};
window.addEventListener('error', (e) => consoleErrors.push(String(e.message)));
let jsdomLoads = 0;
const app = await import(path.join(FRONTEND, 'js', 'app.js'));
const { newView } = app;
app.on('metrics', () => jsdomLoads++);

const open = async (tab) => {
  const host = window.document.getElementById('view');
  newView();                    // same lifecycle the router uses: drop stale listeners
  host.innerHTML = '';
  const mod = await import(path.join(FRONTEND, 'js', 'views', `${tab}.js`));
  const fn = mod['render' + tab[0].toUpperCase() + tab.slice(1)];
  const el = await fn();
  if (el && el.nodeType === 1) host.appendChild(el);
  await sleep(500);
  return host;
};
const $ = (sel) => { const el = H().querySelector(sel); return el || window.document.querySelector(sel); };
const click = async (sel) => {
  const el = $(sel);
  if (!el) throw new Error(`missing ${sel}`);
  el.click();
  await sleep(250);
};
const toastText = () => window.document.getElementById('toasts')?.textContent || '';

// ------------------------------------------------------------------ scenario
console.log(`UI smoke test against ${BASE}\n`);
// stop anything left over from an earlier pass before deleting the test case
for (const r of ((await api('GET', '/api/runs/active')).data || [])) {
  if (['running', 'starting'].includes(r.status)) await api('POST', `/api/run/${r.id}/stop`);
}
await sleep(1500);
await api('DELETE', `/api/cases/${CASE}`);
// every lookup is scoped to the page host, because #case/#run/#field ids repeat
// on several pages
const H = () => window.document.getElementById('view');

// 1. pre-processing: create the case and build the mesh
let host = await open('pre');
host.querySelector('#prevname').value = CASE;
host.querySelector('#btn-preview').click();
for (let i = 0; i < 20; i++) {           // the button posts, then re-renders the page
  await sleep(400);
  const c = await api('GET', `/api/cases/${CASE}`);
  if (c.ok) break;
}
const created = await api('GET', `/api/cases/${CASE}`);
check(created.ok, 'Pre-process: “Create preview case” created the case', JSON.stringify(created).slice(0, 140));

host = await open('pre');
const meshBtn = host.querySelector('[data-mesh]');
if (meshBtn) {
  meshBtn.click();
  await sleep(2500);
  const m = await api('GET', `/api/case/${CASE}/mesh`);
  check(m.ok && (m.data.built || (m.data.steps || []).some((s) => s.available)),
    'Pre-process: mesh button launched the mesher', JSON.stringify(m.data || {}).slice(0, 140));
} else {
  check(false, 'Pre-process: no mesh step button found');
}

// 2. solver: start a run from the page and watch metrics arrive
host = await open('solver');
host.querySelector('#case').value = CASE;
const demoBox = host.querySelector('#demo');
if (demoBox && !demoBox.disabled) demoBox.checked = true;   // OpenFOAM builds force real runs
host.querySelector('#btn-start').click();
await sleep(4000);
const runs1 = (await api('GET', '/api/runs?limit=3')).data || [];
const live = runs1.find((r) => (r.meta || {}).case === CASE);
check(!!live, 'Solver: “Start” launched a run', JSON.stringify(runs1[0] || {}).slice(0, 140));
if (live) {
  const met = await api('GET', `/api/run/${live.id}/metrics`);
  const rows = (met.data && (met.data.rows || met.data)) || [];
  check(rows.length > 3, `Solver: live metrics filled the charts (${rows.length} rows)`);
  const logBox = host.querySelector('#log').textContent;
  check(logBox.length > 40, 'Solver: live log panel is streaming');
  check(host.querySelector('#chart-res').width !== undefined, 'Solver: residual chart canvas present');
  host.querySelector('#btn-csv').click();
  await sleep(600);
  check(/CSV/i.test(toastText()), 'Solver: metrics CSV download triggered', toastText().slice(-120));
  host.querySelector('#btn-stop').click();
  await sleep(1200);
  check(/stop|Stop|cancel/i.test(toastText()), 'Solver: “Stop” accepted', toastText().slice(-120));
}
const jr = host.querySelector('#case');
check(jr.options.length > 0, 'Solver: case picker is populated');

// 2b. give the demo run a moment to write a field, then re-render the solver page
await sleep(2500);

// 3. post-processing: residuals, field map, dataset, report
host = await open('post');
$('#case').value = CASE;
await click('#btn-load');
await sleep(1500);
check($('#res-wrap').innerHTML.length > 200, 'Post: residual panel rendered');
await click('#btn-field');
await sleep(3000);
const fieldHtml = $('#field-wrap').innerHTML;
check(/<img/i.test(fieldHtml), 'Post: field map image rendered', fieldHtml.slice(0, 140));
const img = $('#field-wrap img');
if (img) {
  const r = await nodeFetch(BASE + img.getAttribute('src'));
  check(r.ok && /image/.test(r.headers.get('content-type') || ''), 'Post: image URL actually serves a PNG',
    `${r.status} ${r.headers.get('content-type')}`);
}
await click('#btn-timeline');
await sleep(3000);
check(/<img/i.test($('#time-wrap').innerHTML) || /frame/i.test($('#time-wrap').innerHTML),
  'Post: animation frames built');
await click('#btn-dataset');
await sleep(2000);
check(/csv|CSV|dataset|rows/i.test($('#data-out').textContent), 'Post: dataset CSV built',
  $('#data-out').textContent.slice(0, 120));
await click('#btn-report');
await sleep(3000);
const reportHtml = $('#data-out').innerHTML;
check(/report|html/i.test(reportHtml), 'Post: HTML report generated', reportHtml.slice(0, 140));
const link = $('#data-out a[href*="api/file"]');
if (link) {
  const r = await nodeFetch(BASE + link.getAttribute('href'));
  check(r.ok, 'Post: report link downloads', String(r.status));
}
await click('#btn-funcs');
await sleep(1200);
check($('#func-wrap').textContent.length > 20 &&
  !/reading postProcessing/.test($('#func-wrap').textContent),
  'Post: function objects read from postProcessing/', $('#func-wrap').textContent.slice(0, 120));
await click('#btn-forces');
await sleep(1200);
check($('#force-wrap').innerHTML.length > 20, 'Post: forces panel answered (data or “no forces”)');

// 4. ML page: train from the runs that exist
host = await open('ml');
await click('#btn-train');
await sleep(3000);
const trainOut = $('#train-out').textContent;
check(/R²|r2|MAE|rows|train|need/i.test(trainOut), 'Predict: Train model answered', trainOut.slice(0, 160));
await click('#btn-predict');
await sleep(2000);
check($('#pred-out').textContent.length > 20, 'Predict: prediction panel answered',
  $('#pred-out').textContent.slice(0, 120));

// 5. automation page: run a real script through the shell endpoint
host = await open('auto');
const scriptBtn = host.querySelector('[data-run]');
if (scriptBtn) {
  scriptBtn.click();
  await sleep(4000);
  const log = host.querySelector('#scriptlog') || host.querySelector('#piplog');
  check(log && log.textContent.length > 20, 'Automation: script runner streamed output',
    (log ? log.textContent : '').slice(0, 160));
} else {
  check(false, 'Automation: no “run” button found');
}

// 6. tools page: run a utility
host = await open('tools');
$('#ucase').value = CASE;
$('#uapp').value = 'checkMesh';
await click('#btn-util');
await sleep(3500);
check($('#ulog').textContent.length > 20, 'Tools: utility button produced output',
  $('#ulog').textContent.slice(0, 140));
await click('#btn-raw');
await sleep(2500);
check($('#rawlog').textContent.length > 5, 'Tools: raw command executed',
  $('#rawlog').textContent.slice(0, 140));

// 7. learn page: content really loaded
host = await open('learn');
check(host.innerHTML.length > 3000, 'Learn: curriculum content rendered');

// 8. terminal: type a command
const termLine = $('#term-line');
if (termLine) {
  termLine.value = 'echo UI_TERM_OK';
  $('#term-form').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
  await sleep(2000);
  check(/UI_TERM_OK|pwd|shell/i.test($('#term').textContent), 'Terminal dock: typed command ran',
    $('#term').textContent.slice(-140));
} else {
  check(false, 'Terminal dock: #term-line missing');
}

await api('DELETE', `/api/cases/${CASE}`);

// ------------------------------------------------------------------ verdict
const bad = results.filter((r) => !r.ok);
const realErrors = consoleErrors.filter((e) => !/Not implemented/.test(e));
if (realErrors.length) {
  console.log('\nconsole errors:\n  ' + realErrors.slice(0, 8).join('\n  '));
}
const failed = bad.length + (realErrors.length ? 1 : 0);
console.log(`\n${results.length - bad.length}/${results.length} UI checks passed` +
  (realErrors.length ? `, ${realErrors.length} console error(s)` : ''));
if (failed) {
  console.log('\nfailures:\n' + bad.map((b) => `  • ${b.label}: ${b.detail}`).join('\n'));
  process.exit(1);
}
console.log('every clicked button did something real');
process.exit(0);
