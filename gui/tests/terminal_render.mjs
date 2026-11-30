#!/usr/bin/env node
/**
 * Pure-function checks for the terminal renderer in gui/frontend/js/app.js.
 * Runs in jsdom (app.js touches document at import time) but only tests the
 * string functions, so it is fast and deterministic.
 *
 *   node gui/tests/terminal_render.mjs
 */
import { JSDOM } from 'jsdom';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

// tests/ -> gui/ , wherever the checkout is
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dom = new JSDOM(readFileSync(resolve(root, 'frontend/index.html'), 'utf8'), {
  url: 'http://127.0.0.1:8000/', pretendToBeVisual: true,
});
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.localStorage = dom.window.localStorage;
globalThis.location = dom.window.location;
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ ok: true, data: {} }) });
globalThis.WebSocket = class { close() {} };
dom.window.HTMLCanvasElement.prototype.getContext = () => ({
  setTransform() {}, clearRect() {}, fillText() {}, beginPath() {}, moveTo() {}, lineTo() {},
  stroke() {}, fillRect() {}, save() {}, restore() {}, measureText: () => ({ width: 10 }),
  arc() {}, fill() {}, closePath() {}, strokeText() {},
});

const { stripAnsi, tidyTerminal, ERASE } = await import(resolve(root, 'frontend/js/app.js'));

let pass = 0, fail = 0;
function check(name, cond, detail = '') {
  if (cond) { pass += 1; console.log(`  ok   ${name}`); }
  else { fail += 1; console.log(`  FAIL ${name}  [${JSON.stringify(detail).slice(0, 200)}]`); }
}

// the exact banner the pty prints (seen in the 2.0.1 screenshots)
const banner = '\u001b[36mFoamFlow terminal\u001b[0m  (shell)  OpenFOAM 14  cwd=/tmp/ws\n';
check('colour codes are removed', stripAnsi(banner) === 'FoamFlow terminal  (shell)  OpenFOAM 14  cwd=/tmp/ws\n',
      stripAnsi(banner));
check('no ESC characters survive', !stripAnsi(banner).includes('\u001b'));
check('OSC window titles are removed', stripAnsi('\u001b]0;title\u0007hello').trim() === 'hello',
      stripAnsi('\u001b]0;title\u0007hello'));
check('cursor movements are removed', stripAnsi('a\u001b[1;1Hb\u001b[?25l') === 'ab',
      stripAnsi('a\u001b[1;1Hb\u001b[?25l'));
check('clear-display is not treated as a line rewrite', stripAnsi('a\u001b[2Jb') === 'ab',
      stripAnsi('a\u001b[2Jb'));
check('backspaces and bells are removed', stripAnsi('a\u0008\u0007b') === 'ab', JSON.stringify(stripAnsi('a\u0008\u0007b')));

// progress bars: the solver rewrites one line with CR
const progress = 'Time = 0.1\nTime = 0.2\n';
check('ERASE is a private-use marker, not a control char', ERASE === '\uE000', ERASE);
check('CR rewrites the current line', tidyTerminal(stripAnsi('step 1\rstep 2\rstep 3')) === 'step 3',
      tidyTerminal(stripAnsi('step 1\rstep 2\rstep 3')));
check('erase-line clears the rest of the line',
      tidyTerminal(stripAnsi('old text\u001b[Knew')) === 'new', tidyTerminal(stripAnsi('old text\u001b[Knew')));
check('multiple lines are kept in order', tidyTerminal(stripAnsi(progress)) === 'Time = 0.1\nTime = 0.2',
      tidyTerminal(stripAnsi(progress)));
check('trailing blank lines are dropped', tidyTerminal('a\nb\n\n\n') === 'a\nb', tidyTerminal('a\nb\n\n\n'));
check('line count is capped', tidyTerminal('x\n'.repeat(900), 100).split('\n').length === 100, 'cap');

// a real OpenFOAM-style log with colours and a rewrite
const log = '\u001b[32mCreate mesh for time = 0\u001b[0m\n' +
            'Time = 0.001\nsmoothSolver:  Solving for Ux, Initial residual = 1e-3, Final residual = 9e-6\n' +
            'ExecutionTime = 0.42 s  ClockTime = 1 s\n';
const tidy = tidyTerminal(stripAnsi(log));
check('an OpenFOAM log renders as plain text',
      tidy.includes('Create mesh for time = 0') && tidy.includes('Final residual') && !tidy.includes('\u001b'),
      tidy.slice(0, 120));

// ---- output that arrives before the tab is registered must not be lost -------
const { enrollTerminals, state: appState } = await import(resolve(root, 'frontend/js/app.js'));
const early = '\u001b[36mFoamFlow terminal\u001b[0m  (shell)  OpenFOAM 14\r\n';
// deliver it through the real websocket handler (unknown terminal id -> pending)
const { handle } = await import(resolve(root, 'frontend/js/app.js'));
check('output for an unknown shell is accepted', typeof handle === 'function', typeof handle);
if (typeof handle === 'function') {
  handle('term', { terminalId: 'early-shell', data: early });
  appState.terms.set('early-shell', { id: 'early-shell', title: 'shell', buffer: '', alive: true });
  appState.activeTerm = 'early-shell';
  enrollTerminals();
  check('buffered output is attached once the tab exists', (document.getElementById('term').textContent || '')
    .includes('FoamFlow terminal'), document.getElementById('term').textContent.slice(0, 80));
  check('attached output has no escape codes',
    !(document.getElementById('term').textContent || '').includes('\u001b'), 'esc');
}

console.log(`\n${pass}/${pass + fail} terminal renderer checks passed`);
process.exit(fail ? 1 : 0);
