# FoamFlow Studio — a working GUI for OpenFOAM v14

A browser workbench for the OpenFOAM v14 sources vendored in this repository.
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
│   ├── tools.py            dependency + environment reporting
│   └── demo/               the built-in Taylor–Green solver + polyMesh writer
├── frontend/               index.html, css/app.css, js/app.js, js/views/*.js
├── automation/             postprocess.py, full_pipeline.py, sweep.py, watch_run.py
└── workspace/              cases, runs, reports, datasets, models  (git-ignored)
```

## Verifying it

Five checks, all runnable in a headless sandbox:

```bash
python3 gui/check_frontend.py         # syntax, import/export and DOM-id consistency
node    gui/smoke_frontend.mjs        # renders all nine pages in jsdom
python3 gui/selftest.py               # 44 API checks: case → mesh → run → post → ML → terminal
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
