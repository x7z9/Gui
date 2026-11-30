/* ==========================================================================
   FoamFlow Studio — app shell
   Router · API client · live websocket bus · terminal dock · toasts · modal
   Views live in js/views/*.js and are plain ES modules.
   ========================================================================== */
import { renderHome } from './views/home.js';
import { renderInstall } from './views/install.js';
import { renderPre } from './views/pre.js';
import { renderSolver } from './views/solver.js';
import { renderPost } from './views/post.js';
import { renderAuto } from './views/auto.js';
import { renderMl } from './views/ml.js';
import { renderLearn } from './views/learn.js';
import { renderTools } from './views/tools.js';

// ---------------------------------------------------------------- session token
// The desktop shell and `--token` server mode hand out a shared secret through
// <meta name="foamflow-token">.  When present every request carries it, so a
// hostile page on the same machine cannot drive the API.
const SESSION_TOKEN = document.querySelector('meta[name="foamflow-token"]')?.content || '';

function withToken(path) {
  if (!SESSION_TOKEN) return path;
  const sep = path.includes('?') ? '&' : '?';
  return `${path}${sep}token=${encodeURIComponent(SESSION_TOKEN)}`;
}

// ---------------------------------------------------------------- api client
export const api = {
  async call(path, { method = 'GET', body = null } = {}) {
    const headers = {};
    if (body) headers['Content-Type'] = 'application/json';
    if (SESSION_TOKEN) headers['X-FoamFlow-Token'] = SESSION_TOKEN;
    const res = await fetch(path, {
      method,
      headers,
      body: body ? JSON.stringify(body) : null,
    });
    let json;
    try { json = await res.json(); } catch { json = { ok: false, error: `HTTP ${res.status}` }; }
    if (!json.ok) throw new Error(json.error || `HTTP ${res.status}`);
    return json.data;
  },
  get: (p) => api.call(p),
  post: (p, body = {}) => api.call(p, { method: 'POST', body }),
  del: (p) => api.call(p, { method: 'DELETE' }),
};

// ---------------------------------------------------------------- tiny DOM kit
export function h(html) {
  const t = document.createElement('template');
  t.innerHTML = html.trim();
  return t.content.firstElementChild;
}
export function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
export const fmt = {
  num(v, d = 3) {
    if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
    const n = Number(v);
    if (Math.abs(n) >= 1e5 || (Math.abs(n) < 1e-3 && n !== 0)) return n.toExponential(2);
    const fixed = n.toFixed(d);
    // trim trailing zeros only *after* a decimal point: 1080 cells is not 108
    return (fixed.includes('.') ? fixed.replace(/0+$/, '').replace(/\.$/, '') : fixed) || '0';
  },
  sci(v) {
    if (v === null || v === undefined || v === '' || Number.isNaN(Number(v))) return '—';
    return Number(v).toExponential(2);
  },
  bytes(n) {
    if (!n) return '0 B';
    const u = ['B', 'KB', 'MB', 'GB'];
    let i = 0; while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
    return `${n.toFixed(n < 10 && i > 0 ? 1 : 0)} ${u[i]}`;
  },
  time(ts) {
    if (!ts) return '—';
    const d = new Date(ts * (ts < 1e12 ? 1000 : 1));
    return d.toLocaleString(undefined, { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
  },
  dur(s) {
    if (s === null || s === undefined) return '—';
    const x = Math.round(s);
    if (x < 60) return `${x}s`;
    if (x < 3600) return `${Math.floor(x / 60)}m ${x % 60}s`;
    return `${Math.floor(x / 3600)}h ${Math.floor((x % 3600) / 60)}m`;
  },
};

// ---------------------------------------------------------------- toasts
export function toast(msg, kind = '') {
  const el = h(`<div class="toast ${kind}">${esc(msg)}</div>`);
  document.getElementById('toasts').appendChild(el);
  setTimeout(() => el.remove(), kind === 'bad' ? 8000 : 4500);
}

export function modal(title, bodyEl) {
  const m = document.getElementById('modal');
  document.getElementById('modal-title').textContent = title;
  const body = document.getElementById('modal-body');
  body.innerHTML = '';
  body.appendChild(typeof bodyEl === 'string' ? h(`<div>${bodyEl}</div>`) : bodyEl);
  m.hidden = false;
}
document.getElementById('modal-close').onclick = () => (document.getElementById('modal').hidden = true);
document.getElementById('modal').addEventListener('click', (e) => {
  if (e.target.id === 'modal') e.currentTarget.hidden = true;
});

// ---------------------------------------------------------------- state + bus
export const state = {
  system: null,
  jobs: new Map(),
  activeJobId: null,
  caseName: localStorage.getItem('ff.case') || null,
  terms: new Map(),
  activeTerm: null,
  metrics: new Map(),      // jobId → array of {time, residuals, ...}
  logs: new Map(),         // jobId → array of lines
  listeners: new Set(),
  viewGen: 0,             // bumped on every navigation; listeners belong to a generation
};

/**
 * Subscribe to a bus event. Returns an unsubscribe function — always call it when
 * the view that subscribed is replaced, otherwise a stale handler keeps firing.
 * (Handlers are also dropped automatically when their DOM node is detached, below.)
 */
export function on(evt, fn) {
  const entry = { evt, fn, gen: state.viewGen };
  state.listeners.add(entry);
  return () => state.listeners.delete(entry);
}

/**
 * Forget every listener registered by a page that is no longer on screen.  Views
 * subscribe freely (``on('joblog', …)``); without this they would pile up on each
 * navigation and keep writing into detached elements.
 */
export function pruneListeners() {
  for (const l of [...state.listeners]) {
    if (l.gen !== state.viewGen) state.listeners.delete(l);
  }
}

/** The page that is on screen right now (for reload / deep-link restore). */
export function currentView() {
  return (location.hash || '#home').slice(1).split('/')[0] || 'home';
}

/** Remember which case and run a page was showing (used by reload / deep links). */
export function remember(what, value) {
  try { localStorage.setItem(`ff.${what}`, String(value || '')); } catch { /* private mode */ }
}

export function recall(what) {
  try { return localStorage.getItem(`ff.${what}`) || null; } catch { return null; }
}

/** Start a fresh page generation (called by the router and by tests). */
export function newView() {
  state.viewGen += 1;
  pruneListeners();
}
export function emit(evt, data) {
  for (const l of [...state.listeners]) {
    if (l.gen !== state.viewGen) { state.listeners.delete(l); continue; }
    if (l.evt === evt || l.evt === '*') { try { l.fn(data); } catch (e) { console.error(e); } }
  }
}

export function setCase(name) {
  state.caseName = name;
  if (name) localStorage.setItem('ff.case', name); else localStorage.removeItem('ff.case');
  emit('case', name);
  updatePills();
}

// ---------------------------------------------------------------- websocket
let ws = null;
function connectWS() {
  const proto = location.protocol === 'https:' ? 'wss' : 'ws';
  const tok = SESSION_TOKEN ? `?token=${encodeURIComponent(SESSION_TOKEN)}` : '';
  ws = new WebSocket(`${proto}://${location.host}/ws${tok}`);
  ws.onmessage = (ev) => {
    let msg; try { msg = JSON.parse(ev.data); } catch { return; }
    handle(msg.kind, msg.payload);
  };
  ws.onclose = () => setTimeout(connectWS, 1500);
  ws.onerror = () => ws.close();
}

/** Route one websocket message.  Exported so tests can drive it without a socket. */
export function handle(kind, p) {
  if (kind === 'hello') {
    (p.jobs || []).forEach((j) => state.jobs.set(j.id, j));
    return;
  }
  if (kind === 'job') {
    state.jobs.set(p.id, { ...(state.jobs.get(p.id) || {}), ...p });
    if (p.event === 'started') {
      state.activeJobId = p.id;
      if (p.meta?.case) setCase(p.meta.case);
      if (p.kind === 'solve' && p.meta?.case) localStorage.setItem('ff.lastJob', p.id);
    }
    if (p.event === 'exit') {
      if (state.activeJobId === p.id) state.activeJobId = null;
      if (p.status === 'failed') toast(`${p.title}: ${p.error || 'failed'}`, 'bad');
      else if (p.status === 'done' && p.kind === 'solve') toast(`${p.title} finished`, 'good');
      window.dispatchEvent(new CustomEvent('ff:job-exit', { detail: p }));
    }
    emit('job', p);
    updatePills();
    return;
  }
  if (kind === 'joblog') {
    const arr = state.logs.get(p.jobId) || [];
    arr.push(p.line);
    if (arr.length > 3000) arr.splice(0, arr.length - 3000);
    state.logs.set(p.jobId, arr);
    emit('joblog', p);
    return;
  }
  if (kind === 'metrics') {
    const arr = state.metrics.get(p.jobId) || [];
    arr.push(p);
    if (arr.length > 4000) arr.splice(0, arr.length - 4000);
    state.metrics.set(p.jobId, arr);
    emit('metrics', p);
    return;
  }
  if (kind === 'term') {
    let t = state.terms.get(p.terminalId);
    if (!t) {
      // The shell prints its prompt as soon as the pty exists -- that can be
      // before the POST /api/term response has been processed and the tab
      // registered. Keep the bytes; enrollTerminals() attaches them later.
      if (p.data) pendingTerm.set(p.terminalId, (pendingTerm.get(p.terminalId) || '') + p.data);
      return;
    }
    if (p.closed) { t.alive = false; renderDockTabs(); }
    if (p.data) {
      t.buffer = (t.buffer || '') + p.data;
      if (t.buffer.length > 200000) t.buffer = t.buffer.slice(-200000);
      if (state.activeTerm === p.terminalId) appendTerm(p.data);
    }
  }
}

// ---------------------------------------------------------------- terminal dock
const termEl = document.getElementById('term');
const pendingTerm = new Map();       // terminalId -> output that arrived before the tab existed

/** Register shell output buffered before its tab was known. */
export function enrollTerminals() {
  if (!pendingTerm.size) return;
  for (const tid of [...pendingTerm.keys()]) {
    const t = state.terms.get(tid);
    if (!t) continue;                 // a shell we never asked for: leave it buffered
    const data = pendingTerm.get(tid) || '';
    pendingTerm.delete(tid);
    t.buffer = (t.buffer || '') + data;
    if (state.activeTerm === tid) appendTerm(data);
  }
}
export function setDock(open) {
  const dock = document.getElementById('dock');
  dock.dataset.collapsed = open ? 'false' : 'true';
  document.body.dataset.dock = open ? 'open' : 'closed';
  document.getElementById('dock-toggle').textContent = open ? '▾' : '▸';
  try {
    localStorage.setItem('ff.dock', open ? 'open' : 'closed');
    localStorage.setItem('ff.dockSeen', '1');
  } catch { /* private mode */ }
}

const TERM_BACKLOG = 500;      // lines kept in the dock (a pty can emit thousands)

/** Drop the oldest lines once the terminal buffer grows past TERM_BACKLOG. */
export function trimTerminal(el, limit = TERM_BACKLOG) {
  if (!el) return;
  const lines = el.textContent.split('\n');
  if (lines.length > limit * 2) {          // trim in batches, not on every keystroke
    el.textContent = lines.slice(-limit).join('\n');
    el.scrollTop = el.scrollHeight;
  }
}

export function appendTerm(text) {
  if (!termEl) return;
  const atBottom = termEl.scrollTop + termEl.clientHeight >= termEl.scrollHeight - 30;
  termState.raw = (termState.raw + String(text)).slice(-MAX_TERM_CHARS);
  termEl.textContent = tidyTerminal(stripAnsi(termState.raw), TERM_BACKLOG);
  if (atBottom) termEl.scrollTop = termEl.scrollHeight;
}

const termState = { raw: '' };
export const MAX_TERM_CHARS = 200_000;   // pty output can be unbounded

/** Reset the dock (new shell / cleared screen). */
export function resetTerminal() {
  termState.raw = '';
  if (termEl) termEl.textContent = '';
}

/** Replay a whole buffer (switching tabs) through the same renderer. */
export function replayTerminal(buffer) {
  termState.raw = String(buffer || '').slice(-MAX_TERM_CHARS);
  if (termEl) {
    termEl.textContent = tidyTerminal(stripAnsi(termState.raw), TERM_BACKLOG);
    termEl.scrollTop = termEl.scrollHeight;
  }
}

const ANSI_OSC = /\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)/g;   // window titles etc.
const ANSI_CSI_KEEP = /\x1b\[[0-9;?]*K/g;                    // erase-line only
const ANSI_CSI = /\x1b\[[0-9;?]*[ -\/]*[@-~]/g;            // colours, cursor moves
const ANSI_OTHER = /\x1b[@-_]/g;                            // single-char escapes
const CONTROL = /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g;         // bells, backspaces

/**
 * Strip terminal control codes; a browser terminal shows text, not escapes.
 * Erase sequences (ESC[K, ESC[2J — bash's readline and progress bars emit them)
 * are kept as a private marker so the renderer can honour them instead of
 * leaving half-erased garbage on screen.
 */
export const ERASE = '\uE000';        // private-use char: never in real output

export function stripAnsi(raw) {
  return String(raw ?? '')
    .replace(ANSI_OSC, '')
    .replace(ANSI_CSI_KEEP, ERASE)
    .replace(ANSI_CSI, '')
    .replace(ANSI_OTHER, '')
    .replace(/\r(?!\n)/g, ERASE)      // carriage return: rewrite this line
    .replace(CONTROL, '');
}

/**
 * Render stripped terminal text into a fixed number of lines, applying the
 * erase markers (CR = rewrite line, ESC[K = clear rest of line).
 */
export function tidyTerminal(text, maxLines = TERM_BACKLOG) {
  const lines = [];
  let i = 0;
  const parts = String(text).split('\n');
  for (let raw of parts) {
    let line = '';
    for (const ch of raw) {
      if (ch === ERASE) line = '';            // CR or clear-to-end: start the line over
      else line += ch;
    }
    if (line.trim() || lines.length) lines.push(line);
  }
  while (lines.length && !lines[lines.length - 1].trim()) lines.pop();
  return lines.slice(-maxLines).join('\n');
}


export async function ensureTerminal(cwd) {
  if (state.activeTerm && state.terms.get(state.activeTerm)?.alive) return state.activeTerm;
  const data = await api.post('/api/term', { cwd: cwd || null, title: cwd ? cwd.split('/').pop() : 'shell' });
  state.terms.set(data.id, { ...data, buffer: '' });
  state.activeTerm = data.id;
  resetTerminal();
  enrollTerminals();
  renderDockTabs();
  return data.id;
}

function renderDockTabs() {
  const wrap = document.getElementById('dock-tabs');
  wrap.innerHTML = '';
  for (const [id, t] of state.terms) {
    const b = h(`<button class="dock-tab ${id === state.activeTerm ? 'active' : ''}">${esc(t.title || 'shell')}${t.alive === false ? ' ·closed' : ''}</button>`);
    b.onclick = async () => {
      state.activeTerm = id;
      replayTerminal(t.buffer || '');
      if (!t.buffer) {
        api.get(`/api/term/${id}/buffer`)
          .then((d) => { if (d && d.buffer) { t.buffer = d.buffer; replayTerminal(t.buffer); } })
          .catch(() => {});
      }
      renderDockTabs();
      document.getElementById('term-line').focus();
    };
    wrap.appendChild(b);
  }
}

document.getElementById('dock-toggle').onclick = () => {
  setDock(document.getElementById('dock').dataset.collapsed === 'true');
};
document.getElementById('dock-new').onclick = async () => {
  // a new tab must render the *new* shell's buffer, not the old one's
  resetTerminal();
  setDock(true);
  const data = await api.post('/api/term', { title: 'shell' });
  state.terms.set(data.id, { ...data, buffer: '' });
  state.activeTerm = data.id;
  enrollTerminals();
  renderDockTabs();
  document.getElementById('term-line').focus();
};
document.getElementById('dock-clear').onclick = () => {
  resetTerminal();                     // clears both the screen and the replay buffer
  const t = state.terms.get(state.activeTerm); if (t) t.buffer = '';
};
document.getElementById('dock-ctrlc').onclick = () => {
  if (state.activeTerm) api.post(`/api/term/${state.activeTerm}/interrupt`).catch(() => {});
};

document.getElementById('term-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const input = document.getElementById('term-line');
  const line = input.value;
  input.value = '';
  if (!state.activeTerm) await ensureTerminal();
  if (!line.trim()) return;
  const termId = state.activeTerm;
  appendTerm(`$ ${line}\n`);
  const t = state.terms.get(termId);
  if (t) t.buffer = (t.buffer || '') + `$ ${line}\n`;
  api.post(`/api/term/${termId}/input`, { data: line + '\n' }).catch((err) => toast(err.message, 'bad'));
});

// keyboard: ctrl+` toggles dock, ctrl+l focuses the command line
window.addEventListener('keydown', (e) => {
  if (e.ctrlKey && e.key === '`') { e.preventDefault(); document.getElementById('dock-toggle').click(); }
  if (e.ctrlKey && e.key === 'l') { e.preventDefault(); document.getElementById('term-line').focus(); }
});

// ---------------------------------------------------------------- mini chart lib
/* Line chart on a canvas: log or linear Y, multiple series, live updates. */
export function lineChart(canvas, { series = {}, yLog = false, height = 200 } = {}) {
  const dpr = window.devicePixelRatio || 1;
  const ctx = canvas.getContext('2d');
  const W = canvas.clientWidth || 600;
  const H = height;
  canvas.width = W * dpr; canvas.height = H * dpr;
  canvas.style.height = `${H}px`;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

  const cols = ['#2f80ed', '#27ae60', '#e2b93b', '#eb5757', '#9b51e0', '#56ccf2', '#f2994a'];
  const dark = document.documentElement.dataset.theme === 'dark';
  const ink = dark ? '#a8bacd' : '#4a5b6e';
  const grid = dark ? '#22334a' : '#e6edf5';

  const entries = Object.entries(series).filter(([, v]) => v && v.length);
  if (!entries.length) {
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = ink; ctx.font = '12px system-ui';
    ctx.fillText('no data yet — start a run', 12, H / 2);
    return;
  }
  const n = Math.max(...entries.map(([, v]) => v.length));
  let lo = Infinity, hi = -Infinity;
  for (const [, v] of entries) for (const y of v) {
    if (!Number.isFinite(y) || (yLog && y <= 0)) continue;
    const ly = yLog ? Math.log10(y) : y;
    lo = Math.min(lo, ly); hi = Math.max(hi, ly);
  }
  if (!Number.isFinite(lo)) { lo = 0; hi = 1; }
  if (hi - lo < 1e-9) { hi += 1; lo -= 1; }
  const pad = { l: 52, r: 10, t: 10, b: 22 };
  const x = (i) => pad.l + (i / Math.max(1, n - 1)) * (W - pad.l - pad.r);
  const y = (v) => H - pad.b - ((v - lo) / (hi - lo)) * (H - pad.t - pad.b);

  ctx.clearRect(0, 0, W, H);
  ctx.strokeStyle = grid; ctx.lineWidth = 1; ctx.font = '10.5px system-ui'; ctx.fillStyle = ink;
  for (let k = 0; k <= 4; k++) {
    const v = lo + (k / 4) * (hi - lo);
    const yy = y(v);
    ctx.beginPath(); ctx.moveTo(pad.l, yy); ctx.lineTo(W - pad.r, yy); ctx.stroke();
    const label = yLog ? (10 ** v).toExponential(1) : (Math.abs(v) < 1e-3 && v !== 0 ? v.toExponential(1) : v.toFixed(2));
    ctx.fillText(label, 4, yy + 3);
  }
  entries.forEach(([name, vals], si) => {
    ctx.strokeStyle = cols[si % cols.length]; ctx.lineWidth = 1.6; ctx.beginPath();
    let started = false;
    vals.forEach((v, i) => {
      if (!Number.isFinite(v) || (yLog && v <= 0)) return;
      const lv = yLog ? Math.log10(v) : v;
      const px = x(i), py = y(lv);
      if (!started) { ctx.moveTo(px, py); started = true; } else ctx.lineTo(px, py);
    });
    ctx.stroke();
    ctx.fillStyle = cols[si % cols.length];
    ctx.fillRect(pad.l + si * 86, 4, 8, 8);
    ctx.fillStyle = ink; ctx.font = '10.5px system-ui';
    ctx.fillText(name, pad.l + si * 86 + 12, 12);
  });
  return { n, lo, hi };
}

// ---------------------------------------------------------------- pills
export function updatePills() {
  const run = document.getElementById('pill-run');
  const of = document.getElementById('pill-of');
  const active = state.activeJobId ? state.jobs.get(state.activeJobId) : null;
  if (active) {
    run.className = 'pill busy';
    const pct = active.progress ? ` ${Math.round(active.progress * 100)}%` : '';
    run.textContent = `▶ ${active.title}${pct}`;
  } else {
    const running = [...state.jobs.values()].filter((j) => j.status === 'running');
    run.className = 'pill ghost';
    run.textContent = running.length ? `${running.length} running` : 'idle';
  }
  const s = state.system;
  if (!s) return;
  const ofv = s.openfoam || {};
  if (ofv.installed) {
    of.className = 'pill';
    of.textContent = `OpenFOAM ${ofv.version} ready`;
    of.title = ofv.env?.FOAM_APPBIN || '';
  } else {
    of.className = 'pill warn';
    of.textContent = 'OpenFOAM not built — demo mode';
    of.title = 'Open the Install page to build the vendored sources';
  }
}

// ---------------------------------------------------------------- router
const VIEWS = {
  home: renderHome, install: renderInstall, pre: renderPre, solver: renderSolver,
  post: renderPost, auto: renderAuto, ml: renderMl, learn: renderLearn, tools: renderTools,
};

export async function go(name, params = {}) {
  const view = VIEWS[name] || renderHome;
  document.querySelectorAll('.tab').forEach((t) => t.classList.toggle('active', t.dataset.nav === name));
  const host = document.getElementById('view');
  newView();                           // the previous page's handlers are stale now
  host.innerHTML = '<div class="empty"><span class="spin"></span> loading…</div>';
  try {
    const el = await view(params);
    host.innerHTML = '';
    host.appendChild(el);
    host.scrollTop = 0;
  } catch (err) {
    host.innerHTML = `<div class="card"><h3>Something went wrong</h3>
      <p class="sub">${esc(err.message)}</p>
      <button class="btn" onclick="location.reload()">Reload</button></div>`;
  }
  location.hash = name;
}

document.querySelectorAll('[data-nav]').forEach((b) => {
  b.addEventListener('click', () => go(b.dataset.nav));
});

// ---------------------------------------------------------------- version pill
export async function refreshVersion() {
  const pill = document.getElementById('pill-ver');
  if (!pill) return null;
  try {
    const v = await api.get('/api/version');
    state.version = v;
    pill.textContent = `v${v.version}`;
    pill.title = `FoamFlow Studio ${v.version}${v.commit && v.commit !== 'unknown' ? ' · ' + v.commit : ''}`
      + `\nOpenFOAM target ${v.openfoam_target}`
      + (v.openfoam_installed ? ` · using ${v.openfoam_found}` : ' · no OpenFOAM binaries yet')
      + '\nclick to see what is new';
    pill.onclick = () => showWhatsNew(v);
    return v;
  } catch (e) { console.error(e); return null; }
}

export async function showWhatsNew(v) {
  const body = h(`<div>
    <p class="sub">${esc(v.name)} <strong>${esc(v.version)}</strong>
      ${v.commit && v.commit !== 'unknown' ? `· ${esc(v.commit)}` : ''}</p>
    <div class="card" style="margin-top:8px">
      <h3>This machine</h3>
      <p class="sub">${esc(v.platform)} · Python ${esc(v.python)}</p>
      <p class="sub">OpenFOAM target ${esc(v.openfoam_target)} —
        ${v.openfoam_installed ? `found ${esc(v.openfoam_found)}` : 'not compiled yet (the Install page builds it, or use the demo solver)'}</p>
    </div>
    <div class="card" style="margin-top:8px"><h3>What is new in 2.0</h3>
      <ul class="sub" style="margin:6px 0 0 18px;line-height:1.8">
        <li>Installable Linux packages: <code>.deb</code>, portable tarball, AppImage folder, wheel</li>
        <li>A desktop shell with its own window, private workspace and per-launch access token</li>
        <li>Parallel runs merge themselves (<code>reconstructPar</code>) when the solver exits</li>
        <li>One-click function objects: forces, probes, field min/max, y+</li>
        <li>Security hardening: CSRF and DNS-rebinding guards, path-escape fixes</li>
        <li>Seven guided tours, including “is this real or a demo?”</li>
      </ul></div>
    <p class="sub" style="margin-top:10px">Downloads and release notes:
      <a href="${esc(v.releases)}" target="_blank" rel="noopener noreferrer">${esc(v.releases)}</a></p>
  </div>`);
  modal(`FoamFlow Studio ${v.version}`, body);
}

// theme
const savedTheme = localStorage.getItem('ff.theme');
if (savedTheme) document.documentElement.dataset.theme = savedTheme;
document.getElementById('btn-theme').onclick = () => {
  const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = next;
  localStorage.setItem('ff.theme', next);
  emit('theme', next);
};

// ---------------------------------------------------------------- boot
export async function refreshSystem(force = false) {
  try {
    state.system = await api.get(`/api/system/status${force ? '?refresh=true' : ''}`);
    updatePills();
    emit('system', state.system);
  } catch (e) { console.error(e); }
}

async function boot() {
  connectWS();
  // the terminal dock remembers whether you left it open
  try {
    // only an explicit choice by the user is restored (see setDock)
    if (localStorage.getItem('ff.dockSeen') && localStorage.getItem('ff.dock') === 'closed') {
      setDock(false);
    }
  } catch { /* private mode */ }
  await refreshSystem();
  refreshVersion();
  const start = (location.hash || '#home').slice(1).split('/')[0];
  await go(VIEWS[start] ? start : 'home');
  if (document.getElementById('dock').dataset.collapsed !== 'false') setDock(true);
  ensureTerminal().catch(() => {});
}
boot();

// keep pills fresh
setInterval(updatePills, 2000);
