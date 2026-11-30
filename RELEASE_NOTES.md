# FoamFlow Studio 2.0.1 — desktop GUI for OpenFOAM v14

The first release you can **install as a Linux application** — and the first one
hardened for machines that are not a single-user sandbox.

> OpenFOAM v14 is not bundled in the packages. The GUI builds the vendored
> `OpenFOAM-14/` sources from its own Install page, or uses an existing
> installation it finds. A machine with only Python gets a complete demo mode
> (a real Taylor–Green solver writing real OpenFOAM files), clearly labelled DEMO.

## Downloads

| Artifact | Size | Install |
|---|---|---|
| `foamflow-studio_2.0.1_all.deb` | ~0.2 MB | `sudo apt install ./foamflow-studio_2.0.1_all.deb` → start **FoamFlow Studio** from the applications menu |
| `FoamFlow-Studio-2.0.1-x86_64.AppImage` | ~0.2 MB | `chmod +x` and run — nothing to install |
| `foamflow-studio-2.0.1.tar.gz` | ~0.2 MB | `tar xzf … && ./foamflow-studio-2.0.1/install.sh` → `~/.local/bin/foamflow` (no root) |
| `foamflow_studio-2.0.1-py3-none-any.whl` | ~0.15 MB | `pip install 'foamflow-studio[full]'` → `foamflow` |

Verify with `sha256sum -c SHA256SUMS`.

**First run without FastAPI** — the launcher prepares a private Python environment
once (`~/.local/share/foamflow-studio/.venv`, ~2 MB, no root) if the system Python
lacks the two server packages. Package-managed machines set
`FOAMFLOW_NO_AUTOINSTALL=1` and install `python3-fastapi`.

**Recommended companions** (the app runs without them and tells you what is missing):
`python3-numpy python3-pandas python3-matplotlib python3-sklearn python3-gi gir1.2-webkit2-4.1`.
The last two give the **native window**; without them `foamflow` opens your browser.

## What the app does

* **Install** — probes the machine, prints the exact `apt`/`dnf` commands, then
  compiles the vendored OpenFOAM v14 with `./Allwmake`, output streamed live.
* **Pre-process** — create a case from any bundled tutorial, edit `controlDict`,
  `blockMeshDict`, `decomposeParDict` and every boundary condition in the browser;
  run `blockMesh`, `snappyHexMesh`, `checkMesh`, `decomposePar` as real jobs.
* **Solve** — `foamRun` (v14 solver modules) or a legacy solver, serial or
  `decomposePar` + `mpirun -parallel`, with live residuals, continuity, Courant
  number, kinetic energy, progress, log console and a **real terminal** (a pty)
  inside the case directory.
* **Post-process** — residual plots, field maps, time animation, forces, probes,
  `postProcessing/` reader, CSV dataset, standalone HTML report.
* **Automation** — Python scripts for post-processing, sweeps, watchdogs and
  dataset building; run them from the GUI.
* **Predict** — train a small model on your own runs, predict an outcome from the
  first iterations, with cross-validated scores and an honest sample-size warning.
* **Learn** — seven guided tours (including “is this real or a demo?”), a glossary
  and a map of the OpenFOAM v14 source tree.

## Highlights in 2.0

* Installable desktop packages with menu entry, AppStream metadata and icons.
* Desktop shell: private window, private workspace, per-launch access token,
  single instance, clean shutdown of every process it started.
* Parallel runs now **merge themselves** (`reconstructPar` runs as its own visible
  job when the solver exits successfully).
* One-click function objects (forces, probes, field min/max, y+) that actually get
  loaded — `controlDict` gains `#include "functions"`.
* Science stack is optional: a slim install still serves the UI, demo solver,
  live charts and post-processing tables.
* Security hardening, found by an adversarial audit that ships with the repo:
  cross-site POSTs (CSRF) and DNS-rebinding `Host` headers refused, symlink escapes
  in the file API fixed, body/paste size limits, optional shared-secret mode with
  CSP and `X-Frame-Options`, no absolute paths in error responses.
* Terminal tabs capped at 8 live shells; dead tabs closed.

## Verification (all run in CI)

```
44 API checks            python3 gui/selftest.py          (55 against a stand-in OpenFOAM)
25 UI checks             node gui/smoke_ui.mjs
11 terminal checks       python3 gui/smoke_terminal.py
 9 front-end renders     node gui/smoke_frontend.mjs
33 security checks       python3 gui/tests/security_audit.py
27 release checks        python3 gui/tests/test_release.py --all
```

## From 2.0.0 to 2.0.1

* The `.deb`/tarball no longer die with `ModuleNotFoundError: fastapi` on a clean
  machine — the launcher bootstraps a private environment and re-execs.
* `foamflow --log-level debug` for tracing; CI is green (GUI suite + packaging job).

## Known limitations

* Linux x86-64 is the target. The Python code is portable; the window path needs
  WebKitGTK (Linux), WKWebView (macOS) or EdgeChromium (Windows) through pywebview.
* The GUI shows 2-D field maps from native OpenFOAM data; 3-D publication rendering
  stays with ParaView (the Tools page launches `paraFoam`).
* The ML predictor is a teaching tool, not a surrogate-model platform: it needs
  ≥ 3 finished runs and says so.
* Building OpenFOAM needs `cmake`, `flex`, `bison` and MPI on the machine; the
  Install page refuses to pretend otherwise and shows the `apt-get` line.
