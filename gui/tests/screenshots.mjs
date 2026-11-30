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
const context = await browser.newContext({ viewport: { width: 1440, height: 940 } });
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
  await page.screenshot({ path: `${outDir}/${name}.png` });
  console.log(`${name}.png`);
}

await page.goto(base + '/#home', { waitUntil: 'networkidle' });
await page.waitForTimeout(1500);
await shot('home');
await view('pre');
await shot('pre');
await view('solver');                                // the job above is still running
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
await view('post');
// render a real field and build the timeline so the shot shows results, not buttons
await page.click('#btn-load').catch(() => {});
await page.waitForTimeout(1200);
await page.click('#btn-field').catch(() => {});
await page.waitForTimeout(2500);
await page.click('#btn-timeline').catch(() => {});
await page.waitForTimeout(2000);
await shot('post');

// ---- one dark-theme shot ---------------------------------------------------
const dark = await browser.newContext({ viewport: { width: 1440, height: 940 } });
await dark.addInitScript(() => localStorage.setItem('ff.theme', 'dark'));
const dpage = await dark.newPage();
await dpage.goto(base + '/#home', { waitUntil: 'networkidle' });
await dpage.waitForTimeout(1500);
await dpage.evaluate(() => {
  const tab = document.querySelector('[data-nav="post"]');
  if (tab) tab.click();
});
await dpage.waitForTimeout(1800);
await dpage.click('#btn-field').catch(() => {});
await dpage.waitForTimeout(2500);
await dpage.screenshot({ path: `${outDir}/post-dark.png` });
console.log('post-dark.png');

await browser.close();
if (errors.length) {
  console.error(`${errors.length} console error(s):`);
  for (const e of errors.slice(0, 5)) console.error('  ' + e);
  process.exit(1);
}
console.log(`screenshots written to ${outDir}`);
