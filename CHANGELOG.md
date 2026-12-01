# Changelog

All notable changes to **FoamFlow Studio** (the GUI in `gui/`). OpenFOAM v14 itself
is vendored, unmodified, under `OpenFOAM-14/` and has its own release notes.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [2.0.3] — 2026-11-30

### Added

- **Geometry studio** (Prepare). Backdrop box, six primitive types with add/cut-out
  semantics, STL import (measured: triangles, area, volume, watertight yes/no, box
  fitted around it), three preview modes, an orbitable 3-D view, live volume →
  cell estimation, and the auto-suggested cell size / refinement level / first-layer
  thickness with the reason printed next to every number. `blockMesh` and
  `snappyHexMesh` are started from the same panel, and the log states the plan that
  was actually meshed.
- **AI analysis on Post-process.** One button, six plain-language verdicts —
  convergence, mesh, field statistics, forces, y⁺, run family — each carrying a
  confidence and a caveat, plus field super-resolution and a residual-anomaly scan.
  Source: `gui/backend/analysis.py`.
- **Live forecast during a solve.** A strip under the residual plot projects this
  run's own residuals ("will converge", "converged / steady", "residuals are rising")
  with iterations and seconds to target, fed by a websocket prediction channel.
  Trend-based (`gui/backend/predict.py`), so an oscillating transient is never
  reported as divergence.
- **Model zoo on Predict.** Local, explainable models (runtime, y⁺, drag prior,
  field upscaling) and Hugging Face / ONNX models, with the licence, the backend it
  needs and the exact `pip install` line when that backend is missing. Nothing is
  downloaded at import; hub models are labelled "not validated on your data".
- **Windows and macOS builds.** `…-windows-x64.zip` + a per-user `.msi`
  (PyInstaller + harvested WiX source, Start-menu and desktop shortcuts), and a
  macOS `.app` → zip/dmg script. Built in CI on `windows-2022`; the frozen exe is
  started and must answer `/api/health` before anything is uploaded.
- **The Windows build could not start.** `gui/backend/terminal.py` did
  `import pty` at module scope — no such module on Windows — so the release job's
  first smoke test died before the page was ever served. The import is guarded and
  the terminal falls back to `cmd.exe` on plain pipes. `runner.stop()` also used
  `os.getpgid`/`signal.SIGKILL`, which Windows lacks; "Stop" would have raised
  AttributeError (not the OSError it caught) instead of stopping the solver.
  `gui/tests/windows_import_audit.py` now imports the whole backend with every
  POSIX-only module blocked and greps the code (comments and docstrings excluded)
  for unguarded POSIX calls, so this class of failure is caught on Linux in CI.
- **Merging stderr aborted the Windows build.** The release step pipes the build
  script through `Tee-Object` with `*>&1`, and Windows PowerShell 5.1 turns any
  stderr line from a native command into a terminating error under
  `$ErrorActionPreference = "Stop"` — pip's chatter ended the job before
  PyInstaller started. The script now handles each native command's output
  explicitly and checks `$LASTEXITCODE`, and PyInstaller gets an absolute icon
  path instead of one relative to a working directory it does not promise.
- **The release publisher was given globs that match nothing.** `dist/*.AppDir.tar.gz`
  is never produced, and a missing Windows zip/MSI made two more patterns empty;
  `softprops/action-gh-release` fails the step outright in that case. The file list
  is now built from the artifacts that actually exist, with a guard that refuses to
  publish a release containing only `SHA256SUMS`.
- **Windows says "unrecognized app".** The exe and MSI are unsigned, so SmartScreen
  blocks the first launch behind *More info* → *Run anyway*. That is a reputation
  statement about the publisher, not a virus report, and it is now stated in
  `RELEASE_NOTES.md` and `docs/PACKAGING.md` with the three real options (install
  anyway after checking `SHA256SUMS`, install from PyPI, or sign). The build accepts
  an optional Authenticode certificate through `FOAMFLOW_WIN_CERT_BASE64` /
  `FOAMFLOW_WIN_CERT_PASSWORD`: with the secrets set, the exe, the MSI and the zip are
  signed with `signtool` and a DigiCert timestamp; unset, the build is unchanged.
- **Windows says "unrecognized app" and that is expected.** The exe and the MSI are
  unsigned, so SmartScreen reports an unrecognized publisher — the same dialog a newly
  signed publisher gets until its certificate earns reputation. `RELEASE_NOTES.md` and
  `docs/PACKAGING.md` now give the exact steps (verify with `certutil`, `Unblock-File`,
  *More info* → *Run anyway*) and what to do when a machine policy blocks it. The exe
  also gains a version resource (product, version, company) generated from
  `version.py`, a failed signature now fails the build instead of shipping an unsigned
  file, and the zip is no longer "signed" — a zip has nothing to sign.
- **The release notes named a file that never existed.** The Windows zip is built as
  `foamflow-studio-2.0.3-win64.zip` but the notes offered
  `FoamFlow-Studio-2.0.3-windows-x64.zip`. The notes are corrected and
  `packaging_audit.py` now checks every advertised asset name against the version.
- **The Windows installers were built and then dropped.** The Linux job published the
  release while the Windows job was still freezing and had nothing of its own to
  attach, so the zip and MSI never made it onto the release; the Linux publisher also
  lists `files:` as globs, so its own `upload-files.txt` was uploaded as an asset.
  Publishing is now a third job that waits for both builds and uploads the downloaded
  artifacts, and both build jobs do one thing each.
- **The frozen Windows app answered 500s.** `subprocess.run(text=True)` and 24
  `Path.read_text()` calls decoded with the machine's code page, so on Windows the
  first non-ASCII byte from `git`/`bash` raised `UnicodeDecodeError` and `/api/version`
  returned `{"ok": false}`. Child processes are now decoded as UTF-8 (`errors="replace"`
  via `config.SUBPROCESS_TEXT`) and every read names its encoding. The Windows
  portability audit checks both rules, and the release job prints the frozen app's
  own stdout/stderr when its health check fails — that is how this was found.
- **The MSI could never link.** `foamflow.wxs` declared the desktop shortcut's
  `Component` with a `Directory` attribute while nesting it inside a `Directory`
  element, and WiX rejects that (CNDL0062) — `candle` produced no `.wixobj`, so the
  build failed with a misleading "light.exe failed". The desktop folder is now
  declared once, under `ProgramMenuFolder`, and the build script checks `heat`,
  both `candle` runs and `light`, including the files they should have written.
- **The Windows freeze never had a working spec.** `foamflow-win.spec` computed the
  repo as `Path(SPECPATH).parents[3]`, one level above the checkout, so its own
  "front-end not found" assert failed before PyInstaller started; and the build
  script called `py -m PyInstaller` while the runner installs the dependencies
  with `python`. Both are fixed, and `packaging_audit.py` now checks the spec's
  repo depth and rejects `py -m` in the build script. The Windows build log is
  uploaded as an artifact so a failure is never opaque again.
- **The MSI was built into the source folder.** `light.exe` ran after
  `Push-Location $PSScriptRoot` but was given a repo-relative `-out`, so the MSI
  landed in `gui/packaging/windows/` while `dist/windows/` stayed empty and the
  checksum step found nothing — the job failed after WiX had exited 0. Every
  tool target is now absolute and a missing file is a hard error.
- **Windows packaging fixes found without Windows.** The `.bat` launcher set
  `FOAMFLOW_WORKSPACE`, but the backend reads `FOAMGUI_WORKSPACE`, so the
  `%LOCALAPPDATA%` workspace override was ignored; both MSI shortcuts pointed at
  `foamflow.exe` while the build produces `FoamFlow Studio.exe`. Both fixed, the
  names now agree across the spec, the zip, the `.bat`, the `.ini` and the MSI, and
  `gui/tests/packaging_audit.py` (run in CI) checks exactly this class of mistake
  on Linux.
- **Tools → This machine.** Platform, Python, window toolkit, OpenFOAM and
  workspace/disk report with actionable hints — including the honest note that
  OpenFOAM has no native Windows build and WSL2 is the way.

### Fixed

- **Every whole number in the app lost its trailing zeros.** `fmt.num()` trimmed
  `0+$` from the *whole* fixed string, so `fmt.num(1080, 0)` printed `108` — cell
  counts, iteration counts and budgets were wrong by a factor of ten whenever a
  number ended in zeros. The geometry studio's "blockMesh: 108 cells" next to a
  1,080-cell mesh is how it surfaced. `check_frontend.py` now asserts the
  formatting of six representative numbers, so the check fails if it comes back.
- **The geometry studio died on start-up** with a `ReferenceError` (a variable
  referenced outside the one function that had it), leaving an empty shape picker
  and dead buttons while still "rendering". Found by reading the screenshot CI
  produced; `smoke_frontend.mjs` now clicks into the studio and asserts the shape
  list, the preview bitmap, the suggestion table and a cell estimate.
- **The mesher built a different mesh from the one on screen.** blockMesh re-read a
  stale `system/blockMeshDict` (40 × 40 × 1) while the suggestion pane promised
  260 × 130 × 1; the mesh route now always writes the dictionary from the domain it
  was given, and the smoke test fails when the suggested and the meshed cell counts
  disagree.
- **The forecaster reported a flat transient as divergence.** Least squares over
  the whole history extrapolated a straight log-line through residuals oscillating
  around a floor and told the user to stop a perfectly healthy run. It now fits a
  window, has a flat band, and says "converged / steady (that is the goal in a
  transient run)".
- **The live forecast called a run in its final, healthy state "rising".** The demo's
  Ux residual reaches its floor and then breathes up ~16 %; with a 0.02-decade flat
  band that counted as divergence, so a finished 200-step run was told to "stop it
  and reduce deltaT". A residual below 1e-2 now gets a 0.12-decade band (the floor
  breathing), a genuine blow-up and a large rising residual are still named.
- **"Iterations left" was meaningless for transient runs** — the axis came from
  simulation time. The forecast uses the iteration/step column when it exists.
- `POST /api/predict/watch/{job}` returned a second watcher that doubled the
  websocket traffic; watchers are now keyed by job.
- The forecast strip said "waiting for residuals" forever if a run ended before it
  produced 12 samples; it now says "run finished" and explains why there is no
  forecast.
- **The demo solver's residuals were not residuals.** It reported the raw
  imbalance of the discrete equations (units of m/s² and p/m²), so the pressure
  "residual" sat at 4.18 forever and the analysis compared it with 1e-4 — a
  meaningless ratio. They are now normalised the way OpenFOAM reports them
  (imbalance ÷ the size of the terms), and the analysis distinguishes four states
  that used to collapse into "stalled": *converging* (still falling), *settled*
  (fell a decade or more and levelled off — the goal), *at floor* (flat and small
  from the first sample: not iterated) and *stalled* (flat and still large, i.e.
  the run has stopped converging). The demo solver imposes pressure exactly, so
  its `p`, `continuity` and `ke` columns are monitors, not iterates — they are now
  labelled "at floor (demo monitor)" instead of "stalled" in red. Live forecasts and
  screenshots agree with it.
- **The demo solver and the GUI disagreed about the mesh.** The demo solver wrote
  one field value per cell of its own 48 × 48 grid but kept whatever polyMesh the
  geometry studio had built, so after re-meshing (1,080 cells) the fields still had
  2,304 values and the field pane, the timeline and the field-statistics card all
  indexed past the end of the array. The solver now rewrites the mesh to match its
  own grid and says so in the log, and `dumps` refuses a mismatched field with a
  sentence that names the cause instead of an index error.
- Post-process says "create a case first" instead of requesting
  `undefined/analysis`, and Prepare falls back to the first real case when the
  remembered case was deleted.

## [2.0.2] — 2026-11-30

### Fixed

- **Field maps on a machine without scipy.** The nearest-cell sampler fell back to an
  uncached broadcast over *pixels × cells* and asked for **19.8 GiB** on the default
  900 × 640 canvas — the Post-process page answered with "Unable to allocate" instead
  of a picture. The fallback now works in 400 000-distance chunks (peak ≈ 6 MB) and,
  without a KD-tree, samples every fourth pixel and repeats the result: a
  nearest-cell map is piecewise constant, so 0.9 s instead of OOM. `render_field`
  also keeps a fixed pixel budget and reshapes its samples explicitly.
- **The tab strip no longer hides a page.** Below 1560 px the secondary status pills
  step aside so all nine tabs keep their words; below 1180 px the emoji go and the
  words stay; the icons return only under 780 px. `Tools` was previously pushed off
  the edge of a 1280 px window.
- The timeline strip scrolls inside 260 px instead of pushing the terminal dock
  off-screen on long runs.

### Changed

- `.deb` Recommends `python3-scipy`; `[full]` is documented as what the desktop app
  wants (charts, field maps, ML).
- README screenshots are taken at 1600 × 1000 in light **and** dark themes, after the
  app has actually rendered the field map and the frame strip.

## [2.0.1] — 2026-11-30

### Fixed

- **First run on a machine without FastAPI.** The `.deb` and the tarball run on the
  system Python, which on a fresh Ubuntu has neither FastAPI nor uvicorn. The
  launcher used to die with `ModuleNotFoundError`; it now creates a private
  environment (`~/.local/share/foamflow-studio/.venv`) once, installs the two server
  packages there and re-execs itself. `FOAMFLOW_NO_AUTOINSTALL=1` disables the
  bootstrap for package-managed systems (`python3-fastapi` is what the `.deb`
  recommends).
- `foamflow --log-level` (and `FOAMFLOW_LOG`) to reproduce a problem with tracing.
- CI: the packaging job installs the wheel with its dependencies like a user does,
  checks `/api/system/status`, uploads artifacts even on failure, and the release
  test prints the launcher log whenever a start fails. Both CI jobs are now green.

## [2.0.0] — 2026-11-30

First release that can be installed as a Linux application.

### Added

- **Installable packages** — `.deb` (`apt install ./foamflow-studio_2.0.0_all.deb`),
  portable no-root tarball with `install.sh`, AppDir (→ AppImage with `appimagetool`),
  and a pip wheel (`pip install foamflow-studio`). Desktop entry, AppStream metadata
  and a six-size icon set are included.
- **`foamflow` launcher** — a window when a WebKitGTK toolkit is present, otherwise
  the browser; `--serve`, `--diagnose`, `--workspace`, `--token`, free-port search.
- **Desktop shell** (`gui/desktop/desktop.py`) — private window, single-instance
  lock, remembered window size, per-launch access token injected into the page,
  clean shutdown of every solver and terminal.
- **Version surface** — `/api/health` (probe-free liveness), `/api/version`,
  `/api/releases`, and a version pill in the header that opens “what’s new”.
- **Automatic `reconstructPar`** after a successful parallel run, as its own
  visible job (the solver log says so).
- **Guided tours** for function objects ("I want the numbers, not just pictures")
  and for telling real runs from demo runs.
- **Verification suite** grows to: 44 API checks (55 against a stand-in OpenFOAM),
  25 UI checks, 11 terminal checks, 9 front-end renders, 33 security checks and
  27 release-artifact checks.
- `gui/tests/security_audit.py`, `gui/tests/test_release.py`,
  `gui/packaging/build_release.py`, GitHub Actions CI (`.github/workflows/ci.yml`).

### Changed

- The scientific stack (numpy/pandas/matplotlib/scikit-learn) is now **optional**:
  a slim install still serves the UI, the demo solver, live charts and
  post-processing tables; only mesh/field rendering and ML ask for the extras.
- Workspace defaults to `~/.local/share/foamflow-studio` for installed copies,
  `gui/workspace` in a checkout (`FOAMGUI_WORKSPACE` still wins).
- Terminal shells are capped at 8 live processes; dead tabs are closed.
- `controlDict` is only given `#include "functions"` through one corrected helper.

### Fixed

- **Security**: cross-site POSTs (CSRF) and DNS-rebinding `Host` headers are
  refused; `/api/file` and `/api/run/file` resolve symlinks before the workspace
  containment test (a planted link could read `/etc/passwd`); request bodies are
  capped at 8 MB and terminal pastes at 64 KB; 500 responses no longer leak
  absolute workspace paths; optional shared-secret mode with CSP.
- Function objects silently never ran when `controlDict` had no include.
- Terminal tabs leaked bash processes for the lifetime of the server.

## [1.0.0] — 2026-11-30

First working GUI: nine pages (Home, Install, Pre-process, Solver, Post-process,
Automation, Predict, Learn, Tools), live websocket monitoring, a real pty terminal,
Python automation scripts, an ML predictor with a numpy fallback, an HTML report
writer, and the complete OpenFOAM v14 + ThirdParty-14 source vendored in-tree.
