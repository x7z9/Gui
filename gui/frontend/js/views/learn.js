/* Learn — plain-language glossary, guided tours, and the file-structure map. */
import { api, h, esc, go, modal } from '../app.js';

export async function renderLearn() {
  const [learning, glossary] = await Promise.all([
    api.get('/api/content/learning').catch(() => ({ paths: [] })),
    api.get('/api/content/glossary').catch(() => ({ terms: [] })),
  ]);

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">explain it to me</div>
      <h1>Learn</h1>
      <p>No prior CFD knowledge assumed. Every term has a plain-language meaning first, then the engineering one.
      Every tour is a numbered checklist that names the exact button to press.</p>
    </div>

    <div class="grid g2" style="margin-bottom:16px">
      <div class="card">
        <h2>What the whole workflow looks like</h2>
        <p class="sub">Six steps, in order. You can always see where you are on the Home page.</p>
        <div class="steps">
          ${[
            ['Install', 'One-time setup: compiler, libraries, OpenFOAM itself.', 'install'],
            ['Prepare', 'A case folder: shape (mesh), fields, boundary conditions.', 'pre'],
            ['Mesh', 'Cut the shape into cells; check the cells are not distorted.', 'pre'],
            ['Solve', 'The solver marches time forward, writing results every N steps.', 'solver'],
            ['Post-process', 'Charts, contours, forces, reports — “did it work?”.', 'post'],
            ['Automate & predict', 'Scripts for repetition; ML for “what will happen if…”.', 'auto'],
          ].map(([t, d, page]) => `
            <div class="step">
              <div class="step-num"></div>
              <div><div class="step-title">${esc(t)}</div><div class="step-why">${esc(d)}</div>
                <button class="btn tiny" data-go="${esc(page)}" style="margin-top:5px">go →</button></div>
            </div>`).join('')}
        </div>
      </div>

      <div class="card">
        <h2>Guided tours</h2>
        <p class="sub">Pick the one that matches your goal.</p>
        ${learning.paths.map((p) => `
          <div class="step">
            <div class="step-num"></div>
            <div>
              <div class="step-title">${esc(p.title)} <span class="chip">${p.minutes} min</span></div>
              <div class="step-why">${esc(p.goal)}</div>
              <div class="btn-row" style="margin-top:6px">
                <button class="btn tiny primary" data-open="${esc(p.id)}">open checklist</button>
              </div>
            </div>
          </div>`).join('')}
      </div>
    </div>

    <div class="card" style="margin-bottom:16px">
      <div style="display:flex;align-items:center;gap:8px">
        <h2 style="margin:0">Glossary</h2><span class="spacer"></span>
        <input id="filter" placeholder="search a word (mesh, patch, Courant…)" style="max-width:280px">
      </div>
      <p class="sub">Plain meaning first — then what it means technically.</p>
      <div class="grid g2" id="terms">
        ${glossary.terms.map((t) => `
          <div class="card tight" data-term="${esc((t.term + ' ' + t.plain + ' ' + t.tech).toLowerCase())}">
            <b>${esc(t.term)}</b>
            <div class="small" style="margin-top:4px">${esc(t.plain)}</div>
            <div class="small muted" style="margin-top:4px"><i>Technical:</i> ${esc(t.tech)}</div>
          </div>`).join('')}
      </div>
    </div>

    <div class="card">
      <div style="display:flex;align-items:center;gap:8px">
        <h2 style="margin:0">The OpenFOAM source tree</h2><span class="spacer"></span>
        <button class="btn tiny" id="btn-structure">open full map</button>
      </div>
      <p class="sub">Where everything lives in <code class="mono">OpenFOAM-14/</code> — the map that makes the terminal commands make sense.</p>
      <pre class="log" style="min-height:200px;height:auto">OpenFOAM-14/
├── applications/   solvers (foamRun + modules), utilities, legacy, tests
├── src/            the libraries: OpenFOAM, finiteVolume, models, mesh, …
├── tutorials/      260+ ready cases — start from here
├── etc/            bashrc, config.sh, annotated dictionaries, templates
├── wmake/          the build system
├── bin/            helper scripts (foamLog, foamToVTK, foamInfo …)
├── test/           regression cases
└── doc/            user guide PDFs + Doxygen

A CASE (what you simulate) is data:
   0/            initial + boundary conditions (one file per field: U, p, T…)
   constant/     physics (physicalProperties, momentumTransport) + polyMesh/
   system/       controlDict (time), fvSchemes (accuracy), fvSolution (iterations)</pre>
    </div>
  </div>`);

  view.querySelectorAll('[data-go]').forEach((b) => b.onclick = () => go(b.dataset.go));
  view.querySelectorAll('[data-open]').forEach((b) => b.onclick = () => {
    const p = learning.paths.find((x) => x.id === b.dataset.open);
    modal(p.title, h(`<div>
      <p class="sub">${esc(p.goal)} · ${p.minutes} minutes</p>
      <div class="steps">
        ${p.steps.map((s) => `<div class="step"><div class="step-num"></div>
          <div><div class="step-title">${esc(s.do)}</div><div class="step-why">${esc(s.why)}</div>
          <button class="btn tiny" data-g="${esc(s.page)}" style="margin-top:5px">go to ${esc(s.page)} →</button></div></div>`).join('')}
      </div></div>`));
    document.querySelectorAll('#modal-body [data-g]').forEach((x) => x.onclick = () => {
      document.getElementById('modal').hidden = true; go(x.dataset.g);
    });
  });

  const filter = view.querySelector('#filter');
  filter.oninput = () => {
    const q = filter.value.toLowerCase();
    view.querySelectorAll('[data-term]').forEach((el) => {
      el.style.display = el.dataset.term.includes(q) ? '' : 'none';
    });
  };

  view.querySelector('#btn-structure').onclick = async () => {
    const md = await api.get('/api/content/structure').catch(() => ({ markdown: '' }));
    modal('OpenFOAM v14 file structure', h(`<div class="md"><pre class="log" style="height:60vh;white-space:pre-wrap">${esc(md.markdown.slice(0, 40000))}</pre></div>`));
  };
  return view;
}
