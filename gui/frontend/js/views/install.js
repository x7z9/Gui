/* Install — what is missing, the exact commands, and a streamed build. */
import { api, h, esc, fmt, state, toast, on, setDock, ensureTerminal, refreshSystem } from '../app.js';

export async function renderInstall() {
  const [sys, plan, tools] = await Promise.all([
    api.get('/api/system/status?refresh=true'),
    api.get('/api/system/plan'),
    api.get('/api/tools/status').catch(() => null),
  ]);
  state.system = sys;
  const of = sys.openfoam || {};
  const installed = of.installed;

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 1</div>
      <h1>Install & build</h1>
      <p>OpenFOAM is a big C++ program. This page tells you exactly what is missing on
      <b>${esc(plan.platform?.name || 'this machine')}</b>, gives you the copy-paste commands,
      and can stream the whole build into the console below.</p>
    </div>

    <div class="why">
      <b>Why a build?</b> The ready-made packages in most Linux distributions are years older than v14.
      The official way — and what this repository already contains — is to compile the sources once
      (30–60 min, CPU only). After that, every run is instant.
    </div>

    <div class="grid g3" style="margin-bottom:16px">
      <div class="card tight">
        <div class="dot ${installed ? 'good' : 'warn'}" style="margin-bottom:6px"></div>
        <b>OpenFOAM ${esc(of.version || '14')}</b>
        <div class="small muted">${installed ? 'compiled and on the path' : 'sources present, not compiled'}</div>
        <div class="mono small" style="margin-top:8px;word-break:break-all">${esc(of.env?.FOAM_APPBIN || of.source?.path || '')}</div>
      </div>
      <div class="card tight">
        <b>Build dependencies</b>
        <div class="small muted">g++, flex, bison, MPI, Scotch, METIS, CGAL, FFTW</div>
        <div class="mono small" style="margin-top:8px">${esc((plan.steps[0].commands[0] || '').slice(0, 90))}…</div>
      </div>
      <div class="card tight">
        <b>Optional tools</b>
        <div class="small muted">ParaView (3-D view), gmsh (external mesher), gnuplot</div>
        <div style="margin-top:8px">
          ${Object.entries(plan.options || {}).map(([k, v]) =>
            `<span class="chip ${sys.openfoam?.thirdparty_tools?.[k] ? 'ok' : 'opt'}">${esc(k)}</span> `).join('')}
        </div>
      </div>
    </div>

    <div class="split">
      <div class="card">
        <h2>Install checklist</h2>
        <p class="sub">Do these once. Use the copy button, paste into a terminal (or use the console at the bottom).</p>
        <div class="steps" id="plan">
          ${plan.steps.map((s, i) => `
            <div class="step">
              <div class="step-num"></div>
              <div>
                <div class="step-title">${esc(s.title)}</div>
                <div class="step-why">${esc(s.why)}</div>
                ${s.commands.map((c) => `
                  <div style="display:flex;gap:6px;margin-top:6px">
                    <code class="mono" style="flex:1;background:var(--panel-2);padding:6px 8px;border-radius:7px;overflow:auto">${esc(c)}</code>
                    <button class="btn tiny" data-copy="${esc(c)}">copy</button>
                    ${i === 2 ? `<button class="btn tiny primary" data-runbuild="1">run</button>` : ''}
                  </div>`).join('')}
              </div>
            </div>`).join('')}
        </div>

        <div class="card tight" style="margin-top:14px;background:var(--panel-2);border:0">
          <b class="small">Notes</b>
          <ul class="small muted" style="margin:6px 0 0;padding-left:18px">
            ${plan.notes.map((n) => `<li>${esc(n)}</li>`).join('')}
          </ul>
        </div>
      </div>

      <div class="card">
        <h2>Build from this repository</h2>
        <p class="sub">Compiles <code class="mono">OpenFOAM-14/</code> with the vendored <code class="mono">thirdparty/</code> tree and streams every line here.</p>
        <div class="inline" style="margin-bottom:10px">
          <div class="field" style="min-width:120px">
            <label>CPU cores</label>
            <input type="number" id="cores" min="1" max="128" value="${sys.cores || 2}">
          </div>
          <label class="switch"><input type="checkbox" id="clean"> clean first</label>
          <span class="spacer"></span>
        </div>
        <div class="btn-row" style="margin-bottom:12px">
          <button class="btn primary" id="btn-build">${installed ? 'Rebuild OpenFOAM-14' : 'Build OpenFOAM-14'}</button>
          <label class="switch" title="Print a realistic, slowed-down transcription of Allwmake when the compiler is missing">
            <input type="checkbox" id="demobuild"> demo build (nothing compiled)</label>
          <button class="btn" id="btn-symlink">Create symlinks</button>
          <button class="btn ghost" id="btn-copyall">Copy all commands</button>
        </div>
        <div class="legend" style="margin-bottom:8px">
          <span><span class="dot good"></span>real build (streamed)</span>
          <span><span class="dot warn"></span>simulated when OpenFOAM is not installed</span>
        </div>
        <pre class="log" id="buildlog" style="min-height:200px">$ waiting — press Build OpenFOAM-14</pre>
        <div class="bar" style="margin-top:10px"><i id="buildbar"></i></div>
        <div class="small muted" id="buildhint" style="margin-top:6px">A real build takes 30–60 minutes; you can keep using the other pages meanwhile.</div>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <h2>Tool check</h2>
      <p class="sub">Everything the workflow can use, and what to install if it is missing.</p>
      <div class="grid g2">
        <div>
          <h3 style="font-size:13.5px;margin-bottom:6px">OpenFOAM programs</h3>
          <table class="tbl"><tbody>
            ${(tools?.systemTools || []).map((t) => `
              <tr>
                <td><b>${esc(t.name)}</b><div class="small muted">${esc(t.why)}</div></td>
                <td style="width:1%;white-space:nowrap">
                  <span class="chip ${t.found ? 'ok' : 'miss'}">${t.found ? 'found' : 'missing'}</span>
                </td>
                <td style="width:1%">${t.found ? '' : `<button class="btn tiny" data-copy="${esc(t.apt ? 'sudo apt-get install -y ' + t.apt : 'see build step')}">command</button>`}</td>
              </tr>`).join('')}
          </tbody></table>
        </div>
        <div>
          <h3 style="font-size:13.5px;margin-bottom:6px">Python packages</h3>
          <table class="tbl"><tbody>
            ${(tools?.python?.packages || []).map((p) => `
              <tr>
                <td><b>${esc(p.pkg)}</b><div class="small muted">${esc(p.why)}</div></td>
                <td style="width:1%;white-space:nowrap"><span class="chip ${p.ok ? 'ok' : (p.pkg.includes('pyvista') ? 'opt' : 'miss')}">${p.ok ? 'ok' : (p.pkg.includes('pyvista') ? 'optional' : 'missing')}</span></td>
              </tr>`).join('')}
          </tbody></table>
          <div class="btn-row" style="margin-top:10px">
            <button class="btn primary" id="btn-pip">Install Python packages (venv)</button>
            <span class="small muted">isolated in <code class="mono">gui/workspace/.venv</code></span>
          </div>
        </div>
      </div>
    </div>
  </div>`);

  // copy buttons
  view.querySelectorAll('[data-copy]').forEach((b) => b.onclick = async () => {
    try { await navigator.clipboard.writeText(b.dataset.copy); toast('Copied', 'good'); }
    catch { toast('Copy failed — select the text manually', 'bad'); }
    if (b.dataset.copy === 'see build step') toast('Scroll up: step 3 builds it from this repo.');
  });

  const log = view.querySelector('#buildlog');
  const bar = view.querySelector('#buildbar');
  const append = (line) => {
    log.innerHTML += `${esc(line)}\n`;
    log.scrollTop = log.scrollHeight;
  };

  async function startBuild() {
    const cores = Number(view.querySelector('#cores').value) || 2;
    const clean = view.querySelector('#clean').checked;
    const demoBuild = view.querySelector('#demobuild')?.checked;
    log.innerHTML = '';
    try {
      const job = await api.post('/api/system/build', { cores, clean, demo: demoBuild ? true : undefined });
      setDock(true);
      append(`$ ${job.cmd}`);
      append(`→ job ${job.id} started (${job.title})`);
      const off = on('joblog', (p) => {
        if (p.jobId !== job.id) return;
        append(p.line);
        const m = p.line.match(/\[\s*([\d.]+)%\]/);
        if (m) bar.style.width = `${m[1]}%`;
        if (/BUILD FINISHED/.test(p.line)) {
          bar.style.width = '100%';
          view.querySelector('#buildhint').textContent = 'Finished. Press “Refresh status” on the right, then try a tutorial case.';
        }
      });
      const off2 = on('job', (j) => {
        if (j.id !== job.id || j.event !== 'exit') return;
        append(`→ job ${j.status}${j.error ? `: ${j.error}` : ''}`);
        off(); off2();
        refreshSystem(true);
      });
    } catch (e) { toast(e.message, 'bad'); }
  }

  view.querySelector('#btn-build').onclick = startBuild;
  view.querySelectorAll('[data-runbuild]').forEach((b) => b.onclick = startBuild);
  view.querySelector('#btn-symlink').onclick = async () => {
    try {
      const r = await api.post('/api/system/symlinks');
      toast(r.messages.join(' · '), 'good');
      refreshSystem(true);
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-copyall').onclick = async () => {
    const text = plan.steps.map((s) => s.commands.join('\n')).join('\n');
    try { await navigator.clipboard.writeText(text); toast('All commands copied', 'good'); }
    catch { toast('Copy failed', 'bad'); }
  };
  view.querySelector('#btn-pip').onclick = async () => {
    try {
      const job = await api.post('/api/tools/install', { action: 'python' });
      setDock(true);
      await ensureTerminal();
      toast(`Installing in the background (${job.id}) — open the Install log below`, 'good');
      const off = on('joblog', (p) => {
        if (p.jobId !== job.id) return;
        log.innerHTML += `${esc(p.line)}\n`;
        log.scrollTop = log.scrollHeight;
      });
      on('job', (j) => { if (j.id === job.id && j.event === 'exit') { off(); refreshSystem(true); } });
    } catch (e) { toast(e.message, 'bad'); }
  };

  // auto-scroll to the build if a build is already running
  const running = (state.jobs && [...state.jobs.values()].find((j) => j.kind === 'build' && j.status === 'running'));
  if (running) {
    append(`(a build is already running: ${running.title})`);
    const off = on('joblog', (p) => { if (p.jobId === running.id) append(p.line); });
    on('job', (j) => { if (j.id === running.id && j.event === 'exit') off(); });
  }
  return view;
}
