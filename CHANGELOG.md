# Changelog

All notable changes to **FoamFlow Studio** (the GUI in `gui/`). OpenFOAM v14 itself
is vendored, unmodified, under `OpenFOAM-14/` and has its own release notes.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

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
