/* Predict — train small models on the runs you already did, and use them. */
import { api, h, esc, fmt, state, toast, lineChart, modal, on } from '../app.js';

export async function renderMl() {
  const [ds, models, runs] = await Promise.all([
    api.get('/api/ml/dataset').catch(() => ({ count: 0, runs: [], features: {}, targets: [] })),
    api.get('/api/ml/models').catch(() => []),
    api.get('/api/runs?limit=30').catch(() => []),
  ]);

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 6</div>
      <h1>Predict (machine learning)</h1>
      <p>A model learns from <b>your own runs</b>: “given the first few iterations (or the case settings), what will the
      final residuals / runtime be?” This is how you stop a doomed run early, or pick settings without trying every combination.</p>
    </div>

    <div class="why"><b>Honest ML:</b> the numbers below come with a held-out score and a sample count.
      Fewer than ~5 runs means the model is a hint, not a result. The GUI never hides that.</div>

    <div class="grid g3" style="margin-bottom:16px">
      <div class="card tight"><div class="label small muted">training runs found</div>
        <div class="kpi"><div class="value">${ds.count}</div></div>
        <div class="small muted">Runs with parseable residuals in the workspace.</div></div>
      <div class="card tight"><div class="label small muted">models trained</div>
        <div class="kpi"><div class="value">${models.length}</div></div>
        <div class="small muted">Stored in <code class="mono">gui/workspace/models</code>.</div></div>
      <div class="card tight"><div class="label small muted">features available</div>
        <div class="kpi"><div class="value">${Object.values(ds.features || {}).flat().length}</div></div>
        <div class="small muted">mesh size, patches, deltaT, endTime, viscosity, cores…</div></div>
    </div>

    <div class="split" style="margin-bottom:16px">
      <div class="card">
        <h2>1 · Train</h2>
        <p class="sub">Ridge regression (numpy) with 5-fold cross-validation, plus a scikit-learn comparison when installed.</p>
        <div class="field"><label>Model</label>
          <select id="kind">
            <option value="outcome">Outcome — predict final results from case settings</option>
            <option value="early_stop">Early stop — predict the end from the first iterations</option>
          </select></div>
        <div class="field"><label>Target</label>
          <select id="target">
            <option value="final_residual_mean">final_residual_mean (log10)</option>
            <option value="iterations_to_1e-4">iterations_to_1e-4</option>
            <option value="erratic">erratic (residual noise)</option>
          </select></div>
        <div class="field"><label>Regularisation α</label><input id="alpha" type="number" step="0.1" value="1.0"></div>
        <div class="btn-row">
          <button class="btn primary" id="btn-train">Train model</button>
          <button class="btn ghost" id="btn-refresh">Refresh dataset</button>
          <button class="btn ghost" id="btn-bootstrap" title="Runs 5 short DEMO cases with different settings so there is something to learn from">Create demo training set</button>
        </div>
        <div id="train-out" style="margin-top:12px"></div>
      </div>

      <div class="card">
        <h2>2 · Use it</h2>
        <p class="sub">Predict from a finished run, or sweep hypothetical case settings.</p>
        <div class="field"><label>Run</label>
          <select id="run">${runs.filter((r) => r.kind === 'solve').map((r) => `<option value="${esc(r.id)}">${esc(r.title)}</option>`).join('') || '<option value="">no runs</option>'}</select></div>
        <div class="btn-row"><button class="btn" id="btn-predict">Predict this run</button>
          <button class="btn ghost" id="btn-sim">Simulate new scenarios</button></div>
        <div id="pred-out" style="margin-top:12px"></div>
      </div>
    </div>

    <div class="grid g2">
      <div class="card">
        <h2>Training data (what the model sees)</h2>
        <p class="sub">One row per run. Built from the run log + case files — nothing invented.</p>
        ${ds.count ? `<div class="scroll"><table class="tbl">
          <thead><tr><th>run</th><th>case</th><th>samples</th><th>final res.</th><th>iters to 1e-4</th><th>erratic</th></tr></thead>
          <tbody>${ds.runs.map((r) => `<tr>
            <td class="mono small">${esc(r.run)}</td><td class="small">${esc(r.case || '—')}</td>
            <td class="small">${fmt.num(r.n_samples, 0)}</td>
            <td class="mono small">${fmt.num(r.final_residual_mean, 3)}</td>
            <td class="small">${fmt.num(r.iterations_to_1e-4, 0)}</td>
            <td class="small">${fmt.num(r.erratic, 3)}</td></tr>`).join('')}</tbody>
        </table></div>` : `<div class="empty">No runs with residuals yet. Run 3–5 cases (they can be quick ones), then come back.</div>`}
        ${(ds.notes || []).length ? `<div class="small muted" style="margin-top:8px">skipped: ${ds.notes.map(esc).join(' · ')}</div>` : ''}
      </div>

      <div class="card">
        <h2>Trained models</h2>
        <p class="sub">Cross-validated scores. R² close to 1 = good, near 0 = no better than guessing the mean.</p>
        ${models.length ? `<table class="tbl"><thead><tr><th>created</th><th>kind</th><th>target</th><th>R²</th><th>MAE</th><th>n</th></tr></thead>
          <tbody>${models.map((m) => `<tr>
            <td class="small muted">${fmt.time(m.created)}</td>
            <td class="small">${esc(m.kind)}</td><td class="small mono">${esc(m.target)}</td>
            <td><span class="chip ${m.metrics.r2 > 0.6 ? 'ok' : m.metrics.r2 > 0.2 ? 'opt' : 'miss'}">${fmt.num(m.metrics.r2, 3)}</span></td>
            <td class="small">${fmt.num(m.metrics.mae, 4)}</td><td class="small">${m.rows}</td></tr>`).join('')}</tbody></table>`
          : '<div class="empty">No models yet — train one on the left.</div>'}
      </div>
    </div>
  </div>`);

  view.querySelector('#kind').onchange = (e) => {
    const t = view.querySelector('#target');
    if (e.target.value === 'early_stop') {
      t.innerHTML = `<option value="n_samples">n_samples (how many iterations)</option>
        <option value="iterations_to_1e-4">iterations_to_1e-4</option>
        <option value="final_residual_mean">final_residual_mean</option>`;
    } else {
      t.innerHTML = `<option value="final_residual_mean">final_residual_mean (log10)</option>
        <option value="iterations_to_1e-4">iterations_to_1e-4</option>
        <option value="erratic">erratic (residual noise)</option>`;
    }
  };

  view.querySelector('#btn-train').onclick = async () => {
    const out = view.querySelector('#train-out');
    out.innerHTML = '<span class="spin"></span> training…';
    try {
      const r = await api.post('/api/ml/train', {
        kind: view.querySelector('#kind').value,
        target: view.querySelector('#target').value,
        alpha: Number(view.querySelector('#alpha').value) || 1,
      });
      const best = r.sklearn_metrics || null;
      out.innerHTML = `<div class="card tight" style="background:var(--panel-2)">
        <b>Trained:</b> ${esc(r.kind)} → ${esc(r.target)}<br>
        <span class="small muted">numpy ridge · ${r.rows} runs</span>
        <div class="kpis" style="margin-top:8px">
          <div class="kpi"><div class="label">R² (CV)</div><div class="value">${fmt.num(r.metrics.r2, 3)}</div></div>
          <div class="kpi"><div class="label">MAE</div><div class="value">${fmt.num(r.metrics.mae, 4)}</div></div>
          <div class="kpi"><div class="label">RMSE</div><div class="value">${fmt.num(r.metrics.rmse, 4)}</div></div>
        </div>
        ${best ? `<div class="small muted" style="margin-top:8px">scikit-learn ${esc(r.sklearn)}: R² ${fmt.num(best.r2, 3)} · MAE ${fmt.num(best.mae, 4)}</div>` : `<div class="small muted" style="margin-top:8px">scikit-learn not installed — using numpy ridge only.</div>`}
        <div class="small muted" style="margin-top:8px">Most influential features:</div>
        <div class="small mono">${(r.featureImportance || []).map((f) => `${esc(f.feature)}=${f.weight}`).join(' · ') || '—'}</div>
        ${r.metrics.samples < 5 ? '<div class="chip opt" style="margin-top:8px">few samples — treat as a hint</div>' : ''}
      </div>`;
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-predict').onclick = async () => {
    const out = view.querySelector('#pred-out');
    const runId = view.querySelector('#run').value;
    if (!runId) return toast('No run selected', 'bad');
    out.innerHTML = '<span class="spin"></span> predicting…';
    try {
      const r = await api.post('/api/ml/predict', { runId });
      out.innerHTML = `<div class="card tight" style="background:var(--panel-2)">
        <b>${esc(r.target)}</b> ≈ <span class="mono" style="font-size:18px">${fmt.num(r.prediction, 4)}</span>
        <div class="small muted">model R² ${fmt.num(r.metrics.r2, 3)} · ${esc(r.caveat)}</div>
      </div>`;
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-sim').onclick = async () => {
    const out = view.querySelector('#pred-out');
    out.innerHTML = '<span class="spin"></span> simulating scenarios…';
    try {
      const r = await api.post('/api/ml/simulate', { kind: 'outcome', samples: 5 });
      const cv = h('<canvas style="width:100%;margin-top:8px"></canvas>');
      out.innerHTML = `<div class="small muted">${esc(r.target)} vs. scenario (model ${esc(r.model)})</div>`;
      out.appendChild(h(`<table class="tbl"><thead><tr><th>scenario</th><th>prediction</th></tr></thead>
        <tbody>${r.rows.map((x) => `<tr><td class="small">${esc(x.scenario)}</td><td class="mono">${fmt.num(x.prediction, 4)}</td></tr>`).join('')}</tbody></table>`));
      out.appendChild(cv);
      lineChart(cv, { series: { prediction: r.rows.map((x) => x.prediction) }, height: 160 });
    } catch (e) { out.innerHTML = `<div class="empty">${esc(e.message)}</div>`; }
  };

  view.querySelector('#btn-refresh').onclick = () => location.reload();
  view.querySelector('#btn-bootstrap').onclick = async () => {
    const out = view.querySelector('#train-out');
    try {
      const job = await api.post('/api/ml/bootstrap', { runs: 5 });
      out.innerHTML = `<div class="small muted">Running 5 short DEMO cases so the model has data…</div>
        <pre class="log" id="bootlog" style="min-height:120px;margin-top:8px"></pre>`;
      const el = out.querySelector('#bootlog');
      const off = on('joblog', (p) => {
        if (p.jobId !== job.id) return;
        el.innerHTML += `${esc(p.line)}\n`; el.scrollTop = el.scrollHeight;
      });
      on('job', (j) => {
        if (j.id !== job.id || j.event !== 'exit') return;
        off();
        el.innerHTML += `→ ${j.status}\n`;
        toast('Demo training set ready — press Train model', 'good');
      });
    } catch (e) { toast(e.message, 'bad'); }
  };
  return view;
}
