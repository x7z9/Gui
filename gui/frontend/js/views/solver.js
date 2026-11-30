/* Solver — start a run, watch it live, type in the terminal, inspect history. */
import { api, h, esc, fmt, state, toast, on, lineChart, setDock, ensureTerminal, go,
         recall, remember } from '../app.js';

export async function renderSolver(params = {}) {
  const [cases, runs, sys] = await Promise.all([
    api.get('/api/cases').catch(() => []),
    api.get('/api/runs?limit=25').catch(() => []),
    api.get('/api/system/status').catch(() => null),
  ]);
  state.system = sys;
  const installed = sys?.openfoam?.installed;
  const sel = state.caseName && cases.find((c) => c.name === state.caseName) ? state.caseName : cases[0]?.name;

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 3</div>
      <h1>Solve</h1>
      <p>Choose the case and press Start. The solver's output streams into the console <b>and</b> into the
      charts below while it runs — you can still type commands in the terminal at any time.</p>
    </div>

    <div class="why" id="mode-why">
      <b>${installed ? 'OpenFOAM is installed.' : 'Demo mode.'}</b>
      <span>${installed
        ? 'Runs use the real <code>foamRun</code>; the log, time directories and charts are genuine OpenFOAM output.'
        : 'OpenFOAM has not been compiled on this machine yet, so the built-in 2-D Taylor–Green vortex demo runs instead. The case files, log, time folders and charts are still real files on disk — everything else in the GUI works the same way.'}</span>
    </div>

    <div class="split" style="margin-bottom:16px">
      <div class="card">
        <h2>Run setup</h2>
        <p class="sub">The solver reads <code class="mono">system/controlDict</code>; these fields override it for this run.</p>
        ${cases.length ? `
        <div class="field"><label>Case</label>
          <select id="case">${cases.map((c) => `<option value="${esc(c.name)}" ${c.name === sel ? 'selected' : ''}>${esc(c.name)} · ${esc(c.controller || '?')}${c.has_mesh ? ' · meshed' : ' · no mesh'}</option>`).join('')}</select>
        </div>
        <div class="inline">
          <div class="field"><label>Cores</label><input id="cores" type="number" min="1" max="${sys?.cores || 32}" value="1"></div>
          <div class="field"><label>Extra arguments</label><input id="extra" placeholder="-latestTime"></div>
        </div>
        <div class="btn-row" style="margin:10px 0">
          <label class="switch"><input type="checkbox" id="demo" ${installed ? '' : 'checked'} ${installed ? '' : 'disabled'}> demo solver</label>
          <label class="switch"><input type="checkbox" id="recon"> reconstruct after parallel run</label>
        </div>
        <div class="btn-row">
          <button class="btn primary" id="btn-start">▶ Start</button>
          <button class="btn danger" id="btn-stop" disabled>■ Stop</button>
          <button class="btn ghost" id="btn-recon">reconstructPar</button>
          <button class="btn ghost" id="btn-foamtovtk">foamToVTK</button>
        </div>
        <div class="small muted" style="margin-top:10px" id="hint">
          ${installed ? 'Parallel runs call decomposePar and mpirun automatically.' : 'Demo runs are paced so you can watch the charts move (~10 s).'}
        </div>
        ` : `<div class="empty">No case yet. <button class="btn tiny" id="btn-gopre">Create one →</button></div>`}
      </div>

      <div class="card">
        <h2>Live</h2>
        <p class="sub" id="live-sub">Nothing running.</p>
        <div class="kpis" id="kpis">
          <div class="kpi"><div class="label">time</div><div class="value" data-k="time">—</div></div>
          <div class="kpi"><div class="label">step</div><div class="value" data-k="step">—</div></div>
          <div class="kpi"><div class="label">Courant max</div><div class="value" data-k="co">—</div></div>
          <div class="kpi"><div class="label">continuity</div><div class="value" data-k="cont">—</div></div>
          <div class="kpi"><div class="label">kinetic energy</div><div class="value" data-k="ke">—</div></div>
        </div>
        <div class="bar" style="margin:12px 0"><i id="progress"></i></div>
        <div class="forecast" id="forecast">
          <span class="chip" id="fc-verdict">forecast: waiting for residuals</span>
          <span class="small muted" id="fc-detail"></span>
        </div>
        <canvas id="chart-res" style="width:100%"></canvas>
        <canvas id="chart-time" style="width:100%;margin-top:10px"></canvas>
        <div class="btn-row" style="margin-top:10px">
          <button class="btn tiny" id="btn-csv">download metrics CSV</button>
          <button class="btn tiny ghost" id="btn-ml">will it finish soon? (ML)</button>
        </div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;align-items:center;gap:10px;margin-bottom:8px">
        <h2 style="margin:0">Console</h2>
        <span class="chip" id="console-job">—</span>
        <span class="spacer"></span>
        <button class="btn tiny" id="btn-autoscroll">autoscroll: on</button>
        <button class="btn tiny ghost" id="btn-toterm">open in terminal</button>
      </div>
      <pre class="log" id="log" style="height:320px">$ nothing yet — press Start</pre>
    </div>

    <div class="card">
      <h2>Run history</h2>
      <p class="sub">Every run keeps its full log on disk, even after a reload.</p>
      ${runs.length ? `<div class="scroll"><table class="tbl">
        <thead><tr><th>started</th><th>title</th><th>status</th><th>duration</th><th></th></tr></thead>
        <tbody>${runs.map((r) => `
          <tr data-run="${esc(r.id)}">
            <td class="muted small">${fmt.time(r.created)}</td>
            <td>${esc(r.title)}<div class="small muted">${esc(r.kind)} · ${esc(r.cmd || '')}</div></td>
            <td><span class="chip ${r.status === 'done' ? 'ok' : r.status === 'failed' ? 'miss' : ''}">${esc(r.status)}</span></td>
            <td class="small">${fmt.dur(r.duration)}</td>
            <td style="white-space:nowrap"><button class="btn tiny" data-log="${esc(r.id)}">log</button>
              <button class="btn tiny ghost" data-post="${esc(r.id)}">analyse</button></td>
          </tr>`).join('')}</tbody></table></div>` : '<div class="empty">No runs yet.</div>'}
    </div>
  </div>`);

  if (!cases.length) {
    view.querySelector('#btn-gopre').onclick = () => go('pre');
    return view;
  }

  const log = view.querySelector('#log');
  const chartRes = view.querySelector('#chart-res');
  const chartTime = view.querySelector('#chart-time');
  const progress = view.querySelector('#progress');
  let autoscroll = true;
  let currentJob = params.jobId || state.activeJobId || recall('lastJob') || null;

  const appendLog = (line) => {
    log.innerHTML += `${esc(line)}\n`;
    if (autoscroll) log.scrollTop = log.scrollHeight;
  };
  const drawCharts = (jobId) => {
    const rows = state.metrics.get(jobId) || [];
    const series = {};
    for (const r of rows) {
      for (const [k, v] of Object.entries(r.residuals || {})) {
        (series[k] = series[k] || []).push(v);
      }
    }
    lineChart(chartRes, { series, yLog: true, height: 190 });
    const ke = rows.map((r) => r.ke).filter((v) => v !== undefined);
    const co = rows.map((r) => r.courant).filter((v) => v !== undefined);
    lineChart(chartTime, {
      series: { 'kinetic energy': ke, 'Courant max': co }, yLog: false, height: 130,
    });
  };
  const updateKpis = (rows) => {
    const last = rows[rows.length - 1];
    if (!last) return;
    const set = (k, v) => { const el = view.querySelector(`[data-k="${k}"]`); if (el) el.textContent = v; };
    set('time', fmt.num(last.time, 4));
    set('step', last.step ?? rows.length);
    set('co', last.courant !== undefined ? fmt.num(last.courant, 3) : '—');
    set('cont', last.continuity !== undefined ? fmt.sci(last.continuity) : '—');
    set('ke', last.ke !== undefined ? fmt.sci(last.ke) : '—');
    progress.style.width = `${Math.round((last.progress || 0) * 100)}%`;
  };

  async function attach(jobId) {
    currentJob = jobId;
    state.activeJobId = jobId;
    remember('lastJob', jobId);
    const job = state.jobs.get(jobId) || await api.get(`/api/run/${jobId}`).catch(() => null);
    view.querySelector('#console-job').textContent = job ? `${job.title} · ${job.status}` : jobId;
    view.querySelector('#live-sub').textContent = job
      ? `${job.title}${job.case ? ' · ' + job.case : ''} · started ${fmt.time(job.created)}`
      : jobId;
    log.innerHTML = '';
    const hist = await api.get(`/api/run/${jobId}/log?tail=800`).catch(() => ({ lines: [] }));
    (hist.lines || []).forEach(appendLog);
    const met = await api.get(`/api/run/${jobId}/metrics`).catch(() => ({ rows: [] }));
    state.metrics.set(jobId, met.rows || []);
    drawCharts(jobId); updateKpis(met.rows || []);
    view.querySelector('#btn-stop').disabled = !(job && (job.status === 'running' || job.status === 'starting'));
  }

  // live events
  on('joblog', (p) => { if (p.jobId === currentJob) appendLog(p.line); });
  on('prediction', (p) => {
    if (p.jobId !== currentJob) return;
    const f = p.forecast || {};
    const verdict = view.querySelector('#fc-verdict');
    if (!verdict) return;
    if (!f.available) {
      verdict.textContent = `forecast: ${f.why || 'waiting for residuals'}`;
      const det = view.querySelector('#fc-detail');
      if (det) det.textContent = 'the forecast needs ~12 residual samples — about 30 s into a demo run';
      return;
    }
    const cls = f.verdict?.startsWith('will') || f.verdict?.startsWith('converged') ? 'ok' : 'miss';
    verdict.className = `chip ${cls}`;
    verdict.textContent = `forecast: ${f.verdict}`;
    const bits = [];
    if (f.iterationsRemaining) bits.push(`${f.iterationsRemaining} iterations left`);
    if (f.etaSeconds != null) bits.push(`≈ ${fmt.dur(f.etaSeconds)}`);
    if (p.points) bits.push(`from ${p.points} samples`);
    bits.push(`confidence ${f.confidence}`);
    if (p.anomaly && !p.anomaly.clean) bits.push(`⚠ ${p.anomaly.story}: ${p.anomaly.flags.map((x) => x.field).join(', ')}`);
    if (p.final) bits.push(`run ${p.status}`);
    view.querySelector('#fc-detail').textContent = bits.join(' · ');
  });
  on('metrics', (p) => {
    if (p.jobId !== currentJob) return;
    const rows = state.metrics.get(currentJob) || [];
    updateKpis(rows); drawCharts(currentJob);
  });
  on('job', (p) => {
    if (p.id !== currentJob) return;
    view.querySelector('#console-job').textContent = `${p.title} · ${p.status}`;
    view.querySelector('#btn-stop').disabled = !(p.status === 'running' || p.status === 'starting');
    if (p.event === 'exit') {
      appendLog(`→ finished: ${p.status}${p.error ? ' (' + p.error + ')' : ''}`);
      api.get(`/api/predict/live/${currentJob}`).then((r) => {
        const f = r.forecast || {};
        const chip = view.querySelector('#fc-verdict');
        const el = view.querySelector('#fc-detail');
        if (chip) {
          chip.className = 'chip';
          chip.textContent = 'forecast: run finished';
        }
        if (el) {
          el.textContent = f.available
            ? `final forecast was: ${f.verdict}`
            : 'the run was too short for a residual forecast (needs ~12 samples)';
        }
      }).catch(() => {});
      drawCharts(currentJob); updateKpis(state.metrics.get(currentJob) || []);
      toast(`${p.title}: ${p.status}`, p.status === 'failed' ? 'bad' : 'good');
    }
  });

  view.querySelector('#btn-start').onclick = async () => {
    const caseName = view.querySelector('#case').value;
    const body = {
      case: caseName,
      cores: Number(view.querySelector('#cores').value) || 1,
      demo: installed ? view.querySelector('#demo').checked : true,
      reconstruct: view.querySelector('#recon').checked,
      extraArgs: view.querySelector('#extra').value.trim(),
    };
    try {
      const job = await api.post('/api/run/start', body);
      log.innerHTML = '';
      await attach(job.id);
      setDock(true);
      await ensureTerminal().catch(() => {});
      toast(`Started ${job.title}`, 'good');
      // ask the server to push forecasts over the websocket for this run
      api.post(`/api/predict/watch/${job.id}`, {}).catch(() => {});
      state.metrics.set(job.id, []);
      drawCharts(job.id);
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-stop').onclick = async () => {
    if (!currentJob) return;
    try { await api.post(`/api/run/${currentJob}/stop`); toast('Stopping…'); }
    catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-recon').onclick = async () => {
    const caseName = view.querySelector('#case').value;
    try {
      const job = await api.post(`/api/case/${encodeURIComponent(caseName)}/utility`,
        { app: 'reconstructPar', args: [] });
      setDock(true);
      toast(`reconstructPar · ${job.title}`, 'good');
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-foamtovtk').onclick = async () => {
    const caseName = view.querySelector('#case').value;
    try {
      const job = await api.post(`/api/case/${encodeURIComponent(caseName)}/utility`,
        { app: 'foamToVTK', args: ['-latestTime'] });
      setDock(true);
      toast('foamToVTK started — the VTK folder appears in the case (open it with ParaView)', 'good');
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-csv').onclick = async () => {
    if (!currentJob) return toast('No run selected', 'bad');
    const rows = state.metrics.get(currentJob) || [];
    if (!rows.length) return toast('No metrics for this run yet', 'bad');
    const keys = [...new Set(rows.flatMap((r) => Object.keys(r.residuals || {})))];
    const cols = ['time', 'step', 'courant', 'continuity', 'ke', ...keys.map((k) => `res_${k}`)];
    const lines = [cols.join(',')];
    for (const r of rows) {
      lines.push([r.time, r.step, r.courant, r.continuity, r.ke,
        ...keys.map((k) => (r.residuals?.[k] ?? ''))].join(','));
    }
    const blob = new Blob([lines.join('\n') + '\n'], { type: 'text/csv' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob); a.download = `metrics_${currentJob}.csv`; a.click();
    toast('CSV downloaded', 'good');
  };
  view.querySelector('#btn-ml').onclick = async () => {
    if (!currentJob) return toast('No run selected', 'bad');
    // A running job has a better answer than a trained model: its own residuals.
    try {
      const live = await api.get(`/api/predict/live/${currentJob}`);
      const f = live.forecast || {};
      if (f.available) {
        modal('Will it finish soon?', h(`<div>
          <p style="margin-top:0"><b>${esc(f.verdict)}</b> — ${f.iterationsRemaining}
          iterations left${f.etaSeconds != null ? `, ≈ ${fmt.dur(f.etaSeconds)}` : ''}
          <span class="chip">confidence ${esc(f.confidence)}</span></p>
          <table class="tbl"><tbody>
            ${Object.entries(f.fields || {}).map(([k, v]) => `<tr><td class="mono">${esc(k)}</td>
              <td>${fmt.num(v.lastResidual, 3)}</td><td>${esc(v.status)}</td>
              <td class="small muted">slope ${v.slope} · R² ${v.r2}</td></tr>`).join('')}
          </tbody></table>
          <div class="small muted" style="margin-top:8px">${esc(f.caveat)}</div>
          ${live.anomaly && !live.anomaly.clean ? `<div class="why" style="margin-top:8px">
            ${esc(live.anomaly.story)}: ${esc(live.anomaly.flags.map((x) => x.field).join(', '))}</div>` : ''}
        </div>`));
        return;
      }
    } catch { /* no live metrics: fall back to the trained model */ }
    try {
      const r = await api.get(`/api/ml/early-stop?runId=${currentJob}`);
      if (r.available === false) toast(r.reason, 'bad');
      else toast(`Predicted ${r.target} = ${fmt.num(r.prediction, 4)} (${r.caveat})`);
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-autoscroll').onclick = (e) => {
    autoscroll = !autoscroll;
    e.currentTarget.textContent = `autoscroll: ${autoscroll ? 'on' : 'off'}`;
  };
  view.querySelector('#btn-toterm').onclick = async () => {
    setDock(true);
    try {
      const caseName = view.querySelector('#case').value;
      const term = await api.post('/api/term', { case: caseName, title: caseName });
      state.terms.set(term.id, { ...term, buffer: '' });
      state.activeTerm = term.id;
      document.getElementById('term').innerHTML = '';
      await ensureTerminal();
      const tabs = await api.get('/api/term');
      const active = tabs.find((t) => t.id === term.id);
      if (active) {
        const buf = await api.get(`/api/term/${term.id}/buffer`);
        document.getElementById('term').innerHTML = esc(buf.buffer.replace(/\x1b\[[0-9;?]*[a-zA-Z]/g, ''));
      }
    } catch (e) { /* fall back to the generic terminal */ }
    const t = document.getElementById('term-line');
    if (t) t.focus();
  };
  view.querySelectorAll('[data-log]').forEach((b) => b.onclick = () => attach(b.dataset.log));
  view.querySelectorAll('[data-post]').forEach((b) => b.onclick = () => go('post', { jobId: b.dataset.post }));

  // restore the last run when coming from history / reload
  if (currentJob) attach(currentJob);
  else {
    const active = [...state.jobs.values()].find((j) => j.kind === 'solve' && j.status === 'running');
    if (active) attach(active.id);
  }
  return view;
}
