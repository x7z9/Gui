#!/usr/bin/env node
/**
 * Take the README screenshots from a live server, using a real Chromium.
 *
 *   node gui/tests/screenshots.mjs [baseUrl] [outDir]
 *
 * The script drives the app like a user: it creates a demo case through the API,
 * starts a solve, shoots the Solver page *while it runs* (live charts), waits for
 * the run to finish, then shoots Post-process (real time directories).
 *
 * Needs playwright + chromium (`npx playwright install --with-deps chromium`);
 * this is what the "README screenshots" CI job runs.
 */
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const base = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const outDir = process.argv[3] || resolve(dirname(fileURLToPath(import.meta.url)), '../../docs/screenshots');
const CASE = 'screenshotCase';
const written = [];
mkdirSync(outDir, { recursive: true });

async function api(path, body) {
  const res = await fetch(base + path, body === undefined ? {} : {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return res.json().catch(() => ({ ok: false }));
}

async function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

// ---- arrange a case and a running solve ------------------------------------
const cases = await api('/api/cases');
const list = Array.isArray(cases.data) ? cases.data : [];
if (!list.some((c) => c.name === CASE)) {
  const made = await api('/api/cases', { kind: 'preview', name: CASE });
  if (!made.ok) console.warn('could not create the case:', made.error);
}
const started = await api('/api/run/start', { case: CASE, demo: true });
const job = started?.data?.id;
console.log(`case ${CASE}, job ${job || '(none)'}`);
await sleep(2500);                                  // let the solver write a few steps

const browser = await chromium.launch({ args: ['--no-sandbox'] });
// 1600 px is where the full tab labels live, so the gallery shows the app as a
// desktop user sees it rather than its narrowest layout.
const context = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
const page = await context.newPage();
const errors = [];
page.on('pageerror', (e) => errors.push(String(e)));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

/** Navigate through the app's own router (a hash-only goto does not re-render). */
async function view(name) {
  await page.evaluate((n) => {
    const tab = document.querySelector(`[data-nav="${n}"]`);
    if (tab) tab.click(); else location.hash = `#${n}`;
  }, name);
  await page.waitForTimeout(1800);
}

async function shot(name) {
  try {
    await page.screenshot({ path: `${outDir}/${name}.png` });
    written.push(`${name}.png`);
    console.log(`${name}.png`);
  } catch (err) {
    console.error(`could not shoot ${name}: ${err.message}`);
  }
}

/** Wait until the post-process panes hold real results, not a spinner or an error. */
async function waitForResults(scope = page, selector = '#field-wrap img, #time-wrap img', ms = 120000) {
  try {
    await scope.waitForSelector(selector, { timeout: ms });
    return true;
  } catch {
    const text = await scope.locator('#field-wrap, #time-wrap').first().innerText().catch(() => '');
    console.warn(`results did not render in ${ms / 1000}s: ${text.slice(0, 160)}`);
    return false;
  }
}

/** Click only if the control exists; never let one missing button abort the run. */
async function press(selector, wait = 1500) {
  const el = page.locator(selector);
  if (await el.count()) {
    await el.first().click({ timeout: 5000 }).catch((e) => console.warn(`click ${selector}: ${e.message.split('\n')[0]}`));
  } else {
    console.warn(`no ${selector} on this page`);
  }
  await page.waitForTimeout(wait);
}

await page.goto(base + '/#home', { waitUntil: 'networkidle' });
await page.waitForTimeout(1500);
await shot('home');
await view('pre');
await shot('pre');
await view('solver');                                // the job above is still running
// The forecast strip is the point of this page, so wait until it has a verdict
// instead of shooting a "waiting for residuals" placeholder into the README.
for (let i = 0; i < 80; i += 1) {
  const text = await page.locator('#fc-verdict').innerText().catch(() => '');
  if (text && !/waiting|learning/i.test(text)) break;
  await sleep(1000);
}
console.log('forecast:', (await page.locator('#fc-verdict').innerText().catch(() => '')).slice(0, 90));
await shot('solver');
await view('install');
await shot('install');
await view('learn');
await shot('learn');

// ---- wait for the solve to finish, then show real post-processing ----------
if (job) {
  for (let i = 0; i < 120; i += 1) {
    const s = await api(`/api/run/${job}`);
    const status = s?.data?.status;
    if (status && !['running', 'starting', 'stopping'].includes(status)) break;
    await sleep(1000);
  }
}
// the demo solver writes its polyMesh and time directories a moment after start
for (let i = 0; i < 60; i += 1) {
  const r = await api(`/api/case/${CASE}`);
  if (r?.data?.has_mesh && (r.data.times || []).length > 2) break;
  await sleep(1000);
}
// ---- the geometry studio: a real preview, a real suggestion, a real mesh ----
// On its OWN case. Re-meshing the case that already holds results is a legitimate
// action, but then the fields no longer match the polyMesh — and this script must
// not do that to the case whose results the rest of the gallery shows.
const geoCase = `${CASE}Geo`;
const geoList = (await api('/api/cases')).data || [];
if (!geoList.some((c) => c.name === geoCase)) {
  await api('/api/cases', { kind: 'preview', name: geoCase, description: 'geometry studio' });
}
await view('pre');
await page.waitForTimeout(1200);
await page.evaluate((name) => {
  const pick = document.querySelector('#casepick');
  if (!pick) return;
  const opt = [...pick.options].find((o) => o.value === name);
  if (opt) { pick.value = opt.value; pick.dispatchEvent(new Event('change', { bubbles: true })); }
}, geoCase);
await press('#btn-use', 2000);
await press('#btn-geo-open', 1200);
await press('#btn-geo-mesh', 0);
for (let i = 0; i < 40; i += 1) {                  // wait for the preview bitmap
  const has = await page.locator('#geo-preview').evaluate((el) => el.complete && el.naturalWidth > 100)
    .catch(() => false);
  if (has) break;
  await sleep(500);
}
await page.waitForTimeout(800);
if (!(await page.locator('#geo-preview').evaluate((el) => el.complete && el.naturalWidth > 100).catch(() => false))) {
  console.error('geometry preview never rendered');
  process.exitCode = 1;
}
// the studio is tall: frame the 3-D preview and the suggestion table together
await page.evaluate(() => {
  const sug = document.querySelector('#geo-suggest');
  if (!sug) return;
  const y = sug.getBoundingClientRect().top + window.scrollY - 470;
  window.scrollTo(0, Math.max(0, y));
});
await page.waitForTimeout(600);
await shot('geometry');

// render a real field and build the timeline so the shot shows results, not buttons
await view('post');
// Post defaults to the first case in the workspace, which may be an unmeshed
// folder from an earlier run — pick the case this script actually solved.
await page.evaluate((name) => {
  const sel = document.querySelector('#case');
  if (!sel) return;
  const opt = [...sel.options].find((o) => o.value === name || o.textContent.trim() === name);
  if (opt) { sel.value = opt.value; sel.dispatchEvent(new Event('change', { bubbles: true })); }
}, CASE);
await page.waitForTimeout(1200);
if (job) {
  await page.locator('#run').selectOption(String(job)).catch(() => console.warn('could not select the run'));
  await page.waitForTimeout(600);
}
await press('#btn-load', 1500);
await press('#btn-field', 0);
await waitForResults(page, '#field-wrap img');       // the renderer on a slow CI box
await press('#btn-timeline', 0);
await waitForResults(page, '#time-wrap img');
await press('#btn-ai', 0);                            // AI analysis cards
await page.waitForSelector('.ai-card', { timeout: 90000 }).catch(() => console.warn('no AI cards'));
await page.waitForFunction(() => document.querySelectorAll('.ai-card').length >= 6,
  null, { timeout: 60000 }).catch(() => console.warn('fewer than six AI cards'));
await page.waitForTimeout(600);
await shot('post');

// ---- Predict (model zoo) and Tools (this machine) ---------------------------
await view('ml');
await page.waitForTimeout(1500);
await press('#btn-zoo-load', 0);
await page.waitForSelector('#zoo-wrap table', { timeout: 60000 }).catch(() => console.warn('model zoo did not render'));
await page.waitForTimeout(800);
await page.locator('#zoo-wrap').scrollIntoViewIfNeeded().catch(() => {});
await page.waitForTimeout(500);
await shot('predict');

await view('tools');
await page.waitForTimeout(1200);
await press('#btn-diagnose', 0);
await page.waitForFunction(() => {
  const el = document.querySelector('#diag-log');
  return el && el.textContent.trim().length > 40;
}, null, { timeout: 30000 }).catch(() => console.warn('diagnose produced nothing'));
await page.waitForTimeout(600);
await shot('tools');

// ---- one dark-theme shot ---------------------------------------------------
const dark = await browser.newContext({ viewport: { width: 1600, height: 1000 } });
await dark.addInitScript(() => localStorage.setItem('ff.theme', 'dark'));
const dpage = await dark.newPage();
await dpage.goto(base + '/#home', { waitUntil: 'networkidle' });
await dpage.waitForTimeout(1500);
await dpage.evaluate(() => {
  const tab = document.querySelector('[data-nav="post"]');
  if (tab) tab.click();
});
await dpage.waitForTimeout(1800);
if (await dpage.locator('#btn-field').count()) {
  await dpage.locator('#btn-field').first().click({ timeout: 5000 }).catch(() => {});
}
await waitForResults(dpage, '#field-wrap img');
if (await dpage.locator('#btn-timeline').count()) {
  await dpage.locator('#btn-timeline').first().click({ timeout: 5000 }).catch(() => {});
}
await waitForResults(dpage, '#time-wrap img');
await dpage.waitForTimeout(800);
await dpage.screenshot({ path: `${outDir}/post-dark.png` });
written.push('post-dark.png');
console.log('post-dark.png');

await browser.close();
if (errors.length) {
  // console noise is reported but does not invalidate the images
  console.error(`${errors.length} console message(s) while shooting:`);
  for (const e of errors.slice(0, 8)) console.error('  ' + e);
}
const missing = ['home', 'pre', 'solver', 'install', 'learn', 'geometry', 'post', 'predict', 'tools', 'post-dark']
  .filter((n) => !written.includes(`${n}.png`));
if (missing.length) {
  console.error(`missing screenshots: ${missing.join(', ')}`);
  process.exit(1);                       // no images is a real failure
}
console.log(`${written.length} screenshots written to ${outDir}`);
