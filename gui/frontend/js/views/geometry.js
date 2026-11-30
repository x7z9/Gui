/* Geometry studio — describe, see, mesh. The visual half of the Prepare page.
 *
 * Everything here writes a real case: the shape you see is triangulated to STL,
 * system/blockMeshDict gets the divisions the plan recommends, and the cell
 * count you are told is the one the mesher will produce.
 */
import { api, h, esc, fmt, toast } from '../app.js';

const MODES = [['surface', 'surfaces'], ['solid', 'cut-away'], ['voxels', 'fluid cells']];

export async function geometryStudio(host, caseName) {
  let dom = null;
  let plan = null;
  let primitives = {};
  let state = { mode: 'surface', azimuth: -55, elevation: 22, level: 2, layers: 3,
                budget: 600000, snappy: true, selected: null };

  host.innerHTML = `<div class="card"><span class="spin"></span> reading geometry…</div>`;
  try {
    const [g, tpl] = await Promise.all([
      api.get(`/api/case/${encodeURIComponent(caseName)}/geometry`),
      api.get('/api/geometry/templates').catch(() => []),
    ]);
    dom = g.domain;
    primitives = g.primitives || {};
    host.innerHTML = layout(primitives, tpl || [], g.hasDescription);
  } catch (e) {
    host.innerHTML = `<div class="card"><div class="empty">${esc(e.message)}</div></div>`;
    return;
  }

  const $ = (sel) => host.querySelector(sel);
  const shapesBox = $('#geo-shapes');
  const previewImg = $('#geo-preview');
  const sugBox = $('#geo-suggest');
  const log = $('#geo-log');

  // ---------------------------------------------------------------- rendering
  async function refreshPreview() {
    try {
      const r = await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry/preview`,
        { domain: dom, mode: state.mode, azimuth: state.azimuth, elevation: state.elevation,
          selected: state.selected });
      previewImg.src = `${r.url}&v=${Date.now()}`;
      previewImg.dataset.ready = 'true';
    } catch (e) {
      // keep the element so later refreshes can fill it in again, and show why
      if (!previewImg.isConnected) return;
      previewImg.removeAttribute('src');
      previewImg.dataset.ready = 'error';
      if (!previewImg.dataset.error) {
        previewImg.dataset.error = '1';
        const note = h(`<div class="empty small" id="geo-preview-error">preview failed: ${esc(e.message)}</div>`);
        previewImg.after(note);
      }
    }
  }

  async function refreshSuggest() {
    sugBox.innerHTML = '<div class="empty"><span class="spin"></span> thinking…</div>';
    try {
      const s = await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry/suggest`,
        { domain: dom, budget: state.budget, level: state.level, snappy: state.snappy,
          speed: Number($('#geo-speed').value) || 1, nu: Number($('#geo-nu').value) || 1e-5,
          yplus: Number($('#geo-yplus').value) || 1 });
      plan = s;
      state.budget = s.budget;
      sugBox.innerHTML = `
        <div class="inline" style="gap:8px;flex-wrap:wrap;margin-bottom:8px">
          <span class="chip ${s.overBudget ? 'miss' : 'ok'}" title="castellated cells after snappy refinement">≈ ${fmt.num(s.estimatedCells, 0)} cells after refinement</span>
          <span class="chip" title="the uniform block blockMesh builds right now">blockMesh: ${fmt.num(s.plan?.baseCells ?? s.baseCells, 0)} cells (${s.divisions.join(' × ')})</span>
          <span class="chip">level ${s.level}</span>
          <span class="chip">cell ${fmt.num(s.backdropCellSize, 4)} m</span>
          <span class="chip">y⁺ ${s.yPlus} → first layer ${fmt.num(s.firstLayer, 7)} m</span>
          <span class="chip">Re ${fmt.num(s.reynolds, 0)}</span>
        </div>
        <table class="tbl"><tbody>
          ${s.recommendations.map((r) => `<tr><td style="white-space:nowrap"><b>${esc(r.name)}</b></td>
            <td class="mono small">${esc(Array.isArray(r.value) ? r.value.join(' × ') : String(r.value))}</td>
            <td class="small muted">${esc(r.why)}</td></tr>`).join('')}
        </tbody></table>
        <ul class="small" style="margin:10px 0 0 18px;padding:0">
          ${s.warnings.map((w) => `<li>${esc(w)}</li>`).join('')}
        </ul>`;
      $('#geo-count').textContent = `≈ ${fmt.num(s.estimatedCells, 0)} cells`;
      $('#geo-count').className = `chip ${s.overBudget ? 'miss' : 'ok'}`;
    } catch (e) {
      sugBox.innerHTML = `<div class="empty">${esc(e.message)}</div>`;
    }
  }

  function drawShapes() {
    shapesBox.innerHTML = dom.shapes.length ? dom.shapes.map((s, i) => `
      <div class="geo-row ${state.selected === s.name ? 'sel' : ''}" data-i="${i}">
        <span class="geo-swatch">${i + 1}</span>
        <b>${esc(s.name)}</b>
        <span class="small muted">${esc(s.kind)} · ${esc(s.op)}${s.op === 'subtract' ? ' (hole)' : ''}</span>
        <span style="flex:1"></span>
        <button class="btn tiny ghost" data-op="subtract" title="cut this shape out">hole</button>
        <button class="btn tiny ghost" data-op="add" title="make it a solid obstacle">solid</button>
        <button class="btn tiny ghost" data-op="del" title="delete">✕</button>
      </div>`).join('') : `<div class="empty">No obstacles yet — the fluid is just the box. Add a shape below.</div>`;
    shapesBox.querySelectorAll('.geo-row').forEach((row) => {
      const i = Number(row.dataset.i);
      row.onclick = (ev) => {
        const act = ev.target?.dataset?.op;
        if (act === 'del') dom.shapes.splice(i, 1);
        else if (act === 'subtract' || act === 'add') { dom.shapes[i].op = act; return commit(); }
        else { state.selected = dom.shapes[i].name; drawShapes(); refreshPreview(); return; }
        commit();
      };
    });
    $('#geo-countdown') && ($('#geo-countdown').textContent =
      `${dom.shapes.length} shape${dom.shapes.length === 1 ? '' : 's'}`);
  }

  async function commit({ write = false } = {}) {
    drawShapes();
    try {
      await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry`,
        { domain: dom, write, level: state.level, layers: state.layers, budget: state.budget });
    } catch (e) { toast(e.message, 'bad'); }
    refreshPreview();
    refreshSuggest();
  }

  // ---------------------------------------------------------------- controls
  $('#geo-mode').innerHTML = MODES.map(([v, l]) =>
    `<button class="btn tiny ${v === state.mode ? 'primary' : ''}" data-mode="${v}">${l}</button>`).join('');
  $('#geo-mode').onclick = (ev) => {
    const m = ev.target?.dataset?.mode;
    if (!m) return;
    state.mode = m;
    $('#geo-mode').querySelectorAll('[data-mode]').forEach((b) =>
      b.classList.toggle('primary', b.dataset.mode === m));
    refreshPreview();
  };

  $('#geo-az').onchange = () => { state.azimuth = Number($('#geo-az').value); refreshPreview(); };
  $('#geo-el').onchange = () => { state.elevation = Number($('#geo-el').value); refreshPreview(); };
  $('#geo-left').onclick = () => { state.azimuth -= 15; $('#geo-az').value = state.azimuth; refreshPreview(); };
  $('#geo-right').onclick = () => { state.azimuth += 15; $('#geo-az').value = state.azimuth; refreshPreview(); };

  const kinds = Object.keys(primitives).length ? Object.keys(primitives)
    : ['box', 'cylinder', 'sphere', 'cone', 'plate', 'torus'];
  $('#geo-addkind').innerHTML = kinds.map((k) => `<option>${k}</option>`).join('');
  $('#btn-geo-add').onclick = () => {
    const kind = $('#geo-addkind').value;
    const prim = primitives?.[kind]?.fields || {};
    const lo = dom.backdrop.min, hi = dom.backdrop.max;
    const mid = lo.map((v, i) => (v + hi[i]) / 2);
    const params = JSON.parse(JSON.stringify(prim || {}));
    if (kind === 'box') { params.min = mid.map((v) => v - 0.1); params.max = mid.map((v) => v + 0.1); }
    if (kind === 'cylinder') { params.p1 = mid.map((v) => v); params.p2 = [mid[0], mid[1], hi[2]]; }
    if (kind === 'sphere') { params.c = mid.map((v) => v); }
    if (kind === 'cone') { params.p1 = mid.map((v) => v); params.p2 = [mid[0], mid[1], hi[2]]; }
    if (kind === 'plate') { params.c = mid.map((v) => v); }
    if (kind === 'torus') { params.c = mid.map((v) => v); }
    dom.shapes.push({ kind, params, op: 'add', name: `${kind}${dom.shapes.length + 1}` });
    commit();
  };

  $('#btn-geo-bounds').onclick = () => {
    const vals = $('#geo-bounds').value.split(/[, ]+/).map(Number).filter((v) => !Number.isNaN(v));
    if (vals.length < 6) { toast('Give six numbers: xmin ymin zmin xmax ymax zmax', 'bad'); return; }
    dom.backdrop = { min: vals.slice(0, 3), max: vals.slice(3, 6) };
    commit();
  };
  $('#btn-geo-template').onclick = async () => {
    const id = $('#geo-template').value;
    const t = (await api.get('/api/geometry/templates')).find((x) => x.id === id);
    if (!t) return;
    dom = t.domain;
    state.selected = null;
    commit({ write: true });
    $('#geo-bounds').value = [...dom.backdrop.min, ...dom.backdrop.max].join(' ');
    toast(`${t.title}: ${t.why}`, 'good');
  };

  $('#geo-level').oninput = () => {
    state.level = Number($('#geo-level').value);
    $('#geo-level-out').textContent = state.level;
  };
  $('#geo-level').onchange = () => { refreshSuggest(); writeAndMesh('#btn-geo-write'); };
  $('#geo-snappy').onchange = () => { state.snappy = $('#geo-snappy').checked; refreshSuggest(); };
  $('#geo-budget').onchange = () => { state.budget = Number($('#geo-budget').value); refreshSuggest(); };

  async function writeAndMesh(which) {
    log.textContent = `${which === '#btn-geo-mesh' ? '$ blockMesh' : which === '#btn-geo-snappy' ? '$ snappyHexMesh -overwrite' : '$ write dicts'}\n`;
    const say = (t) => { log.textContent += `${t}\n`; log.scrollTop = log.scrollHeight; };
    try {
      if (which === '#btn-geo-mesh' || which === '#btn-geo-snappy') {
        const body = { domain: dom, level: state.level, layers: state.layers,
                       budget: state.budget || null, snappy: state.snappy !== false };
        const r = await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry/` +
          (which === '#btn-geo-mesh' ? 'mesh' : 'snappy'), body);
        if (r.demo) {
          if (which === '#btn-geo-mesh') {
            say(`DEMO mesher (OpenFOAM not installed) — ${r.cells} cells, ${r.faces} faces, ` +
                `${r.points} points in ${r.seconds}s`);
            say(`patches: ${r.patches.map((p) => `${p.name}(${p.type}, ${p.nFaces})`).join(' ')}`);
            say(`divisions ${r.divisions.join(' × ')}`);
          } else {
            say(r.note);
            r.surfaces.forEach((s) => say(`surface ${s.file}: ${s.triangles} triangles, ` +
              `area ${fmt.num(s.area, 4)}, watertight ${s.watertight}`));
            say(`estimate: ≈${r.estimate.estimatedCells} cells in ~${r.estimate.seconds}s`);
          }
          say('→ done (demo)');
        } else {
          say(`job ${r.id} started — watch the console below`);
        }
        if (r.plan) {
          say(`plan: blockMesh ${r.plan.divisions.join(' × ')} = ${r.plan.baseCells} cells → ` +
              `≈${r.plan.estimatedCells} after level-${r.plan.level} refinement`);
          if (String(r.plan.divisions) !== String((plan || {}).divisions) && plan) {
            say(`  · note: the suggestion panel had ${plan.divisions.join(' × ')} — ` +
                'the dict on disk won; press Write dictionaries to apply the new plan');
          }
        }
        const q = await api.get(`/api/case/${encodeURIComponent(caseName)}/geometry/quality`).catch(() => null);
        if (q) {
          say(`mesh quality: ${q.cells} cells, max non-ortho ${q.maxNonOrtho}°, ` +
              `skewness ${q.maxSkewness}, ${q.cellsAcross} cells across the domain`);
          q.problems.forEach((p) => say(`  · ${p}`));
          $('#geo-quality').innerHTML = `<span class="chip ${q.ok ? 'ok' : 'miss'}">checkMesh-style: ` +
            `${q.cells} cells · non-ortho ${q.maxNonOrtho}° · skew ${q.maxSkewness}</span>`;
        }
        return;
      }
      const w = await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry/write`,
        { domain: dom, level: state.level, layers: state.layers, snappy: state.snappy });
      const p = w.plan;
      say(`system/blockMeshDict  divisions ${p.divisions.join(' × ')}  cell ${p.cellSize} m`);
      say(`≈ ${p.estimatedCells} cells at level ${p.level} (budget ${p.budget})`);
      if (w.snappy) say(`system/snappyHexMeshDict + ${w.stl?.triangles || 0} triangles in constant/triSurface`);
      if (p.overBudget) say('WARNING: over budget — lower the level or enlarge the box');
      say('→ written');
    } catch (e) { say(`error: ${e.message}`); toast(e.message, 'bad'); }
  }
  $('#btn-geo-import').onclick = async () => {
    const path = $('#geo-stl').value.trim();
    const msg = $('#geo-stl-msg');
    if (!path) { msg.textContent = 'give the path of an STL file'; return; }
    msg.textContent = 'reading the surface…';
    try {
      const r = await api.post(`/api/case/${encodeURIComponent(caseName)}/geometry/import`, { path });
      dom = r.domain;
      const st = r.stats;
      msg.textContent = `${st.triangles} triangles · ${fmt.num(st.area, 4)} m² · ` +
        `volume ${fmt.num(st.volume, 6)} m³ · ${st.watertight ? 'watertight' : 'NOT watertight — snappy may leak'}`;
      $('#geo-bounds').value = [...dom.backdrop.min, ...dom.backdrop.max].join(' ');
      toast('STL imported and the box was fitted around it', 'good');
      commit({ write: true });
    } catch (e) { msg.textContent = `import failed: ${e.message}`; toast(e.message, 'bad'); }
  };

  $('#btn-geo-write').onclick = () => writeAndMesh('#btn-geo-write');
  $('#btn-geo-mesh').onclick = () => writeAndMesh('#btn-geo-mesh');
  $('#btn-geo-snappy').onclick = () => writeAndMesh('#btn-geo-snappy');

  // ---------------------------------------------------------------- first paint
  $('#geo-bounds').value = [...dom.backdrop.min, ...dom.backdrop.max].join(' ');
  drawShapes();
  refreshPreview();
  refreshSuggest();
  return { refresh: () => { refreshPreview(); refreshSuggest(); } };
}

function layout(primitives, templates) {
  return `
  <div class="card" style="margin-bottom:16px">
    <div style="display:flex;gap:12px;align-items:center;flex-wrap:wrap">
      <div style="flex:1;min-width:240px">
        <div class="crumb">geometry studio</div>
        <h2 style="font-size:19px;margin:2px 0 4px">Describe the shape, see the mesh</h2>
        <div class="small muted">The picture on the right is built from the same description that
        writes <code class="mono">blockMeshDict</code>, <code class="mono">snappyHexMeshDict</code>
        and the STL surfaces — no separate CAD step to forget.</div>
      </div>
      <span class="chip" id="geo-count">reading…</span>
      <span class="chip" id="geo-countdown"></span>
    </div>
  </div>

  <div class="split" style="margin-bottom:16px;align-items:start">
    <div class="card">
      <h2>1 · The fluid box</h2>
      <p class="sub">The background box the mesher fills. Six numbers: two corners.</p>
      <div class="field"><label>xmin ymin zmin · xmax ymax zmax</label>
        <input id="geo-bounds" class="mono" placeholder="0 0 0  12 4 0.2"></div>
      <div class="btn-row"><button class="btn" id="btn-geo-bounds">Apply box</button></div>
      <div class="field" style="margin-top:12px"><label>Start from a ready-made geometry</label>
        <select id="geo-template">${templates.map((t) =>
          `<option value="${esc(t.id)}">${esc(t.title)}</option>`).join('')}</select>
        <div class="hint">${templates.length ? esc(templates[0].why) : ''}</div></div>
      <button class="btn" id="btn-geo-template">Use this geometry</button>

      <h2 style="margin-top:18px">2 · Obstacles</h2>
      <p class="sub">Each shape is either a <b>solid</b> the fluid flows around, or a
      <b>hole</b> cut out of the box. The order does not matter for simple shapes.</p>
      <div id="geo-shapes"></div>
      <div class="inline" style="margin-top:10px">
        <div class="field" style="flex:1"><label>Add shape</label>
          <select id="geo-addkind"></select></div>
        <button class="btn primary" id="btn-geo-add">Add</button>
      </div>
      <div class="hint">Every shape can also be an STL: drop a CAD export into
      <code class="mono">constant/triSurface/</code> and name it in the snappy dictionary.</div>
      <div class="field" style="margin-top:10px"><label>…or import an STL / CAD export</label>
        <input id="geo-stl" placeholder="C:\cad\bracket.stl  ·  ~/Downloads/wing.stl"></div>
      <button class="btn" id="btn-geo-import">Import STL</button>
      <div class="small muted" id="geo-stl-msg" style="margin-top:6px"></div>
    </div>

    <div class="card">
      <h2>3 · Look at it</h2>
      <div class="btn-row" id="geo-mode" style="margin-bottom:8px"></div>
      <div class="img-tile" style="align-self:flex-start"><img id="geo-preview" alt="geometry preview" style="width:100%;border-radius:8px"></div>
      <div class="inline" style="margin-top:10px;align-items:end">
        <div class="field" style="flex:1"><label>Azimuth</label>
          <input id="geo-az" type="range" min="-180" max="180" step="5" value="-55"></div>
        <div class="field" style="flex:1"><label>Elevation</label>
          <input id="geo-el" type="range" min="-80" max="85" step="5" value="22"></div>
        <div class="btn-row">
          <button class="btn tiny" id="geo-left" title="rotate left">⟲</button>
          <button class="btn tiny" id="geo-right" title="rotate right">⟳</button>
        </div>
      </div>
    </div>
  </div>

  <div class="split" style="margin-bottom:16px;align-items:start">
    <div class="card">
      <h2>4 · Automatic suggestions</h2>
      <p class="sub">Cell size from the smallest detail, refinement level from the budget,
      first-layer thickness from y⁺ — every number with its reason.</p>
      <div class="inline" style="flex-wrap:wrap;gap:8px;margin-bottom:8px">
        <div class="field"><label>Refinement level <b id="geo-level-out">2</b></label>
          <input id="geo-level" type="range" min="0" max="4" step="1" value="2"></div>
        <div class="field"><label>Budget (cells)</label>
          <select id="geo-budget">
            <option value="600000">600 k · laptop</option>
            <option value="2000000">2 M · workstation</option>
            <option value="8000000">8 M · server</option>
          </select></div>
        <div class="field"><label>U (m/s)</label><input id="geo-speed" value="1" size="5"></div>
        <div class="field"><label>ν (m²/s)</label><input id="geo-nu" value="1e-05" size="8"></div>
        <div class="field"><label>target y⁺</label><input id="geo-yplus" value="1" size="4"></div>
        <div class="field"><label>cut-out</label>
          <label class="small"><input id="geo-snappy" type="checkbox" checked> snappyHexMesh</label></div>
      </div>
      <div id="geo-suggest"></div>
    </div>

    <div class="card">
      <h2>5 · Write the dictionaries and mesh it</h2>
      <p class="sub">Same buttons as on the mesh pipeline — here they use the geometry above.</p>
      <div class="btn-row">
        <button class="btn" id="btn-geo-write">Write dictionaries</button>
        <button class="btn primary" id="btn-geo-mesh">Run blockMesh</button>
        <button class="btn" id="btn-geo-snappy">Run snappyHexMesh</button>
      </div>
      <div id="geo-quality" style="margin-top:8px"></div>
      <pre class="log" id="geo-log" style="min-height:150px;margin-top:10px">$ the mesher output appears here</pre>
      <div class="hint">Without OpenFOAM the built-in mesher builds a real polyMesh for the box,
      writes the STL surfaces and reports snappy's estimated cell count — it never claims
      snappy ran.</div>
    </div>
  </div>`;
}
