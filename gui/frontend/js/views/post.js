/* Post-process — residuals, field maps, timelines, forces, data, reports. */
import { api, h, esc, fmt, state, toast, modal, go, lineChart, on } from '../app.js';

function toCSV(rows, columns) {
  const head = columns.join(',');
  const body = rows.map((r) => columns.map((c) => JSON.stringify(r[c] ?? '')).join(',')).join('\n');
  return `${head}\n${body}\n`;
}

export async function renderPost(params = {}) {
  const [cases, runs] = await Promise.all([
    api.get('/api/cases').catch(() => []),
    api.get('/api/runs?limit=25').catch(() => []),
  ]);
  const activeCase = state.caseName && cases.find((c) => c.name === state.caseName) ? state.caseName : cases[0]?.name;
  const activeRun = params.jobId || state.activeJobId || runs.find((r) => r.kind === 'solve')?.id;

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 4</div>
      <h1>Post-process</h1>
      <p>Turn raw output into pictures and numbers: how the solution converged, what the flow looks like,
      how it changes in time, what forces act on the walls — plus a report you can send to anyone.</p>
    </div>

    <div class="why"><b>Two questions, two tools:</b> “did it converge?” → residuals. “does it look right?” → field maps.
      If the residuals are flat, do not trust the pictures yet.</div>

    <div class="card" style="margin-bottom:16px">
      <div class="inline">
        <div class="field" style="min-width:220px"><label>Case</label>
          <select id="case">${cases.map((c) => `<option ${c.name === activeCase ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}</select>
        </div>
        <div class="field" style="min-width:260px"><label>Run (for residuals)</label>
          <select id="run">${runs.filter((r) => r.kind === 'solve').map((r) => `<option value="${esc(r.id)}" ${r.id === activeRun ? 'selected' : ''}>${esc(r.title)} · ${fmt.time(r.created)}</option>`).join('')}</select>
        </div>
        <div class="field"><label>Field</label><select id="field"></select></div>
        <div class="field"><label>Component</label>
          <select id="comp"><option>mag</option><option>x</option><option>y</option><option>z</option><option>scalar</option></select>
        </div>
        <button class="btn primary" id="btn-load">Load</button>
      </div>
      ${cases.length ? '' : '<div class="empty">No case yet — create and run one first. <button class="btn tiny" id="gopre">Go to pre-processing →</button></div>'}
    </div>

    <div class="grid g2">
      <div class="card">
        <div style="display:flex;align-items:center;gap:8px"><h2>Residuals</h2><span class="spacer"></span>
          <button class="btn tiny" id="btn-res">refresh</button></div>
        <p class="sub">Log scale. Straight, falling lines = converging. Bouncing = unstable (reduce deltaT).</p>
        <div id="res-wrap"><div class="empty">Press refresh.</div></div>
      </div>

      <div class="card">
        <div style="display:flex;align-items:center;gap:8px"><h2>Field map</h2><span class="spacer"></span>
          <input type="number" id="ftime" step="any" placeholder="time (latest)" style="width:130px">
          <button class="btn tiny" id="btn-field">render</button></div>
        <p class="sub">Nearest-cell sampling of the real field data on the mesh — no ParaView needed.</p>
        <div id="field-wrap"><div class="empty">Choose a field and press render.</div></div>
      </div>

      <div class="card">
        <h2>Timeline</h2>
        <p class="sub">One frame per written time step — shows how the flow develops.</p>
        <div class="btn-row" style="margin-bottom:10px"><button class="btn tiny" id="btn-timeline">build frames</button></div>
        <div id="time-wrap"><div class="empty">No frames yet.</div></div>
      </div>

      <div class="card">
        <h2>Function objects & probes</h2>
        <p class="sub">Everything the case wrote into <code class="mono">postProcessing/</code> while it ran:
        forces, probe samples, y⁺, min/max, residuals. Add one on the Pre-process page if the list is empty.</p>
        <div class="btn-row" style="margin-bottom:10px">
          <button class="btn tiny" id="btn-funcs">read function objects</button>
          <button class="btn tiny" id="btn-forces">forces plot</button>
          <button class="btn tiny" id="btn-mon">monitored files</button>
        </div>
        <div id="func-wrap"><div class="empty">Nothing loaded.</div></div>
        <div id="force-wrap"><div class="empty">Nothing loaded.</div></div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <h2>Data & reports</h2>
      <p class="sub">Numbers for spreadsheets, and one self-contained HTML page for people.</p>
      <div class="btn-row">
        <button class="btn primary" id="btn-report">📄 Generate HTML report</button>
        <button class="btn" id="btn-dataset">build dataset CSV (ML)</button>
        <button class="btn" id="btn-csv">CSV per run</button>
        <button class="btn ghost" id="btn-vtk">foamToVTK (for ParaView)</button>
      </div>
      <div id="data-out" style="margin-top:12px"></div>
    </div>
  </div>`);

  if (!cases.length) {
    view.querySelector('#gopre').onclick = () => go('pre');
    return view;
  }

  const caseSel = view.querySelector('#case');
  const runSel = view.querySelector('#run');
  const fieldSel = view.querySelector('#field');

  async function refreshFields() {
    try {
      const info = await api.get(`/api/cases/${encodeURIComponent(caseSel.value)}`);
      fieldSel.innerHTML = info.fields.map((f) => `<option>${esc(f)}</option>`).join('') || '<option>U</option>';
    } catch { fieldSel.innerHTML = '<option>U</option>'; }
  }
  caseSel.onchange = async () => { await refreshFields(); };

  async function loadResiduals() {
    const wrap = view.querySelector('#res-wrap');
    wrap.innerHTML = '<div class="empty"><span class="spin"></span> reading residuals…</div>';
    try {
      const r = await api.get(`/api/post/residuals?jobId=${encodeURIComponent(runSel.value)}`);
      wrap.innerHTML = '';
      if (r.image) {
        wrap.appendChild(h(`<div class="img-tile"><img src="${r.image}" alt="residuals"></div>`));
      }
      const cv = h('<canvas style="width:100%"></canvas>');
      wrap.appendChild(cv);
      const series = {};
      for (const [k, v] of Object.entries(r.series || {})) series[k] = v.filter((x) => x > 0);
      lineChart(cv, { series, yLog: true, height: 200 });
    } catch (e) {
      wrap.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    }
  }
  view.querySelector('#btn-res').onclick = loadResiduals;

  view.querySelector('#btn-field').onclick = async () => {
    const wrap = view.querySelector('#field-wrap');
    wrap.innerHTML = '<div class="empty"><span class="spin"></span> rendering…</div>';
    const t = view.querySelector('#ftime').value;
    try {
      const q = new URLSearchParams({ case: caseSel.value, field: fieldSel.value, component: view.querySelector('#comp').value });
      if (t) q.set('time', t);
      const r = await api.get(`/api/post/field?${q}`);
      wrap.innerHTML = `<div class="img-tile"><img src="${r.url}" alt="${esc(r.field)}"></div>
        <div class="small muted" style="margin-top:6px">${esc(r.field)} (${esc(r.component)}) · min ${fmt.num(r.min, 4)} · max ${fmt.num(r.max, 4)} · ${r.cells} cells</div>`;
    } catch (e) { wrap.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-timeline').onclick = async () => {
    const wrap = view.querySelector('#time-wrap');
    wrap.innerHTML = '<div class="empty"><span class="spin"></span> building frames…</div>';
    try {
      const r = await api.get(`/api/post/timeline?case=${encodeURIComponent(caseSel.value)}&field=${encodeURIComponent(fieldSel.value)}&component=${view.querySelector('#comp').value}`);
      wrap.innerHTML = `<div class="small muted" style="margin-bottom:8px">${r.frames.length} frames · ${r.times.length} time directories</div>
        <div class="frames scroll-y">${r.frames.filter((f) => f.url).map((f) => `<img src="${f.url}" title="t=${f.time}" loading="lazy">`).join('')}</div>`;
    } catch (e) { wrap.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-funcs').onclick = async () => {
    const box = view.querySelector('#func-wrap');
    box.innerHTML = '<div class="empty"><span class="spin"></span> reading postProcessing/…</div>';
    try {
      const r = await api.get(`/api/post/functions?case=${encodeURIComponent(caseSel.value)}`);
      if (!r.available) {
        box.innerHTML = `<div class="empty">${esc(r.hint || 'Nothing in postProcessing/ yet.')}</div>`;
        return;
      }
      box.innerHTML = r.objects.map((o) => `
        <div class="card tight" style="background:var(--panel-2);margin-top:8px">
          <b>${esc(o.name)}</b>
          <span class="chip">${o.numeric} numeric file${o.numeric === 1 ? '' : 's'}</span>
          <span class="small muted">${o.kinds.map(esc).join(' · ')}</span>
          ${o.files.map((f) => `
            <div style="margin-top:8px">
              <div class="small mono">${esc(f.path)} · ${fmt.bytes(f.bytes)} · ${f.rows} rows</div>
              ${f.kind === 'numeric' && f.last
                ? `<div class="small muted">first ${f.first.slice(0, 4).map((v) => fmt.num(v, 4)).join(', ')}
                     → last ${f.last.slice(0, 4).map((v) => fmt.num(v, 4)).join(', ')}</div>`
                : ''}
              <pre class="log" style="max-height:120px;margin-top:6px">${esc(f.preview)}</pre>
              <a class="btn tiny ghost" href="${f.url}&download=true">download</a>
            </div>`).join('')}
        </div>`).join('');
    } catch (e) { box.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  view.querySelector('#btn-forces').onclick = async () => {
    const wrap = view.querySelector('#force-wrap');
    try {
      const r = await api.get(`/api/post/forces?case=${encodeURIComponent(caseSel.value)}`);
      if (!r.available) { wrap.innerHTML = `<div class="empty">No force function object in this case. Add one in <code>system/functions</code>.</div>`; return; }
      wrap.innerHTML = r.image ? `<div class="img-tile"><img src="${r.image}"></div>` : '<div class="empty">forces.dat found but empty</div>';
    } catch (e) { wrap.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  view.querySelector('#btn-mon').onclick = async () => {
    const wrap = view.querySelector('#force-wrap');
    try {
      const r = await api.get(`/api/post/monitored?case=${encodeURIComponent(caseSel.value)}`);
      const keys = Object.keys(r.series || {});
      if (!keys.length) { wrap.innerHTML = '<div class="empty">No postProcessing/*.dat files yet.</div>'; return; }
      wrap.innerHTML = keys.map((k) => `<div class="small mono">${esc(k)}</div>`).join('');
      const cv = h('<canvas style="width:100%;margin-top:8px"></canvas>');
      wrap.appendChild(cv);
      const series = {};
      keys.slice(0, 4).forEach((k) => { series[k.split('/').pop()] = (r.series[k].values || []).map((v) => v[0]); });
      lineChart(cv, { series, height: 160 });
    } catch (e) { wrap.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-report').onclick = async () => {
    const out = view.querySelector('#data-out');
    out.innerHTML = '<span class="spin"></span> building report…';
    try {
      const r = await api.post('/api/post/report', { case: caseSel.value, jobId: runSel.value });
      out.innerHTML = `<div class="card tight" style="background:var(--panel-2)">
        <b>Report ready</b> · ${fmt.bytes(r.bytes)}
        <div class="btn-row" style="margin-top:8px">
          <a class="btn tiny primary" href="${r.url}" target="_blank">open</a>
          <a class="btn tiny" href="${r.url}&download=true">download</a>
          <span class="small muted mono">${esc(r.path)}</span>
        </div></div>`;
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  view.querySelector('#btn-dataset').onclick = async () => {
    const out = view.querySelector('#data-out');
    try {
      const r = await api.post('/api/post/dataset', { case: caseSel.value });
      out.innerHTML = `<div class="card tight" style="background:var(--panel-2)">
        <b>Dataset:</b> ${r.rows} rows × ${r.columns.length} columns · <span class="mono small">${esc(r.path)}</span>
        <div class="small muted" style="margin-top:6px">columns: ${r.columns.map((c) => `<code class="mono">${esc(c)}</code>`).join(' ')}</div>
        <div style="margin-top:8px"><a class="btn tiny" href="/api/run/file?download=true&path=${encodeURIComponent(r.path)}" download>download CSV</a></div></div>`;
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  view.querySelector('#btn-csv').onclick = async () => {
    const out = view.querySelector('#data-out');
    try {
      const r = await api.get(`/api/post/csv?case=${encodeURIComponent(caseSel.value)}`);
      out.innerHTML = `<div class="card tight" style="background:var(--panel-2)">
        ${r.rows.length} rows · columns: ${r.columns.map((c) => `<code class="mono">${esc(c)}</code>`).join(' ')}
        <div style="margin-top:8px"><button class="btn tiny" id="dlcsv">download CSV</button></div></div>`;
      const dl = out.querySelector('#dlcsv');
      if (dl) dl.onclick = () => {
        const blob = new Blob([toCSV(r.rows, r.columns)], { type: 'text/csv' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob); a.download = `metrics_${caseSel.value}.csv`; a.click();
      };
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };
  view.querySelector('#btn-vtk').onclick = async () => {
    try {
      const j = await api.post(`/api/case/${encodeURIComponent(caseSel.value)}/utility`,
        { app: 'foamToVTK', args: ['-latestTime'] });
      toast(`foamToVTK started · ${j.title}`, 'good');
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-load').onclick = async () => { await refreshFields(); loadResiduals(); };
  await refreshFields();
  if (runSel.value) loadResiduals();
  return view;
}
