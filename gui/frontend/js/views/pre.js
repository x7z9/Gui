/* Pre-process — pick or build a case, mesh it, set the physics, run tools. */
import { api, h, esc, fmt, state, setCase, go, toast, modal, on } from '../app.js';
import { geometryStudio } from './geometry.js';

const CONTROLLERS = [
  ['incompressibleFluid', 'single-phase, incompressible (water/air at low speed)'],
  ['fluid', 'general compressible flow (gas, heat transfer, buoyancy)'],
  ['isothermalFluid', 'incompressible + buoyancy'],
  ['multicomponentFluid', 'several gases / combustion'],
  ['shockFluid', 'supersonic / shocks (density based)'],
  ['multiphaseEuler', 'several phases as interpenetrating fluids'],
  ['incompressibleVoF', 'two immiscible liquids, free surface (dam break)'],
  ['compressibleVoF', 'free surface with compressibility'],
  ['incompressibleMultiphaseVoF', 'more than two liquids'],
  ['solidDisplacement', 'stress / deformation in solids'],
  ['solid', 'solid heat conduction'],
  ['XiFluid', 'combustion with flame wrinkling'],
  ['incompressibleDriftFlux', 'drift-flux mixture (bubbly flow)'],
  ['incompressibleDenseParticleFluid', 'dense particles (fluidised beds)'],
  ['film', 'thin liquid films'],
  ['movingMesh', 'mesh motion only'],
];

export async function renderPre() {
  const [cases, tuts] = await Promise.all([
    api.get('/api/cases').catch(() => []),
    api.get('/api/tutorials').catch(() => ({ groups: [] })),
  ]);
  // State can point at a case that no longer exists (a fresh workspace, a deleted
  // folder, another tab): fall back to the first real case and *tell* the rest of
  // the app, otherwise every later request 404s and the page looks half-built.
  let active = state.caseName && cases.some((c) => c.name === state.caseName) ? state.caseName : cases[0]?.name;
  if (active && active !== state.caseName) setCase(active);

  const view = h(`
  <div>
    <div class="page-head">
      <div class="crumb">step 2</div>
      <h1>Prepare the case</h1>
      <p>A <b>case</b> is one folder holding everything about one simulation. Start from a tutorial
      (guaranteed to work), from a ready-made preview, or from an empty folder. Then mesh it and set the physics.</p>
    </div>

    <div class="why"><b>Order matters:</b> create the case → build the mesh → check the mesh → set boundary conditions → run. Skipping “check the mesh” is the #1 cause of failed runs.</div>

    <div class="grid g3" style="margin-bottom:16px">
      <div class="card">
        <h2>1 · Create from a tutorial</h2>
        <p class="sub">Copied from <code class="mono">OpenFOAM-14/tutorials</code> — real, tested setups.</p>
        <div class="field"><label>Group</label><select id="grp"></select></div>
        <div class="field"><label>Case</label><select id="tut"></select></div>
        <div class="field"><label>New name</label><input id="newname" placeholder="myFirstCase" value="myFirstCase"></div>
        <button class="btn primary" id="btn-tut">Create case</button>
        <div class="small muted" id="tuthint" style="margin-top:8px"></div>
      </div>

      <div class="card">
        <h2>2 · Ready-made preview</h2>
        <p class="sub">A small, complete case: block mesh, U and p fields, working fvSchemes/fvSolution.</p>
        <div class="field"><label>Name</label><input id="prevname" value="myChannel"></div>
        <div class="field"><label>Description</label><input id="prevdesc" value="Channel flow between two walls"></div>
        <div class="field"><label>Controller (solver module)</label>
          <select id="prevctrl">${CONTROLLERS.map(([v, d]) => `<option value="${v}">${v} — ${d}</option>`).join('')}</select>
        </div>
        <button class="btn primary" id="btn-preview">Create preview case</button>
        <div class="small muted" style="margin-top:8px">Works even without OpenFOAM: the demo solver understands this layout.</div>
      </div>

      <div class="card">
        <h2>3 · Your existing case</h2>
        <p class="sub">Anything already in the workspace, plus tutorials you created earlier.</p>
        ${cases.length ? `
          <div class="field"><label>Case</label>
            <select id="casepick">${cases.map((c) => `<option value="${esc(c.name)}" ${c.name === active ? 'selected' : ''}>${esc(c.name)} — ${esc(c.controller || '?')}${c.has_mesh ? ' · meshed' : ''}</option>`).join('')}</select>
          </div>
          <div class="btn-row">
            <button class="btn" id="btn-use">Use this case</button>
            <button class="btn ghost" id="btn-clean">Clean results</button>
            <button class="btn ghost" id="btn-clone">Clone…</button>
            <button class="btn danger ghost" id="btn-del">Delete</button>
          </div>` : `<div class="empty">No cases yet — create one on the left.</div>`}
      </div>
    </div>

    <div id="workspace"></div>
  </div>`);

  // ---- tutorials picker
  const grpSel = view.querySelector('#grp');
  const tutSel = view.querySelector('#tut');
  const groups = tuts.groups || [];
  grpSel.innerHTML = groups.map((g) => `<option value="${esc(g.group)}">${esc(g.group)} · ${g.count} cases</option>`).join('');
  const fillTuts = () => {
    const g = groups.find((x) => x.group === grpSel.value);
    tutSel.innerHTML = (g?.cases || []).map((c) => `<option value="${esc(c.name)}">${esc(c.name)}${c.controller ? ` (${esc(c.controller)})` : ''}</option>`).join('');
    view.querySelector('#tuthint').textContent = g ? `${g.count} cases · usual controller: ${g.controller || '—'}` : '';
    const nm = (tutSel.value || 'case').split('/').pop().replace(/[^A-Za-z0-9_.-]/g, '');
    view.querySelector('#newname').value = nm;
  };
  grpSel.onchange = fillTuts; tutSel.onchange = fillTuts; fillTuts();

  view.querySelector('#btn-tut').onclick = async () => {
    try {
      const c = await api.post('/api/cases', {
        kind: 'tutorial', group: grpSel.value, tutorial: tutSel.value,
        name: view.querySelector('#newname').value.trim(),
      });
      toast(`Created ${c.case} (${c.fields.length} fields, ${c.patches.length} patches)`, 'good');
      setCase(c.case);
      go('pre');
    } catch (e) { toast(e.message, 'bad'); }
  };
  view.querySelector('#btn-preview').onclick = async () => {
    try {
      const c = await api.post('/api/cases', {
        kind: 'preview', name: view.querySelector('#prevname').value.trim(),
        description: view.querySelector('#prevdesc').value,
        controller: view.querySelector('#prevctrl').value,
      });
      await api.post(`/api/case/${encodeURIComponent(c.case)}/controller`,
        { controller: view.querySelector('#prevctrl').value }).catch(() => {});
      toast(`Created ${c.case}`, 'good');
      setCase(c.case);
      go('pre');
    } catch (e) { toast(e.message, 'bad'); }
  };

  if (cases.length) {
    const pick = view.querySelector('#casepick');
    view.querySelector('#btn-use').onclick = () => { setCase(pick.value); go('pre'); };
    view.querySelector('#btn-clean').onclick = async () => {
      try {
        const r = await api.post(`/api/cases/${encodeURIComponent(pick.value)}/clean`);
        toast(`Removed ${r.removed.length} generated item(s)`, 'good'); go('pre');
      } catch (e) { toast(e.message, 'bad'); }
    };
    view.querySelector('#btn-clone').onclick = () => {
      modal('Clone case', h(`<div>
        <div class="field"><label>New name</label><input id="clonen" value="${esc(pick.value)}-copy"></div>
        <button class="btn primary" id="cloneok">Clone</button></div>`));
      document.getElementById('cloneok').onclick = async () => {
        try {
          const c = await api.post('/api/cases', { kind: 'clone', from: pick.value, name: document.getElementById('clonen').value });
          document.getElementById('modal').hidden = true; setCase(c.case); go('pre');
        } catch (e) { toast(e.message, 'bad'); }
      };
    };
    view.querySelector('#btn-del').onclick = async () => {
      if (!confirm(`Delete case ${pick.value} and all its results?`)) return;
      try { await api.del(`/api/cases/${encodeURIComponent(pick.value)}`); toast('Deleted'); setCase(null); go('pre'); }
      catch (e) { toast(e.message, 'bad'); }
    };
  }

  // ---- the active case workspace
  const ws = view.querySelector('#workspace');
  if (active) await renderCaseWorkspace(ws, active);
  else ws.innerHTML = `<div class="card"><div class="empty">Create a case above to see the mesh, boundary conditions and files.</div></div>`;
  return view;
}

async function renderCaseWorkspace(host, name) {
  host.innerHTML = '<div class="card"><span class="spin"></span> reading case…</div>';
  const [info, mesh, bc] = await Promise.all([
    api.get(`/api/cases/${encodeURIComponent(name)}`),
    api.get(`/api/case/${encodeURIComponent(name)}/mesh`).catch(() => ({ steps: [] })),
    api.get(`/api/case/${encodeURIComponent(name)}/boundary`).catch(() => ({ fields: {}, patches: [] })),
  ]);

  host.innerHTML = `
  <div class="card" style="margin-bottom:16px">
    <div style="display:flex;gap:12px;align-items:flex-start;flex-wrap:wrap">
      <div style="flex:1;min-width:220px">
        <div class="crumb">active case</div>
        <h2 style="font-size:19px">${esc(name)}</h2>
        <div class="small muted">${esc(info.path)} · ${info.size_mb} MB · ${info.times.length} time dirs</div>
      </div>
      <div style="display:flex;gap:8px;flex-wrap:wrap">
        <span class="chip ${mesh.built ? 'ok' : 'opt'}">${mesh.built ? `mesh: ${mesh.nCells} cells` : 'mesh: not built'}</span>
        <span class="chip">patches: ${info.patches.length}</span>
        <span class="chip">fields: ${info.fields.join(', ') || '—'}</span>
        <span class="chip ${info.fields.length ? 'ok' : 'miss'}"></span>
      </div>
    </div>
    <div class="btn-row" style="margin-top:12px">
      <button class="btn primary" data-go2="solver">🚀 Go to solver</button>
      <button class="btn" id="btn-controller">Controller: ${esc(info.controller || '—')}</button>
      <button class="btn ghost" id="btn-times">Time settings</button>
      <button class="btn ghost" id="btn-parallel">Parallel</button>
    </div>
  </div>

  <div class="card" style="margin-bottom:16px">
    <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
      <div style="flex:1;min-width:240px">
        <h2 style="margin:0">Geometry studio — visual snappyHexMesh</h2>
        <div class="small muted">Shapes, a 3-D preview, automatic cell-size and y⁺ suggestions,
        and the mesh itself — all from this page.</div>
      </div>
      <button class="btn primary" id="btn-geo-open">Open geometry studio</button>
    </div>
    <div id="geo-studio" style="margin-top:14px"></div>
  </div>

  <div class="split" style="margin-bottom:16px">
    <div class="card">
      <h2>Mesh pipeline</h2>
      <p class="sub">Press the steps in order. Each one runs the real utility and streams its log to the console.</p>
      <table class="tbl">
        <tbody>
        ${(mesh.steps || []).map((s) => `
          <tr>
            <td><b>${esc(s.title)}</b><div class="small muted">${esc(s.why)}</div>
              <div class="small" style="color:var(--ink-3)"><code class="mono">${esc(s.needs)}</code> ${s.available ? '' : '· not present'}</div></td>
            <td style="width:1%;white-space:nowrap">
              <button class="btn tiny ${s.app === 'blockMesh' ? 'primary' : ''}" data-mesh="${esc(s.app)}" ${s.available ? '' : 'disabled'}>run</button>
            </td>
          </tr>`).join('')}
        </tbody>
      </table>
      <div class="small muted" style="margin-top:8px">
        Result: ${mesh.built ? `<b>${mesh.nCells}</b> cells, <b>${mesh.nFaces}</b> faces, <b>${mesh.nPoints}</b> points` : 'no mesh yet'}
      </div>
      <pre class="log" id="meshlog" style="min-height:120px;margin-top:10px">$ mesh log appears here</pre>
    </div>

    <div class="card">
      <h2>Boundary conditions</h2>
      <p class="sub">The physics: what enters, what leaves, what sticks.</p>
      <div class="inline" style="margin-bottom:10px">
        <div class="field"><label>Field</label><select id="bcf">${Object.keys(bc.fields || {}).map((f) => `<option>${esc(f)}</option>`).join('')}</select></div>
        <div class="field"><label>Patch</label><select id="bcp">${(bc.patches || []).map((p) => `<option>${esc(p)}</option>`).join('')}</select></div>
      </div>
      <div id="bcview" class="small"></div>
    </div>

    <div class="card">
      <h2>One-click physics presets</h2>
      <p class="sub">The same boundary conditions everybody types by hand, written for you —
      with the reason attached. Choose a patch, then press a preset.</p>
      <div class="field"><label>Patch</label>
        <select id="preset-patch">${(bc.patches || []).map((p) => `<option>${esc(p)}</option>`).join('')}</select></div>
      <div id="preset-list" class="btn-row" style="gap:6px;margin-top:8px"></div>
      <div class="small muted" id="preset-msg" style="margin-top:8px"></div>
    </div>

    <div class="card">
      <h2>Function objects (history written by the solver)</h2>
      <p class="sub">Add one and the solver writes the data into <code class="mono">postProcessing/</code>
      as it runs — forces, probes, y⁺, residuals, min/max. The Post-process page reads them.</p>
      <div id="fo-list" class="btn-row" style="gap:6px"></div>
      <div class="small muted" id="fo-msg" style="margin-top:8px"></div>
    </div>
  </div>

  <div class="card">
    <h2>Files</h2>
    <p class="sub">Everything in the case, editable in place. Nothing here is hidden from you.</p>
    <div class="inline" style="margin-bottom:10px">
      <div class="field" style="flex:1"><label>Open file</label>
        <select id="filepick">
          ${(info.files || []).filter((f) => !f.dir).map((f) => `<option value="${esc(f.path)}">${esc(f.path)} · ${fmt.bytes(f.size)}</option>`).join('')}
        </select>
      </div>
      <button class="btn" id="btn-load">Open</button>
      <button class="btn primary" id="btn-save" disabled>Save</button>
    </div>
    <textarea id="filetext" placeholder="Choose a file above…" spellcheck="false"></textarea>
    <div class="small muted" id="filemsg" style="margin-top:6px"></div>
  </div>`;

  host.querySelectorAll('[data-go2]').forEach((b) => b.onclick = () => go(b.dataset.go2));

  // geometry studio: opened on demand (it renders a 3-D preview, which costs a moment)
  const geoHost = host.querySelector('#geo-studio');
  const openGeo = async () => {
    host.querySelector('#btn-geo-open').disabled = true;
    host.querySelector('#btn-geo-open').textContent = 'Opening…';
    await geometryStudio(geoHost, name);
    host.querySelector('#btn-geo-open').textContent = 'Geometry studio';
    host.querySelector('#btn-geo-open').disabled = false;
  };
  host.querySelector('#btn-geo-open').onclick = openGeo;

  // mesh steps
  const meshlog = host.querySelector('#meshlog');
  host.querySelectorAll('[data-mesh]').forEach((b) => b.onclick = async () => {
    const app = b.dataset.mesh;
    meshlog.innerHTML = `$ ${app}\n`;
    try {
      const job = await api.post(`/api/case/${encodeURIComponent(name)}/mesh/${app}`, {});
      const off = on('joblog', (p) => {
        if (p.jobId !== job.id) return;
        meshlog.innerHTML += `${esc(p.line)}\n`;
        meshlog.scrollTop = meshlog.scrollHeight;
      });
      on('job', (j) => {
        if (j.id !== job.id || j.event !== 'exit') return;
        off();
        meshlog.innerHTML += `→ ${j.status}${j.error ? ': ' + j.error : ''}\n`;
        if (j.status === 'done' && ['blockMesh', 'snappyHexMesh', 'checkMesh'].includes(app)) {
          setTimeout(() => renderCaseWorkspace(host, name), 700);
        }
      });
    } catch (e) { meshlog.innerHTML += `error: ${esc(e.message)}\n`; toast(e.message, 'bad'); }
  });

  // boundary conditions editor
  const bcf = host.querySelector('#bcf'), bcp = host.querySelector('#bcp'), bcview = host.querySelector('#bcview');
  const drawBC = () => {
    const field = bcf.value, patch = bcp.value;
    const entry = bc.fields?.[field]?.[patch];
    if (!entry) { bcview.innerHTML = `<div class="empty">No boundary entry for ${esc(patch)} in ${esc(field)}.</div>`; return; }
    const value = entry.value || (field.startsWith('p') ? 'uniform 0' : field === 'U' ? 'uniform (0 0 0)' : 'uniform 0');
    bcview.innerHTML = `
      <table class="tbl"><tbody>
        <tr><td>current type</td><td><code class="mono">${esc(entry.type || '—')}</code></td></tr>
        <tr><td>current value</td><td><code class="mono">${esc(entry.value || '—')}</code></td></tr>
      </tbody></table>
      <div class="field" style="margin-top:10px"><label>New type</label>
        <select id="bctype">
          ${['fixedValue','noSlip','zeroGradient','inletOutlet','pressureInletOutletVelocity','flowRateVelocity','totalPressure','advective','waveTransmissive','fixedFluxPressure','slip','symmetryPlane','empty','calculated','fixedGradient','movingWallVelocity','uniformFixedValue']
            .map((t) => `<option>${t}</option>`).join('')}
        </select>
        <div class="hint">Value conditions need a value; flux conditions do not. v14 folds fixedFluxPressure into the value family.</div>
      </div>
      <div class="field"><label>Value (OpenFOAM syntax)</label>
        <input id="bcvalue" value="${esc(value)}" placeholder="uniform (1 0 0)">
      </div>
      <button class="btn primary" id="bcsave">Apply to 0/${esc(field)}</button>
      <pre class="log" style="min-height:90px;margin-top:10px">${esc(entry.raw || '')}</pre>`;
    bcview.querySelector('#bcsave').onclick = async () => {
      const type = bcview.querySelector('#bctype').value;
      const params = {};
      const v = bcview.querySelector('#bcvalue').value.trim();
      if (v && ['fixedValue', 'noSlip', 'uniformFixedValue', 'totalPressure', 'flowRateVelocity', 'waveTransmissive'].includes(type)) params.value = v;
      try {
        await api.post(`/api/case/${encodeURIComponent(name)}/boundary`, { field, patch, type, params });
        toast(`Updated ${field} on ${patch} → ${type}`, 'good');
        renderCaseWorkspace(host, name);
      } catch (e) { toast(e.message, 'bad'); }
    };
  };
  bcf.onchange = drawBC; bcp.onchange = drawBC; drawBC();

  // ---------------------------------------------------------------- presets
  try {
    const pr = await api.get('/api/presets');
    const list = host.querySelector('#preset-list');
    const msg = host.querySelector('#preset-msg');
    for (const b of pr.boundaries) {
      const btn = document.createElement('button');
      btn.className = 'btn tiny';
      btn.textContent = b.id;
      btn.title = b.why;
      btn.onclick = async () => {
        const patch = host.querySelector('#preset-patch').value;
        try {
          const r = await api.post(`/api/case/${encodeURIComponent(name)}/boundary-preset`,
            { preset: b.id, patch });
          msg.innerHTML = `<b>${esc(b.id)}</b> → <code class="mono">${esc(patch)}</code>:
            ${r.applied.map((a) => `<code class="mono">${esc(a.field)} = ${esc(a.type)}</code>`).join(', ')}
            <div class="hint">${esc(r.why)}</div>`;
          toast(`Applied ${b.id} to ${patch}`, 'good');
          setTimeout(() => renderCaseWorkspace(host, name), 500);
        } catch (e) { msg.innerHTML = `<span class="bad">${esc(e.message)}</span>`; }
      };
      list.appendChild(btn);
    }
    const folist = host.querySelector('#fo-list');
    const fomsg = host.querySelector('#fo-msg');
    for (const f of pr.functionObjects) {
      const btn = document.createElement('button');
      btn.className = 'btn tiny ghost';
      btn.textContent = f.title;
      btn.title = f.why;
      btn.onclick = async () => {
        const patch = host.querySelector('#preset-patch').value;
        try {
          await api.post(`/api/case/${encodeURIComponent(name)}/function`,
            { preset: f.id, patch, fields: ['U', 'p'] });
          fomsg.innerHTML = `<b>${esc(f.title)}</b> added to <code class="mono">system/functions</code>
            <div class="hint">${esc(f.why)}</div>`;
          toast(`${f.title} added — the solver now writes it into postProcessing/`, 'good');
        } catch (e) { fomsg.innerHTML = `<span class="bad">${esc(e.message)}</span>`; }
      };
      folist.appendChild(btn);
    }
  } catch (e) { /* presets are optional */ }

  // controller / time / parallel
  host.querySelector('#btn-controller').onclick = () => {
    modal('Solver controller (module)', h(`<div>
      <p class="sub">OpenFOAM v14 runs solver <b>modules</b> through <code class="mono">foamRun</code>.
      The module must match the physics of the case.</p>
      <div class="field"><label>Module</label><select id="ctlsel">
        ${CONTROLLERS.map(([v, d]) => `<option value="${v}" ${v === info.controller ? 'selected' : ''}>${v} — ${d}</option>`).join('')}
      </select></div>
      <button class="btn primary" id="ctlok">Set controller</button></div>`));
    document.getElementById('ctlok').onclick = async () => {
      try {
        await api.post(`/api/case/${encodeURIComponent(name)}/controller`, { controller: document.getElementById('ctlsel').value });
        document.getElementById('modal').hidden = true; toast('Controller updated', 'good');
        renderCaseWorkspace(host, name);
      } catch (e) { toast(e.message, 'bad'); }
    };
  };
  host.querySelector('#btn-times').onclick = () => {
    modal('Time settings (system/controlDict)', h(`<div>
      <div class="inline">
        <div class="field"><label>endTime</label><input id="et" type="text" value=""></div>
        <div class="field"><label>deltaT</label><input id="dt" type="text" value=""></div>
        <div class="field"><label>writeInterval</label><input id="wi" type="text" value=""></div>
      </div>
      <p class="small muted" style="margin-top:10px">Rule of thumb: keep max Courant number below 1. If runs diverge, halve deltaT first.</p>
      <button class="btn primary" id="timeok">Save to controlDict</button></div>`));
    document.getElementById('timeok').onclick = async () => {
      try {
        await api.post(`/api/case/${encodeURIComponent(name)}/control`, {
          endTime: Number(document.getElementById('et').value),
          deltaT: Number(document.getElementById('dt').value),
          writeInterval: Number(document.getElementById('wi').value),
        });
        document.getElementById('modal').hidden = true; toast('controlDict updated', 'good');
      } catch (e) { toast(e.message, 'bad'); }
    };
  };
  host.querySelector('#btn-parallel').onclick = () => {
    modal('Parallel settings', h(`<div>
      <p class="sub">N subdomains splits the mesh so N CPU cores work at once (the solver page uses the same number).</p>
      <div class="field"><label>numberOfSubdomains</label><input id="nd" type="number" min="1" value="${state.system?.cores || 4}"></div>
      <div class="field"><label>method</label><select id="pm"><option>scotch</option><option>hierarchical</option><option>simple</option><option>metis</option><option>none</option></select></div>
      <button class="btn primary" id="parok">Write decomposeParDict</button></div>`));
    document.getElementById('parok').onclick = async () => {
      const nd = document.getElementById('nd').value, pm = document.getElementById('pm').value;
      try {
        await api.post(`/api/case/${encodeURIComponent(name)}/file`, {
          case: name, path: 'system/decomposeParDict',
          text: `/* FoamFlow Studio */\nFoamFile\n{\n    format ascii;\n    class dictionary;\n    object decomposeParDict;\n}\n\nnumberOfSubdomains ${nd};\nmethod ${pm};\n`,
        });
        document.getElementById('modal').hidden = true; toast(`decomposeParDict → ${nd} × ${pm}`, 'good');
      } catch (e) { toast(e.message, 'bad'); }
    };
  };

  // file editor
  const filetext = host.querySelector('#filetext');
  const filemsg = host.querySelector('#filemsg');
  const saveBtn = host.querySelector('#btn-save');
  host.querySelector('#btn-load').onclick = async () => {
    const path = host.querySelector('#filepick').value;
    if (!path) return;
    try {
      const f = await api.get(`/api/case/${encodeURIComponent(name)}/file?path=${encodeURIComponent(path)}`);
      filetext.value = f.text; saveBtn.disabled = false;
      filemsg.textContent = `${path} · ${fmt.bytes(f.size)} · saved changes are written back to disk`;
    } catch (e) { toast(e.message, 'bad'); }
  };
  saveBtn.onclick = async () => {
    const path = host.querySelector('#filepick').value;
    try {
      await api.post(`/api/case/${encodeURIComponent(name)}/file`, { case: name, path, text: filetext.value });
      toast(`Saved ${path}`, 'good');
    } catch (e) { toast(e.message, 'bad'); }
  };
  // open controlDict straight away (most common edit)
  const pick = host.querySelector('#filepick');
  if ([...pick.options].some((o) => o.value === 'system/controlDict')) {
    pick.value = 'system/controlDict';
    host.querySelector('#btn-load').click();
  }
}
