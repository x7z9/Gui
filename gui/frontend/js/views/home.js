/* Home — where am I, what can this machine do, what do I do next. */
import { api, h, esc, state, go, fmt, toast, on } from '../app.js';

export async function renderHome() {
  const [sys, cases, runs, learn] = await Promise.all([
    api.get('/api/system/status').catch(() => null),
    api.get('/api/cases').catch(() => []),
    api.get('/api/runs?limit=6').catch(() => []),
    api.get('/api/content/learning').catch(() => ({ paths: [] })),
  ]);
  state.system = sys;

  const of = sys?.openfoam || {};
  const py = sys?.python || {};
  const ready = [];
  ready.push({
    state: of.installed ? 'good' : 'warn',
    title: of.installed ? `OpenFOAM ${of.version} is ready` : 'OpenFOAM is not compiled yet',
    text: of.installed
      ? `Binaries in ${of.env?.FOAM_APPBIN}`
      : 'You can still do everything on this tour — the built-in demo solver integrates the 2-D Taylor–Green vortex, which has an exact solution, so the errors it reports are real. Build the full solver on the Install page.',
    action: of.installed ? null : ['Go to Install', 'install'],
  });
  ready.push({
    state: py.executable ? 'good' : 'bad',
    title: py.executable ? `Python ${py.version} available` : 'Python 3 missing',
    text: py.executable ? 'Used for automation scripts, post-processing plots and the prediction models.'
      : 'Install python3 (sudo apt install python3 python3-pip).',
    action: py.executable ? null : ['See commands', 'install'],
  });
  ready.push({
    state: (of.thirdparty_tools?.paraview ? 'good' : 'warn'),
    title: of.thirdparty_tools?.paraview ? 'ParaView detected' : 'ParaView not detected',
    text: 'ParaView gives you the 3-D view (paraFoam). The GUI also has a built-in 2-D viewer that needs nothing extra.',
    action: of.thirdparty_tools?.paraview ? null : ['How to install', 'install'],
  });
  ready.push({
    state: cases.length ? 'good' : 'warn',
    title: cases.length ? `${cases.length} case${cases.length > 1 ? 's' : ''} ready to run` : 'No case yet',
    text: cases.length ? cases.slice(0, 4).map((c) => c.name).join(' · ')
      : 'A "case" is one simulation. Start from a tutorial — they are proven to work.',
    action: cases.length ? ['Open cases', 'pre'] : ['Create a case', 'pre'],
  });
  ready.push({
    state: (sys?.cores || 1) > 2 ? 'good' : 'warn',
    title: `${sys?.cores || '?'} CPU cores, workspace ${fmt.bytes(0) && ''}${''}`.trim(),
    text: `Everything is saved in ${sys?.workspace || 'gui/workspace'} (cases, runs, reports, models).`,
    action: ['Open files', 'tools'],
  });

  const view = h(`
  <div>
    <div class="hero" style="margin-bottom:18px">
      <div class="card">
        <div class="crumb">start here</div>
        <div class="hero-title">Simulate fluid flow with OpenFOAM v14 — without memorising 40 terminal commands.</div>
        <p>This workbench walks you through the same six steps every CFD engineer does:
        <b>prepare the case → make the mesh → solve → look at the results → automate → predict</b>.
        Everything you click runs the real OpenFOAM programs in a live terminal you can also type into.</p>
        <div class="btn-row">
          <button class="btn primary" id="btn-flow">▶ Start the guided tour</button>
          <button class="btn" data-go="pre">🧩 Pick a tutorial case</button>
          <button class="btn ghost" data-go="learn">🎓 I am completely new — explain it</button>
        </div>
      </div>
      <div class="card">
        <h3>What is a simulation, really?</h3>
        <p class="sub">Four sentences, no jargon.</p>
        <ol class="small" style="margin:0;padding-left:18px;color:var(--ink-2);line-height:1.7">
          <li><b>The shape</b> is cut into millions of tiny boxes (<i>mesh</i>).</li>
          <li><b>The rules</b> say what enters, leaves and sticks (<i>boundary conditions</i>).</li>
          <li><b>The solver</b> does the maths on every box, step by step through time.</li>
          <li><b>The results</b> are colours on the shape and lines on a chart (<i>post-processing</i>).</li>
        </ol>
        <div class="bar" style="margin-top:14px"><i style="width:${Math.min(100, (cases.length * 18) || 6)}%"></i></div>
        <div class="small muted" style="margin-top:6px">Your progress today: ${cases.length ? `${cases.length} case(s) created` : 'nothing yet — that is fine'}</div>
      </div>
    </div>

    <div class="card" style="margin-bottom:16px">
      <h2>The six steps</h2>
      <p class="sub">Click any box to jump there. Grey boxes just mean "not done yet", not "error".</p>
      <div class="flow" id="flow">
        <div class="flow-node" data-go="install"><div class="n">🧰</div><div class="t">1 · Install</div><div class="d">compiler, libraries, OpenFOAM</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node" data-go="pre"><div class="n">🧩</div><div class="t">2 · Prepare</div><div class="d">case, fields, mesh</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node" data-go="solver"><div class="n">🚀</div><div class="t">3 · Solve</div><div class="d">run + watch live</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node" data-go="post"><div class="n">📊</div><div class="t">4 · Post-process</div><div class="d">plots, reports, CSV</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node" data-go="auto"><div class="n">🐍</div><div class="t">5 · Automate</div><div class="d">Python scripts</div></div>
        <div class="flow-arrow">→</div>
        <div class="flow-node" data-go="ml"><div class="n">🤖</div><div class="t">6 · Predict</div><div class="d">ML on your results</div></div>
      </div>
    </div>

    <div class="grid g3" style="margin-bottom:16px" id="ready">
      ${ready.map((r, i) => `
        <div class="card tight">
          <div style="display:flex;align-items:center;gap:8px;margin-bottom:6px">
            <span class="dot ${r.state}"></span>
            <b style="font-size:13.5px">${esc(r.title)}</b>
          </div>
          <div class="small muted">${esc(r.text)}</div>
          ${r.action ? `<div style="margin-top:10px"><button class="btn tiny" data-go="${r.action[1]}">${esc(r.action[0])} →</button></div>` : ''}
        </div>`).join('')}
    </div>

    <div class="split">
      <div class="card">
        <h2>Guided tours</h2>
        <p class="sub">Each tour is a checklist with a page + the exact button for every step.</p>
        ${learn.paths.map((p) => `
          <div class="step">
            <div class="step-num"></div>
            <div>
              <div class="step-title">${esc(p.title)} <span class="chip">${p.minutes} min</span></div>
              <div class="step-why">${esc(p.goal)}</div>
              <div style="margin-top:6px"><button class="btn tiny" data-tour="${esc(p.id)}">Open tour →</button></div>
            </div>
          </div>`).join('')}
      </div>

      <div class="card">
        <h2>Recent activity</h2>
        <p class="sub">Every run, mesh, build and install is recorded with its full log.</p>
        ${runs.length ? `<table class="tbl">
          <thead><tr><th>when</th><th>what</th><th>status</th><th></th></tr></thead>
          <tbody>${runs.map((r) => `
            <tr>
              <td class="muted small">${fmt.time(r.created)}</td>
              <td>${esc(r.title)}<div class="small muted">${esc(r.kind)} · ${fmt.dur(r.duration)}</div></td>
              <td><span class="chip ${r.status === 'done' ? 'ok' : r.status === 'failed' ? 'miss' : ''}">${esc(r.status)}</span></td>
              <td><button class="btn tiny" data-openrun="${esc(r.id)}">log</button></td>
            </tr>`).join('')}</tbody>
        </table>` : `<div class="empty">Nothing yet. Create a case and press Start — the log shows up here.</div>`}
        <div class="btn-row" style="margin-top:12px">
          <button class="btn tiny" data-go="solver">Go to Solver →</button>
          <button class="btn tiny ghost" data-go="post">Post-process →</button>
        </div>
      </div>
    </div>
  </div>`);

  view.querySelectorAll('[data-go]').forEach((b) => b.onclick = () => go(b.dataset.go));
  view.querySelector('#btn-flow').onclick = () => openTour(learn.paths[0]);
  view.querySelectorAll('[data-tour]').forEach((b) => b.onclick =
    () => openTour(learn.paths.find((p) => p.id === b.dataset.tour)));
  view.querySelectorAll('[data-openrun]').forEach((b) => b.onclick = () => go('solver', { jobId: b.dataset.openrun }));
  return view;
}

function openTour(path) {
  if (!path) return;
  import('../app.js').then(({ modal }) => {
    modal(path.title, h(`<div>
      <p class="sub">${esc(path.goal)} · about ${path.minutes} minutes</p>
      <div class="steps">
        ${path.steps.map((s) => `
          <div class="step">
            <div class="step-num"></div>
            <div>
              <div class="step-title">${esc(s.do)}</div>
              <div class="step-why">${esc(s.why)}</div>
              <div style="margin-top:6px"><button class="btn tiny" data-go="${esc(s.page)}">go to ${esc(s.page)} →</button></div>
            </div>
          </div>`).join('')}
      </div>
    </div>`));
    document.querySelectorAll('#modal-body [data-go]').forEach((b) => b.onclick = () => {
      document.getElementById('modal').hidden = true;
      go(b.dataset.go);
    });
  });
}
