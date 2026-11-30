/* Automation — generate, inspect and run Python scripts around OpenFOAM. */
import { api, h, esc, fmt, state, toast, on, setDock, ensureTerminal, lineChart } from '../app.js';

const TEMPLATES = [
  {
    id: 'postprocess', title: 'Post-process one run',
    desc: 'Residuals, field maps, dataset CSV and an HTML report for a finished case.',
    cmd: 'python gui/automation/postprocess.py --case <case> --job <run> --all',
  },
  {
    id: 'pipeline', title: 'Full pipeline (mesh → solve → post)',
    desc: 'Copies a tutorial, meshes it, solves it (optionally in parallel), reconstructs, logs residuals and post-processes.',
    cmd: 'python gui/automation/full_pipeline.py --tutorial incompressibleFluid/cavity --name cavity-run --cores 2',
  },
  {
    id: 'sweep', title: 'Parameter sweep (training data)',
    desc: 'Runs the same case with several deltaT / endTime / mesh settings and writes one CSV row per run.',
    cmd: 'python gui/automation/sweep.py --tutorial incompressibleFluid/cavity --vary deltaT=0.01,0.005 --vary endTime=0.5,1.0',
  },
  {
    id: 'watch', title: 'Watch a run from any terminal',
    desc: 'Prints time, Courant number and the last residual of each field while a job runs — no GUI needed.',
    cmd: 'python gui/automation/watch_run.py --log <case>/log.foamRun',
  },
];

export async function renderAuto() {
  const tools = await api.get('/api/tools/status').catch(() => null);
  const cases = await api.get('/api/cases').catch(() => []);
  const py = tools?.python;

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 5</div>
      <h1>Automation (Python)</h1>
      <p>Everything you can click, you can also script. Use the generated scripts as a starting point:
      they are plain Python that call the same GUI modules, so a study you did by hand becomes a repeatable pipeline.</p>
    </div>

    <div class="why"><b>Why scripts?</b> A GUI is great at exploring; a script is great at repeating 200 times.
      These files are written into <code class="mono">gui/automation/</code> and can be run from any terminal or a cluster job.</div>

    <div class="grid g2" style="margin-bottom:16px">
      ${TEMPLATES.map((t) => `
        <div class="card">
          <div style="display:flex;align-items:center;gap:8px"><h2>${esc(t.title)}</h2><span class="spacer"></span>
            <span class="chip">${esc(t.id)}</span></div>
          <p class="sub">${esc(t.desc)}</p>
          <div style="display:flex;gap:6px">
            <code class="mono" style="flex:1;background:var(--panel-2);padding:7px 9px;border-radius:8px;overflow:auto">${esc(t.cmd)}</code>
            <button class="btn tiny" data-copy="${esc(t.cmd)}">copy</button>
          </div>
          <div class="btn-row" style="margin-top:10px">
            <button class="btn tiny" data-gen="${esc(t.id)}">generate script</button>
            <button class="btn tiny ghost" data-run="${esc(t.id)}">run here</button>
          </div>
        </div>`).join('')}
    </div>

    <div class="split">
      <div class="card">
        <h2>Python environment</h2>
        <p class="sub">The GUI ships an isolated environment so package installs never touch your system Python.</p>
        <div class="small" style="margin-bottom:8px">
          venv: <code class="mono">${esc(py?.venv || 'not created yet')}</code><br>
          interpreter: <code class="mono">${esc(py?.python || '—')}</code>
        </div>
        <table class="tbl"><tbody>
          ${(py?.packages || []).map((p) => `<tr>
            <td><b>${esc(p.pkg)}</b><div class="small muted">${esc(p.why)}</div></td>
            <td style="width:1%"><span class="chip ${p.ok ? 'ok' : 'miss'}">${p.ok ? 'ok' : 'missing'}</span></td>
          </tr>`).join('')}
        </tbody></table>
        <div class="btn-row" style="margin-top:12px">
          <button class="btn primary" id="btn-venv">Install Python packages</button>
          <button class="btn ghost" id="btn-pyvista">+ pyvista (3-D in Python)</button>
        </div>
        <pre class="log" id="piplog" style="min-height:140px;margin-top:12px">$ pip output appears here</pre>
      </div>

      <div class="card">
        <h2>Generated scripts</h2>
        <p class="sub">Files appear in <code class="mono">gui/automation/</code>. Open one to read or edit it.</p>
        <div id="gen-out"><div class="empty">Generate a script from the cards above.</div></div>
        <h3 style="margin-top:16px;font-size:14px">Dataset CSV for the ML page</h3>
        <div class="inline">
          <div class="field" style="flex:1"><label>Case</label>
            <select id="ds-case">${cases.map((c) => `<option>${esc(c.name)}</option>`).join('')}</select></div>
          <button class="btn" id="btn-ds">build dataset</button>
        </div>
        <div id="ds-out" class="small muted"></div>
      </div>
    </div>
  </div>`);

  view.querySelectorAll('[data-copy]').forEach((b) => b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); toast('Copied', 'good'); }
    catch { toast('Copy failed', 'bad'); }
  });

  const logEl = view.querySelector('#piplog');
  const pipe = (job, el) => {
    const off = on('joblog', (p) => {
      if (p.jobId !== job.id) return;
      el.innerHTML += `${esc(p.line)}\n`;
      el.scrollTop = el.scrollHeight;
    });
    on('job', (j) => { if (j.id === job.id && j.event === 'exit') { off(); toast(`install ${j.status}`, j.status === 'failed' ? 'bad' : 'good'); } });
  };

  view.querySelector('#btn-venv').onclick = async () => {
    try {
      const job = await api.post('/api/tools/install', { action: 'python' });
      logEl.innerHTML = `$ ${job.cmd}\n`;
      setDock(true);
      pipe(job, logEl);
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-pyvista').onclick = async () => {
    try {
      const job = await api.post('/api/tools/install', { action: 'python-extra', packages: ['pyvista'] });
      toast('Installing pyvista in the venv…');
      pipe(job, logEl);
    } catch (e) { toast(e.message, 'bad'); }
  };

  view.querySelectorAll('[data-gen]').forEach((b) => b.onclick = async () => {
    const t = TEMPLATES.find((x) => x.id === b.dataset.gen);
    const out = view.querySelector('#gen-out');
    out.innerHTML = `
      <div class="card tight" style="background:var(--panel-2)">
        <b>${esc(t.title)}</b>
        <div class="small mono" style="margin-top:6px">gui/automation/${esc(t.id === 'pipeline' ? 'full_pipeline.py' : t.id === 'postprocess' ? 'postprocess.py' : t.id === 'sweep' ? 'sweep.py' : 'watch_run.py')}</div>
        <div class="small muted" style="margin-top:6px">${esc(t.desc)}</div>
        <div class="btn-row" style="margin-top:8px">
          <button class="btn tiny" data-copyscript="${esc(t.cmd)}">copy command</button>
        </div>
      </div>`;
    out.querySelector('[data-copyscript]').onclick = async () => {
      try { await navigator.clipboard.writeText(t.cmd); toast('Copied'); } catch { }
    };
  });

  view.querySelectorAll('[data-run]').forEach((b) => b.onclick = async () => {
    const t = TEMPLATES.find((x) => x.id === b.dataset.run);
    const caseName = cases[0]?.name || '';
    const cmd = t.cmd
      .replace('<case>', caseName || 'case')
      .replace('<run>', '');
    try {
      const job = await api.post('/api/system/exec', { cmd });
      setDock(true);
      toast(`Running: ${cmd}`, 'good');
      const box = view.querySelector('#gen-out');
      box.innerHTML = `<div class="small muted">${esc(cmd)}</div><pre class="log" id="scriptlog" style="min-height:160px;margin-top:8px"></pre>`;
      pipe(job, box.querySelector('#scriptlog'));
    } catch (e) { toast(e.message, 'bad'); }
  });

  view.querySelector('#btn-ds').onclick = async () => {
    const out = view.querySelector('#ds-out');
    out.textContent = 'building…';
    try {
      const r = await api.post('/api/post/dataset', { case: view.querySelector('#ds-case').value });
      out.innerHTML = `${r.rows} rows × ${r.columns.length} cols · <span class="mono">${esc(r.path)}</span>
        · <a href="/api/run/file?download=true&path=${encodeURIComponent(r.path)}" download>download</a>`;
    } catch (e) { out.textContent = e.message; }
  };
  return view;
}
