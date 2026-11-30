#!/usr/bin/env node
/**
 * Take the README screenshots from a live server, using a real Chromium.
 *
 *   node gui/tests/screenshots.mjs [baseUrl] [outDir]
 *
 * Needs playwright + chromium (`npx playwright install chromium`); this is what
 * the "screenshots" CI job runs. It fails loudly if the browser is missing so a
 * release never ships a README with broken image links.
 */
import { chromium } from 'playwright';
import { mkdirSync } from 'node:fs';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const base = (process.argv[2] || 'http://127.0.0.1:8000').replace(/\/$/, '');
const outDir = process.argv[3] || resolve(dirname(fileURLToPath(import.meta.url)), '../../docs/screenshots');
mkdirSync(outDir, { recursive: true });

const pages = [
  ['home', '#home'],
  ['pre', '#pre'],
  ['solver', '#solver'],
  ['post', '#post'],
  ['install', '#install'],
  ['learn', '#learn'],
];

const browser = await chromium.launch({ args: ['--no-sandbox'] });
const page = await browser.newPage({ viewport: { width: 1440, height: 940 } });
const errors = [];
page.on('pageerror', (e) => errors.push(String(e)));
page.on('console', (m) => { if (m.type() === 'error') errors.push(m.text()); });

for (const [name, hash] of pages) {
  await page.goto(`${base}/${hash}`, { waitUntil: 'networkidle' });
  await page.waitForTimeout(1500);              // let the views fetch their data
  await page.screenshot({ path: `${outDir}/${name}.png` });
  console.log(`${name}.png`);
}

// one dark-theme shot for the README
await page.evaluate(() => { document.documentElement.dataset.theme = 'dark'; });
await page.goto(`${base}/#solver`, { waitUntil: 'networkidle' });
await page.waitForTimeout(1200);
await page.screenshot({ path: `${outDir}/solver-dark.png` });
console.log('solver-dark.png');

await browser.close();
if (errors.length) {
  console.error(`${errors.length} console error(s):`);
  for (const e of errors.slice(0, 5)) console.error('  ' + e);
  process.exit(1);
}
console.log(`screenshots written to ${outDir}`);
