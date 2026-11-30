# FoamFlow Studio — a desktop GUI for OpenFOAM v14

[![CI](https://github.com/x7z9/Gui/actions/workflows/ci.yml/badge.svg)](https://github.com/x7z9/Gui/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/x7z9/Gui?include_prereleases&sort=semver)](https://github.com/x7z9/Gui/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Linux%20x86__64-informational)](#installing-on-linux)

A **desktop application** (and a browser app — same code) for the OpenFOAM v14
sources vendored in this repository. Install it from the
[releases page](https://github.com/x7z9/Gui/releases), or run it from a checkout.
It covers the whole workflow a CFD engineer actually performs, and every button
is wired to a real program:

| Step | Page | What really happens |
|---|---|---|
| 1. Install | **Install** | Probes the machine, shows the exact `apt`/`dnf` commands for the build dependencies, ParaView, Python and gmsh, then compiles the vendored `OpenFOAM-14/` with `./Allwmake` — output streamed live. |
| 2. Prepare | **Pre-process** | Copies any of the ~250 tutorial cases out of `OpenFOAM-14/tutorials/`, or builds a fresh preview case. Edit `controlDict`, solver module, `blockMeshDict`, `decomposeParDict` and every boundary condition; browse and edit any dictionary in the browser. |
| 3. Mesh | **Pre-process** | `blockMesh`, `snappyHexMesh`, `checkMesh`, `createPatch`, `decomposePar` … run as real jobs with streamed logs. |
| 4. Solve | **Solver** | `foamRun` (solver modules) or a legacy solver, serial or `decomposePar`+`mpirun -parallel`, with live residuals, continuity, Courant number, kinetic energy, progress bar, log console and a terminal you can type into *while it runs*. Stop, `reconstructPar`, `foamToVTK`. |
| 5. Look | **Post-process** | Residual plots, field maps (magnitude / components), time animation, force and function-object readers, dataset CSV, standalone HTML report, CSV per run. |
| 5b. History | **Pre-process → function objects** | One-click physics presets and function objects (forces, probes, `fieldMinMax`, `yPlus`, residuals) — the solver writes them into `postProcessing/` and the GUI reads them back. |
| 6. Automate | **Automation** | Ready-made Python scripts (`postprocess.py`, `full_pipeline.py`, `sweep.py`, `watch_run.py`) plus a raw-command runner and an interactive terminal. |
| 7. Predict | **Predict** | Trains a model on your own finished runs and predicts outcomes / early stopping, with cross-validated scores and an honest caveat about sample size. |
| 8. Learn | **Learn** | Seven guided tours (first simulation, own geometry, run faster, Python & ML, reporting, reading the history, real-vs-demo), a glossary, and a map of the OpenFOAM source tree (`docs/STRUCTURE-OpenFOAM-14.md`). |
| — | **Tools** | Environment report, any OpenFOAM utility, any shell command, workspace browser. |

Everything is one FastAPI process serving a static ES-module front-end, so there
is no build step and no Node dependency at run time.

**No terminal window is ever needed** — but there *is* one, docked at the bottom of
every page (`Ctrl+``), backed by a real pty, so you can type `foamRun`, `ls`,
`tail -f log.foamRun`, `Ctrl-C`, anything, while a simulation is running.

---

## Screenshots

| | |
|---|---|
| Home — five readiness cards | ![Home](docs/screenshots/home.png) |
| Solver — live residuals and log | ![Solver](docs/screenshots/solver.png) |
| Prepare — geometry studio, 3-D preview, auto mesh suggestions | ![Geometry](docs/screenshots/geometry.png) |
| Post-process — residual plot, field map, frame strip, AI analysis | ![Post-process](docs/screenshots/post.png) |
| Predict — model zoo: local models, Hugging Face/ONNX, missing-backend hints | ![Predict](docs/screenshots/predict.png) |
| Tools — "this machine": platform, window, OpenFOAM, workspace, free disk | ![Tools](docs/screenshots/tools.png) |
| The same page in dark mode | ![Dark theme](docs/screenshots/post-dark.png) |

---

## Quick start

```bash
git clone https://github.com/x7z9/Gui.git && cd Gui
python3 -m pip install -r gui/requirements.txt     # or: python3 -m venv .venv && …
./gui/run.sh                 # → http://localhost:8000   (PORT=8080 ./gui/run.sh to change)
```

The server binds `0.0.0.0`, so it also works when the browser is on a different
machine from the sandbox (the front-end only ever uses relative URLs).

Then, in the browser:

1. **Home** shows what this machine can do. If OpenFOAM is not compiled yet, press
   *Go to Install*; otherwise continue.
2. **Pre-process → Create preview case** (fastest) or *Create from tutorial*
   (e.g. `incompressibleFluid/cavity`).
3. **Pre-process → Mesh → blockMesh**.
4. **Solver → Start** and watch the residuals fall. Type `ls` in the terminal while
   it runs.
5. **Post-process → Load → render** a field, then *Generate HTML report*.
6. **Predict → Create demo training set → Train model** (needs ≥ 3 runs).

### Without a compiled OpenFOAM

A machine with only Python still gets a complete, honest experience: the GUI runs
its **built-in Taylor–Green vortex demo** (`gui/backend/demo/`), a real finite-
difference solver that integrates the analytic solution
`u = sin x cos y · e^(−2νt)`, `v = −cos x sin y · e^(−2νt)` on a 48×48 grid and
writes genuine OpenFOAM files: a `polyMesh`, time directories, `postProcessing`
data and a `log.foamRun`-style log. Because the exact solution is known, the
`l2err` column is a true discretisation error — nothing is faked or pre-recorded.
Every log and page banner says **DEMO** when that path is taken.

---

## What is in the repository

```
OpenFOAM-14/            vendored OpenFOAM v14 sources (untouched release archive)
thirdparty/ThirdParty-14/  matching third-party sources
docs/STRUCTURE-OpenFOAM-14.md   full map of the solver tree
docs/tree-OpenFOAM-14.txt       generated tree listing
docs/GUI-WORKFLOWS.md           how each GUI page maps to OpenFOAM programs
gui/
├── run.sh                  start the server
├── requirements.txt        fastapi, uvicorn, numpy, scipy, matplotlib, pandas, sklearn
├── backend/
│   ├── server.py           REST + websocket API
│   ├── config.py           all paths (FOAMGUI_* env overrides)
│   ├── openfoam.py         probe, build plan, runtime environment
│   ├── runner.py           jobs: start / stream / stop, logs on disk
│   ├── terminal.py         real pty sessions for the terminal dock
│   ├── caseio.py           OpenFOAM dictionary + case reading/writing
│   ├── cases.py            tutorials, preview cases, clone, mesh, boundaries
│   ├── simulate.py         foamRun / mpirun / utilities / reconstruction
│   ├── post.py, dumps.py   field readers, PNG rendering, reports, datasets
│   ├── ml.py, ml_data.py   models trained on your own run history
│   ├── model_zoo.py        pretrained-model registry (local + Hugging Face/ONNX)
│   ├── geometry.py         shapes, STL, voxel preview, mesh_plan, dictionaries
│   ├── meshing.py          blockMesh/snappy writers + the built-in demo mesher
│   ├── analysis.py         plain-language verdicts for residuals, mesh, forces
│   ├── predict.py          live forecast, anomalies, surrogate, feature lookahead
│   ├── tools.py            dependency + environment reporting
│   └── demo/               the built-in Taylor–Green solver + polyMesh writer
├── frontend/               index.html, css/app.css, js/app.js, js/views/*.js
├── packaging/              Linux build_release.py, windows/, macos/
├── automation/             postprocess.py, full_pipeline.py, sweep.py, watch_run.py
└── workspace/              cases, runs, reports, datasets, models  (git-ignored)
```

## Windows, macOS and Linux

| System | Downloads | State |
|---|---|---|
| Linux x86-64 | `.deb`, `.tar.gz`, `.AppImage`, `.whl` | the reference platform: built and installed end-to-end in CI |
| Windows 10/11 x64 | `…-windows-x64.zip` (portable exe) and `…-x64.msi` (per-user install) | built on a `windows-2022` runner; the frozen exe is started and must answer `/api/health` before the release job uploads it |
| macOS 12+ | `FoamFlow-Studio-<v>.app.zip` and `.dmg` | built by `gui/packaging/macos/build-macos.sh`; unsigned bundle, first launch needs right-click → *Open* |

Both Windows and macOS builds are **cross-built** and have not been installed on a
physical desktop here — treat them as "starts and serves", not as signed
installers. They ship the GUI, the demo solver and all post-processing. OpenFOAM
itself has no native Windows build: on Windows the Tools page says so and points at
WSL2, and the Install page offers the WSL command instead of a broken compile.

## Installing on Linux

Every release ships four Linux artifacts. They contain the GUI only (≈ 0.2 MB); OpenFOAM
v14 is compiled from the vendored sources on the **Install** page, or an existing
`$FOAM_INST_DIR` installation is detected and used.

| You want | Take | Install |
|---|---|---|
| the normal case (Debian/Ubuntu) | `foamflow-studio_<v>_all.deb` | `sudo apt install ./foamflow-studio_<v>_all.deb` then start **FoamFlow Studio** from the menu |
| no root | `foamflow-studio-<v>.tar.gz` | `tar xzf … && ./foamflow-studio-<v>/install.sh` → `~/.local/bin/foamflow` |
| one file, any distro | `FoamFlow-Studio-<v>-x86_64.AppImage` | `chmod +x …AppImage && ./…AppImage` |
| the same, without the AppImage tool | `FoamFlow-Studio-<v>-x86_64.AppDir.tar.gz` | `tar xf … && ./FoamFlow-Studio-<v>-x86_64.AppDir/AppRun` |
| Python users / servers | `foamflow_studio-<v>-py3-none-any.whl` | `pip install foamflow-studio[full]` then `foamflow` |

The `.deb` pulls `python3` and `python3-venv`; the scientific extras
(`python3-numpy`, `python3-scipy`, `python3-pandas`, `python3-matplotlib`,
`python3-sklearn`) and the window toolkit (`python3-gi`, `gir1.2-webkit2-4.1`) are
*recommended* — without the toolkit the app opens in your browser instead of its own
window, without numpy the UI still runs but mesh/field rendering asks you to install
it, and without scipy the field maps still render, just coarser and slower.

On a machine without FastAPI the launcher prepares a private Python environment
once (`~/.local/share/foamflow-studio/.venv`) and installs the two server packages
there; `FOAMFLOW_NO_AUTOINSTALL=1` turns that off for package-managed systems.

```bash
foamflow                 # opens the window (or the browser), private workspace
foamflow --serve         # headless / remote: prints the URL, binds 127.0.0.1
foamflow --host 0.0.0.0  # let other machines reach it (a token is generated)
foamflow --diagnose      # everything a bug report needs, as JSON
```

Check the download first:

```bash
sha256sum -c SHA256SUMS   # in the directory you downloaded into
```

### Why a desktop build at all

The same FastAPI process serves both. The desktop shell
(`gui/desktop/desktop.py`) adds what a browser cannot: its own window, a private
workspace under `~/.local/share/foamflow-studio`, a single-instance lock, remembered
window size, a fresh access token per launch (injected into the page it serves, so a
web page on the same machine cannot drive your shell), and a clean shutdown that
kills every solver and terminal.

## Verifying it

Seven checks, all runnable in a headless sandbox:

```bash
python3 gui/packaging/build_release.py  # builds wheel + tarball + .deb + AppDir into dist/
python3 gui/tests/test_release.py --all # installs each artifact and drives it end-to-end
python3 gui/tests/security_audit.py     # CSRF, DNS rebinding, path escapes, floods
python3 gui/check_frontend.py         # syntax, import/export and DOM-id consistency
node    gui/smoke_frontend.mjs        # renders all nine pages in jsdom
python3 gui/selftest.py               # 47 API checks: case → mesh → run → post → ML → terminal
node    gui/smoke_ui.mjs              # clicks the real buttons and verifies the effect
python3 gui/smoke_terminal.py         # proves the dock is a real shell (cd, export, Ctrl-C)
```

`python3 gui/selftest.py` covers 44 checks; `node gui/smoke_ui.mjs` presses 25
buttons/pages worth of real UI; `gui/smoke_terminal.py` drives a real pty over
HTTP. `gui/selftest.py` also has an `--engine openfoam` mode (55 checks) that
asserts the *real* solver path (foamRun, `decomposePar` + `mpirun`, log parsing,
the automatic `reconstructPar` after a parallel run, `foamToVTK`). Because the
build sandbox cannot compile OpenFOAM, that mode is exercised against a
stand-in prefix created by `gui/dev/fake_openfoam.py` —
a set of shell scripts that emit OpenFOAM-shaped output, so the code under test
is exactly the production code:

```bash
python3 gui/dev/fake_openfoam.py --selftest            # checks the stand-in itself
python3 gui/dev/fake_openfoam.py --install
FOAMGUI_OF_USER_DIR=/tmp/fake-of \
FOAMGUI_OF_BIN=/tmp/fake-of/platforms/linux64GccDPInt32Opt/bin \
FOAMGUI_WORKSPACE=/tmp/fake-of/workspace \
  python3 -m uvicorn gui.backend.server:app --port 8001 &
python3 gui/selftest.py --url http://127.0.0.1:8001 --engine openfoam
```

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `FOAMGUI_WORKSPACE` | `gui/workspace` | where cases, runs, reports and models are written |
| `FOAMGUI_OF_SOURCE` | `OpenFOAM-14` | source tree to build / probe |
| `FOAMGUI_OF_USER_DIR` | `~/OpenFOAM` | install prefix created by `Allwmake` |
| `FOAMGUI_OF_BIN` | `~/OpenFOAM/platforms/…/bin` | fallback binary directory |
| `FOAMGUI_VENV` | `gui/workspace/.venv` | Python environment for the automation page |
| `PORT` / `HOST` | `8000` / `0.0.0.0` | server binding (used by `gui/run.sh`) |

## Licence

The GUI code is provided under the same terms as the repository. OpenFOAM itself
is GPL-3.0-or-later (see `OpenFOAM-14/COPYING`); the vendored archives are
unmodified, see [SOURCE.md](SOURCE.md).
