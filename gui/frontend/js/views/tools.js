/* Tools — files, workspace, environment report, raw command API. */
import { api, h, esc, fmt, toast, modal, go, setDock, ensureTerminal } from '../app.js';
import { on } from '../app.js';

function platformName(sys) {
  const s = (sys?.platform?.system || '').toLowerCase();
  if (s.includes('win')) return 'Windows';
  if (s.includes('darwin') || s.includes('mac')) return 'macOS';
  if (s) return 'Linux';
  return 'platform ?';
}

export async function renderTools() {
  const [sys, rep, cases, runs] = await Promise.all([
    api.get('/api/system/status').catch(() => null),
    api.get('/api/tools/status').catch(() => null),
    api.get('/api/cases').catch(() => []),
    api.get('/api/runs?limit=20').catch(() => []),
  ]);

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">power tools</div>
      <h1>Tools</h1>
      <p>Everything is a file on disk. Here you can see where, open the environment report,
      inspect any run id, and run any OpenFOAM utility by name.</p>
    </div>

    <div class="why"><b>Nothing is hidden:</b> the GUI is a thin layer over folders in <code class="mono">gui/workspace</code>.
      You can delete the GUI tomorrow and your cases still run with plain OpenFOAM.</div>

    <div class="grid g3" style="margin-bottom:16px">
      <div class="card tight"><b>Workspace</b><div class="mono small" style="word-break:break-all;margin-top:6px">${esc(sys?.workspace || '')}</div></div>
      <div class="card tight"><b>OpenFOAM</b><div class="mono small" style="word-break:break-all;margin-top:6px">${esc(sys?.openfoam?.env?.FOAM_APPBIN || 'not installed')}</div>
        <div class="small muted">version ${esc(sys?.openfoam?.version || '—')} · ${sys?.openfoam?.installed ? 'ready' : 'not built'}</div></div>
      <div class="card tight"><b>Machine</b><div class="small" style="margin-top:6px">${sys?.cores || '?'} cores · python ${esc(sys?.python?.version || '—')}</div>
        <div class="small muted">${esc(rep?.distro?.name || '')}</div></div>
    </div>

    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
        <h2 style="margin:0">This machine</h2>
        <span class="spacer"></span>
        <span class="chip" id="plat-chip">${esc(platformName(sys))}</span>
        <button class="btn tiny" id="btn-diagnose">diagnose</button>
      </div>
      <p class="sub">OpenFOAM itself is Linux/macOS software. On Windows the GUI still runs:
      the solver needs WSL2 or a Linux container, and this card tells you exactly what was
      found instead of failing with a stack trace.</p>
      <div id="diag-wrap" class="grid g3" style="gap:8px"></div>
      <pre class="log" id="diag-log" style="min-height:60px;margin-top:10px">$ press diagnose for the full report</pre>
    </div>

    <div class="grid g2" style="margin-bottom:16px">
      <div class="card">
        <h2>Run any OpenFOAM utility</h2>
        <p class="sub">For the commands the buttons do not cover (foamCalc, postProcess -func, foamDictionary…).</p>
        <div class="inline">
          <div class="field" style="flex:1"><label>Case</label>
            <select id="ucase">${cases.map((c) => `<option>${esc(c.name)}</option>`).join('')}</select></div>
          <div class="field" style="flex:1"><label>Utility</label>
            <input id="uapp" value="checkMesh" placeholder="checkMesh"></div>
        </div>
        <div class="field"><label>Arguments</label><input id="uargs" placeholder="-latestTime -allFields"></div>
        <div class="btn-row">
          <button class="btn primary" id="btn-util">Run</button>
          <button class="btn ghost" id="btn-postproc">postProcess -func 'residuals'</button>
        </div>
        <pre class="log" id="ulog" style="min-height:150px;margin-top:10px">$ output appears here</pre>
      </div>

      <div class="card">
        <h2>Raw command</h2>
        <p class="sub">Runs in the workspace with the OpenFOAM environment loaded — exactly like your shell.</p>
        <div class="field"><label>Command</label><input id="raw" value="ls -la"></div>
        <button class="btn primary" id="btn-raw">Execute</button>
        <pre class="log" id="rawlog" style="min-height:150px;margin-top:10px">$ output appears here</pre>
        <div class="small muted" style="margin-top:8px">For interactive work use the terminal at the bottom of the window (Ctrl+\` toggles it).</div>
      </div>
    </div>

    <div class="split">
      <div class="card">
        <h2>Environment report</h2>
        <p class="sub">What the GUI measured, verbatim.</p>
        <pre class="log" style="height:auto;max-height:360px;min-height:200px">${esc(JSON.stringify(rep, null, 2)).slice(0, 12000)}</pre>
      </div>
      <div class="card">
        <h2>Runs & logs</h2>
        <p class="sub">Open any log by id, or continue a run in the terminal.</p>
        <table class="tbl"><thead><tr><th>when</th><th>title</th><th>status</th><th>log</th></tr></thead>
          <tbody>${runs.map((r) => `<tr>
            <td class="small muted">${fmt.time(r.created)}</td>
            <td class="small">${esc(r.title)}</td>
            <td><span class="chip ${r.status === 'done' ? 'ok' : r.status === 'failed' ? 'miss' : ''}">${esc(r.status)}</span></td>
            <td><button class="btn tiny" data-id="${esc(r.id)}">view</button></td></tr>`).join('')}</tbody></table>
        <div class="btn-row" style="margin-top:10px">
          <button class="btn tiny" id="btn-term">open terminal here</button>
          <button class="btn tiny ghost" id="btn-reprobe">re-probe environment</button>
        </div>
      </div>
    </div>
  </div>`);

  const stream = (job, el) => {
    el.innerHTML = `$ ${job.cmd}\n`;
    const off = on('joblog', (p) => {
      if (p.jobId !== job.id) return;
      el.innerHTML += `${esc(p.line)}\n`; el.scrollTop = el.scrollHeight;
    });
    on('job', (j) => { if (j.id === job.id && j.event === 'exit') { off(); el.innerHTML += `→ ${j.status}\n`; } });
  };

  // ---- platform / diagnose ------------------------------------------------
  const diagLog = view.querySelector('#diag-log');
  const say = (t) => { diagLog.textContent += `\n${t}`; diagLog.scrollTop = diagLog.scrollHeight; };
  async function diagnose() {
    view.querySelector('#diag-wrap').innerHTML = '<div class="empty"><span class="spin"></span> probing…</div>';
    try {
      const d = await api.get('/api/system/diagnose');
      const cards = [
        ['Python', d.python?.version, d.python?.executable],
        ['Platform', d.platform?.system, `${d.platform?.machine || ''} · ${d.platform?.release || ''}`],
        ['OpenFOAM', d.openfoam?.installed ? `v${d.openfoam.version || '?'}` : 'not installed',
          d.openfoam?.WM_PROJECT_DIR || d.openfoam?.hint || ''],
        ['Window toolkit', d.window?.available ? d.window.kind : 'browser fallback',
          d.window?.hint || ''],
        ['Workspace', d.workspace?.writable ? 'writable' : 'read-only', d.workspace?.path],
        ['Disk free', `${d.disk?.freeGb ?? '?'} GB`, d.disk?.root],
      ];
      view.querySelector('#diag-wrap').innerHTML = cards.map(([k, v, note]) => `
        <div class="card tight"><div class="small muted">${esc(k)}</div>
          <b>${esc(v ?? '—')}</b><div class="small muted mono" style="word-break:break-all">${esc(note || '')}</div></div>`).join('');
      diagLog.textContent = JSON.stringify(d, null, 2);
      if (d.hints?.length) d.hints.forEach((hint) => say(`hint: ${hint}`));
    } catch (e) {
      diagLog.textContent = `diagnose failed: ${e.message}`;
    }
  }
  view.querySelector('#btn-diagnose').onclick = diagnose;

  view.querySelector('#btn-util').onclick = async () => {
    const caseName = view.querySelector('#ucase').value;
    const app = view.querySelector('#uapp').value.trim();
    const args = view.querySelector('#uargs').value.trim();
    if (!caseName) return toast('Create a case first', 'bad');
    try {
      const job = await api.post(`/api/case/${encodeURIComponent(caseName)}/utility`,
        { app, args: args ? args.split(/\s+/) : [] });
      setDock(true);
      stream(job, view.querySelector('#ulog'));
      toast(`${app} started (see console)`, 'good');
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-postproc').onclick = () => {
    view.querySelector('#uapp').value = 'postProcess';
    view.querySelector('#uargs').value = "-func 'residuals'";
    view.querySelector('#btn-util').click();
  };
  view.querySelector('#btn-raw').onclick = async () => {
    const cmd = view.querySelector('#raw').value.trim();
    if (!cmd) return;
    try {
      const job = await api.post('/api/system/exec', { cmd });
      stream(job, view.querySelector('#rawlog'));
      setDock(true);
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelectorAll('[data-id]').forEach((b) => b.onclick = async () => {
    const r = await api.get(`/api/run/${b.dataset.id}`).catch(() => null);
    if (!r) return toast('Not found', 'bad');
    modal(`Log · ${r.title}`, h(`<pre class="log" style="height:60vh">${esc((r.log || []).join('\n'))}</pre>`));
  });
  view.querySelector('#btn-term').onclick = async () => { setDock(true); await ensureTerminal(); document.getElementById('term-line')?.focus(); };
  view.querySelector('#btn-reprobe').onclick = async () => {
    try { await api.post('/api/system/probe'); toast('Environment re-probed', 'good'); go('tools'); }
    catch (e) { toast(e.message, 'bad'); }
  };
  return view;
}
