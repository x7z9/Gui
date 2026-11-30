# GUI workflows — how each page maps to OpenFOAM v14

This document is the bridge between the *interface* and the *solver tree*. For
every page it lists what you do, which OpenFOAM program or file is behind the
button, and what to read in `OpenFOAM-14/` to understand it. Plain-language
explanations come first; the developer notes come last in each section.

Companion documents: [`STRUCTURE-OpenFOAM-14.md`](STRUCTURE-OpenFOAM-14.md)
(the source tree), [`../README.md`](../README.md) (quick start).

---

## 0. The mental model

```
   your case (data)                     OpenFOAM tree (code)
   ─────────────────                    ────────────────────
   0/            initial + BCs          src/finiteVolume/     the discretisation
   constant/     mesh + properties      src/OpenFOAM/         dictionaries, fields
   system/       control + schemes      applications/modules/ solver modules
   <time>/       results                applications/utilities/ meshing, conversion
   postProcessing/ samples              etc/caseDicts/        function-object presets
```

A **case** is a folder of dictionaries. The solver reads them, picks C++ code
from *run-time selection tables* by name (`type fixedValue;`, `solver
incompressibleFluid;`), and writes new time folders. The GUI never invents a
format: it edits those files and runs those programs.

Three kinds of job exist in the GUI, and they behave identically:

| job kind | runs | example |
|---|---|---|
| utility / mesh | one OpenFOAM executable in the case directory | `blockMesh`, `snappyHexMesh`, `checkMesh`, `foamToVTK`, `postProcess` |
| solve | `foamRun -solver <module>` (or a legacy solver), optionally under `mpirun` | `foamRun -solver incompressibleFluid` |
| script / shell | anything you type, with the OpenFOAM environment loaded | `python gui/automation/sweep.py …`, `grep -r pimpleFoam log.foamRun` |

Every job: streams stdout/stderr to the browser, writes `gui/workspace/runs/<id>/log.txt`
and `job.json`, can be stopped (SIGTERM to the process group, then SIGKILL),
and keeps its rows on disk so the history survives a reload.

---

## 1. Install — from source to working binaries

**What you see.** A readiness report (compiler, MPI, Python, ParaView, gmsh),
the exact package commands for your distribution, and one button that compiles
the vendored tree.

**What happens.**

| Button | Command (real) |
|---|---|
| Install build dependencies | `sudo apt-get install -y build-essential cmake flex bison zlib1g-dev libboost-system-dev libboost-thread-dev libcgal-dev libfftw3-dev libgmp-dev libmpfr-dev libopenmpi-dev openmpi-bin libscotch-dev libptscotch-dev libmetis-dev libparmetis-dev` |
| Install pre/post tools | `sudo apt-get install -y paraview python3 python3-pip python3-numpy python3-matplotlib gnuplot gmsh` |
| Build OpenFOAM-14 | `source OpenFOAM-14/etc/bashrc` then `./Allwmake -j N` in `OpenFOAM-14/` |
| Build (demo) | a DEMO-labelled transcription of `Allwmake`, for machines without a compiler — it starts nothing and says so in every line |
| Create Python venv | `python3 -m venv gui/workspace/.venv && .venv/bin/pip install -r gui/requirements.txt` |
| Re-probe | re-reads `etc/bashrc` and checks `$FOAM_APPBIN` |

**Read in the tree.** `OpenFOAM-14/Allwmake` (build order: wmake → ThirdParty →
`src/` → `applications/`), `OpenFOAM-14/etc/bashrc` (environment: `WM_PROJECT_DIR`,
`FOAM_APPBIN`, `WM_OPTIONS`), `thirdparty/ThirdParty-14/Allwmake`.

**Notes.** The build takes 30–60 min on 2 cores and ~4 GB of RAM per compile job;
the GUI shows the live log and the exit code. The probe checks the toolchain first
(`g++`, `cmake`, `flex`, `bison`, `mpicxx`), and a real build is refused with the
exact `apt-get` line instead of failing 40 seconds into `cmake`. Until a build
exists, every solve page offers the built-in demo solver and says so in its banner.

---

## 2. Pre-process — make a case

### 2.1 Start from a tutorial (recommended)

`/api/tutorials` scans `OpenFOAM-14/tutorials/` at request time, so the list is
exactly the tree you have: groups such as `incompressibleFluid/`, `multiphaseEuler/`,
`solidDisplacement/`, `compressibleVoF/`, `mesh/`, `lagrangian/` …
Choosing one copies the case into `gui/workspace/cases/<your-name>/` (the source
tree is never modified), records the origin in `.foamgui.json`, and writes an
`Allrun`-equivalent plan.

**Read:** `OpenFOAM-14/tutorials/<group>/<case>/Allrun`, `Allclean`, and the
`system/controlDict` `application` entry — v14 names the *solver module*, not an
executable.

### 2.2 Start from scratch (preview case)

Creates the four dictionaries every case needs, plus initial fields:

| File | Contains |
|---|---|
| `system/controlDict` | `solver incompressibleFluid; startTime 0; endTime 1; deltaT 0.005; writeInterval 0.05` |
| `system/fvSchemes` | `Euler` / `Gauss linear` / `Gauss linear corrected` |
| `system/fvSolution` | `PIMPLE` with `GAMG`/`DICPCG` and `nCorrectors 2` |
| `system/blockMeshDict` | 48×48×1 hex block, `inlet/outlet/walls/frontAndBack` |
| `0/U`, `0/p` | initial and boundary conditions |
| `constant/physicalProperties` | `nu 0.01` |

### 2.3 Edit anything

* **Time settings** → `startTime`, `endTime`, `deltaT`, `writeInterval` in
  `system/controlDict`.
* **Solver module** → the `solver`/`application` entry. v14 runs modules through
  `foamRun -solver <module>`; the GUI recognises legacy executables too
  (`icoFoam`, `pimpleFoam`, `simpleFoam`, …) and runs them directly.
* **Parallel** → `system/decomposeParDict`: `numberOfSubdomains`, `method`
  (`scotch`, `hierarchical`, `metis`, `simple`, `none`).
* **Boundary conditions** → `0/<field>` `boundaryField`: type + value. The editor
  writes the entry back with a correct OpenFOAM value format (`uniform (1 0 0)`,
  `uniform 0`, `$internalField`) and explains which types need a value.
* **Physics presets** → one click per patch: *inlet velocity*, *outlet pressure*,
  *outlet velocity* (`inletOutlet`), *stationary wall* (`noSlip`), *slip wall*,
  *moving wall*, *2-D front/back* (`empty`). Each button states what it does in
  one sentence, so you are not guessing between 40 boundary-condition types.
* **Function objects** → *forces*, *probes*, *fieldMinMax*, *residuals*,
  *yPlus*, *wallShearStress* are written into `system/functions`, and `controlDict`
  is given the `functions { #include "functions" }` entry that makes the solver
  read them. The solver then writes the history into `postProcessing/` while it
  runs, and the Post-process page reads it back:

  ```
  postProcessing/forces/<startTime>/forces.dat
  postProcessing/probes/<startTime>/U, p
  postProcessing/fieldMinMax/<startTime>/fieldMinMax.dat
  ```
* **Raw file editor** → any dictionary in the case, with a validation error if the
  braces do not balance. Useful for `system/fvSchemes`, `system/snappyHexMeshDict`,
  `constant/turbulenceProperties`, `transportProperties` …

### 2.4 Mesh

The pipeline is data-driven (`cases.MESH_PIPELINE`), and each step appears as soon
as its input file exists:

| Step | Program | Needs | Why |
|---|---|---|---|
| blockMesh | `blockMesh` | `system/blockMeshDict` | background mesh from blocks |
| surfaceCheck | `surfaceCheck` | `constant/triSurface/*.stl` | is the geometry watertight? |
| snappyHexMesh | `snappyHexMesh -overwrite` | `system/snappyHexMeshDict` | cut the shape, add layers |
| extrudeMesh | `extrudeMesh` | `system/extrudeMeshDict` | 2-D → 3-D / axisymmetric |
| createPatch | `createPatch -overwrite` | `system/createPatchDict` | split, merge, rename patches |
| createBaffles | `createBaffles -overwrite` | `system/createBafflesDict` | duplicate faces into walls |
| checkMesh | `checkMesh` | `constant/polyMesh` | non-orthogonality, skewness, aspect ratio |
| renumberMesh | `renumberMesh -overwrite` | `constant/polyMesh` | cheaper linear solves |
| decomposePar | `decomposePar` | `system/decomposeParDict` | split for parallel runs |

The mesh summary (`cells`, `faces`, `points`, `patches`) is read back from
`constant/polyMesh/*`, so what you see is the mesh the solver will use.

### 2.5 Geometry studio — draw the case, don't type it

Open it from the case workspace. Everything on the page is a view of one object
(`Domain` in `backend/geometry.py`), and one function (`mesh_plan`) produces both
the numbers on screen and the dictionaries on disk — so the suggestion and the
mesh cannot drift apart.

| Control | Backend | What ends up on disk |
|---|---|---|
| Backdrop box | `Domain.backdrop` | the 8 vertices of `system/blockMeshDict` |
| Shapes (box, cylinder, sphere, plate, cone, wedge), solid or cut-out | `Domain.shapes` | one STL per shape in `constant/triSurface/`, referenced by `snappyHexMeshDict` |
| Import STL/CAD | `geometry.read_stl`, `stl_stats` | the file is copied in, measured (triangles, area, volume, watertight), and the box is fitted around it |
| Preview: surface / cut plane / cells | `geometry.render_*`, `voxelise` | nothing — a raster preview via PIL + numpy, no VTK needed |
| Budget, flow speed, ν, target y⁺ | `geometry.auto_suggest` | cell size, refinement level, first layer thickness, `snappyHexMeshDict` layers |
| Write dictionaries | `meshing.write_case` | `blockMeshDict`, `snappyHexMeshDict`, the STLs |
| Run blockMesh / snappyHexMesh | `/api/case/{name}/geometry/mesh` and `/snappy` | the real binaries when installed; otherwise the demo mesher writes a real polyMesh and *says* it is a demo |

The estimate has two numbers on purpose: the uniform block `blockMesh` builds now,
and the castellated count after `snappyHexMesh` refines around the shapes. The
log prints the plan it actually meshed, so a mismatch is visible instead of
implied. `locationInMesh` is the box centre unless a cut-out contains it — then
`snappyHexMesh` would delete the fluid and the studio says so before you run it.

**Read:** `applications/utilities/mesh/generation/blockMesh/`,
`applications/utilities/mesh/generation/snappyHexMesh/`,
`etc/caseDicts/mesh/`, and `docs/STRUCTURE-OpenFOAM-14.md` for where each dictionary
is parsed.

---

## 3. Solver — run it and watch it

While a run is going, the **forecast strip** under the residuals is fed by
`predict.LiveWatcher`: `POST /api/predict/watch/{job}` starts one watcher per job
(the second call returns the same watcher), it broadcasts `prediction` messages on
the websocket and stops by itself when the job leaves the running state. The
`#btn-ml` dialog prefers that live forecast and falls back to
`/api/ml/early-stop` only when the run is already over.

**Serial run** (1 core):

```bash
foamRun -solver incompressibleFluid 2>&1 | tee log.foamRun
```

**Parallel run** (N cores):

```bash
decomposePar -force > log.decomposePar 2>&1 &&
mpirun --allow-run-as-root -np N foamRun -solver incompressibleFluid -parallel \
    2>&1 | tee log.foamRun
```

**Live data, three sources, one chart**

1. `log.foamRun` is tailed line by line. Every
   `Solving for Ux, Initial residual = 1.2e-03, …` updates the residual series,
   every `time step continuity errors : …` updates continuity, every
   `Time = 0.15` closes a row and pushes it over the websocket.
2. `postProcessing/` function objects (if the case has them) supply forces,
   probes, `fvModels` output and can be plotted on the Post-process page.
3. The built-in demo solver writes the same JSONL rows directly.

**Controls**

| Button | Effect |
|---|---|
| Start | launches the job, attaches the charts and the console, opens the terminal |
| Stop | SIGTERM to the process group, then SIGKILL after 4 s; job marked `stopped` |
| reconstructPar | merges `processor*/` back into the case. Ticking *reconstruct after parallel run* runs it automatically (as its own visible job) when the solver exits successfully; the button runs it by hand. |
| foamToVTK | writes `VTK/` for ParaView |
| download metrics CSV | the exact rows behind the chart |
| will it finish soon? (ML) | predicts the final residual from the first iterations (needs ≥ 3 past runs) |
| open in terminal | a pty already `cd`-ed into the case, so you can type `tail -f log.foamRun` |

**While it runs**, try in the docked terminal:

```bash
ls                       # time folders appear as the solver writes them
tail -f log.foamRun      # same log the console shows
foamDictionary system/controlDict -entry endTime     # read a setting
Ctrl-C                   # stops a foreground command you started in that shell
```

**Read in the tree.** `applications/modules/incompressibleFluid/` (the v14 module),
`applications/solvers/` (legacy executables), `src/finiteVolume/cfdTools/general/`
(`createTime.H`, the `Time = …` output), `src/OpenFOAM/db/Time/` (time control,
`adjustableRunTime`, `runTimeModifiable` — which is why editing `controlDict`
during a run *can* take effect).

---

## 4. Post-process — turn numbers into pictures

| Panel | Backend | OpenFOAM correspondence |
|---|---|---|
| Residuals | `post.plot_residuals(job)` | parses `log.foamRun` + `<time>/uniform/time`; equivalent to `foamLog log.foamRun` |
| Field map | `dumps.render_field(case, field, time)` | reads `constant/polyMesh` (points/faces/owner/neighbour/boundary) and `<time>/<field>`, samples cell values onto a raster, writes PNG |
| Components | `mag`, `x`, `y`, `z`, `scalar` | `postProcess -func 'mag(U)'` without needing the binary |
| Time animation | `post.timeline(case, field)` | one frame per time folder that actually contains cell data |
| Function objects | `post.functions(case)` | every object in `postProcessing/`: columns, row count, first/last values, preview, download |
| Forces | `post.forces(case)` | `postProcessing/forces/<t>/forces.dat` or `forceCoeffs.dat` (add the `forces` preset) |
| Monitored | `post.monitored(case)` | any `postProcessing/**/*.dat` — probes, `fieldMinMax`, `solverInfo` |
| Dataset CSV | `post.build_dataset` | one row per time step (residuals, Courant, continuity, KE) for ML/Excel |
| HTML report | `post.html_report` | self-contained: tables, embedded PNGs, run metadata, the tail of the log |
| CSV per run | `/api/post/csv` | residuals + scalars |
| foamToVTK | `foamToVTK -latestTime` | real `VTK/` files for ParaView |
| AI analysis | `analysis.analyse(case)` | six verdicts (residuals, mesh, field, forces, y⁺, run family), each with confidence and caveat |
| Super-resolution | `model_zoo.upscale_field` | re-renders the same sample at 3× and reports how much structure survived |
| Anomaly watch | `predict.anomaly` | median/MAD over the live residual series; self-referential, so it flags a *change*, not a magnitude |
| Model zoo | `model_zoo.zoo` | registry of local models and Hugging Face/ONNX entries with licence, size and the `pip install` line for a missing backend |

The analysis cards are deliberately blunt: a card says "unavailable, and here is
why" rather than showing a number it cannot justify (no forces object in the case,
one time folder, fewer than five residual points). `predict.live_forecast` projects
*this run's* residuals with a windowed log-linear fit and a flat band, so a
transient that oscillates around a floor reads "converged / steady" and never
"diverging"; "iterations left" uses the step column, not simulation time.

**For 3-D work** press *foamToVTK* and open the `VTK/` folder in ParaView
(`paraview --data=case/VTK/case_..vtk`), or use `paraFoam` on a machine where it
is installed. The built-in 2-D viewer needs nothing extra.

**Read:** `applications/utilities/postProcessing/` (function objects: `forces`,
`probes`, `fieldMinMax`, `residuals`, `yPlus`, `wallShearStress`),
`src/OpenFOAM/db/functionObjects/`.

---

## 5. Automation — Python around OpenFOAM

Scripts live in `gui/automation/` and are ordinary Python — read, copy, extend:

| Script | Purpose |
|---|---|
| `postprocess.py --case X --job ID --all` | residuals, field PNG, dataset CSV, HTML report in one call |
| `full_pipeline.py --tutorial incompressibleFluid/cavity --name run1` | copy → mesh → solve → post-process, end to end |
| `sweep.py --tutorial … --vary deltaT=0.01,0.005 --vary endTime=0.5,1.0` | parameter study, one case per combination, results collected |
| `watch_run.py --job ID` | follow a run from the command line (same websocket data) |
| `bootstrap_dataset.py --runs 5` | create a DEMO training set so the Predict page has data |

They import the same `gui/backend` modules the server uses, so there is one
implementation of every operation. Run them from the GUI (streamed) or by hand:

```bash
python gui/automation/full_pipeline.py --tutorial incompressibleFluid/cavity --name myRun --cores 2
```

---

## 6. Predict — models trained on *your* runs

Two questions, two models:

| Model | Question | Features | Target |
|---|---|---|---|
| `outcome` | “If I run this case, how will it end?” | `n_cells`, `n_patches`, `deltaT`, `endTime`, `nu`, `cores`, `n_fields`, `is_parallel` | `final_residual_mean`, `iterations_to_1e-4`, `erratic`, `n_samples` … |
| `early_stop` | “This run has done 20 steps — how will it finish?” | `early_mean/min/max/slope` of the residuals | final residual / iterations |

* Training data is `gui/workspace/runs/*` (your history), not a canned table.
  Press **Create demo training set** to run five short DEMO cases with different
  settings if you have not run anything yet.
* Fewer than 3 runs → the page refuses and explains why.
* Scores are cross-validated (`R²`, MAE, RMSE) and shown with a warning about
  small samples; the number of rows used is always printed.
* `scikit-learn` is used when installed (`GradientBoostingRegressor`), otherwise a
  numpy ridge/kNN fallback gives the same API.
* Models are saved to `gui/workspace/models/*.json` (weights + feature list), so a
  prediction can always be traced back to the exact model that produced it.

```bash
curl -s localhost:8000/api/ml/dataset | python3 -m json.tool | head
curl -s -X POST localhost:8000/api/ml/train -H 'Content-Type: application/json' \
     -d '{"kind":"outcome","target":"final_residual_mean"}'
curl -s -X POST localhost:8000/api/ml/predict -H 'Content-Type: application/json' \
     -d '{"runId":"20261130-045744-09b9"}'
```

---

## 7. Learn — the guided tour

`gui/backend/content/learning_paths.json` holds three paths (first run, mesh
quality, turbulence) with a goal per step and the reason behind each action;
`glossary.json` explains the vocabulary. The **Learn** page renders both, plus the
source-tree map so you can jump from “what is `fvSolution`?” to
`OpenFOAM-14/system/fvSolution` documentation.

---

## 8. Tools — the escape hatch

| Panel | Use |
|---|---|
| Run any utility | `checkMesh -allGeometry`, `postProcess -func 'yPlus'`, `foamDictionary …` |
| Raw command | any shell line, in the workspace, with the OpenFOAM environment sourced |
| Workspace browser | every case, run, report, dataset and model with sizes |
| Environment report | versions, paths, `FOAM_*` variables, missing packages |
| This machine | `/api/system/diagnose` — platform, Python, window toolkit, OpenFOAM, writable workspace, free disk, and the hint that names the command to fix it |
| Terminal | a real pty (bash), multiple tabs, `Ctrl-C`, resize-free |

---

## 9. What is real, and what the labels mean

* **Real runs** — every job is a subprocess with a real exit code, log on disk and
  artifacts you can open in a file manager.
* **DEMO runs** — when OpenFOAM is not compiled, the built-in Taylor–Green solver
  is used. It is a genuine numerical solver (finite differences, projected
  pressure, known exact solution) that writes OpenFOAM-format files; the log banner
  and the job title say `DEMO`, and the field is the analytic vortex, not your
  geometry. Build OpenFOAM to remove the label.
* **Stand-ins in this repository's tests** — `gui/dev/fake_openfoam.py` only exists
  so the CI sandbox can exercise the *real* code paths without compiling 200 MB of
  C++; it is never used by the server unless you point `FOAMGUI_OF_BIN` at it.

---

## 10. API surface (for your own scripts)

```
GET  /api/system/status        GET  /api/system/plan        POST /api/system/build
POST /api/system/probe         POST /api/system/exec        GET  /api/system/env-report
GET  /api/tools/status         POST /api/tools/install

GET  /api/tutorials            GET  /api/cases              POST /api/cases
GET  /api/cases/{name}         DELETE /api/cases/{name}     POST /api/cases/{name}/clean
GET  /api/case/{name}/file     POST /api/case/{name}/file
POST /api/case/{name}/control  POST /api/case/{name}/controller
GET  /api/case/{name}/boundary POST /api/case/{name}/boundary
GET  /api/case/{name}/mesh     GET  /api/case/{name}/mesh/pipeline
POST /api/case/{name}/mesh/{step}   POST /api/case/{name}/utility
GET  /api/case/{name}/times    GET  /api/case/{name}/render
GET  /api/presets              POST /api/case/{name}/function
POST /api/case/{name}/boundary-preset
POST /api/cases/recover

POST /api/run/start            POST /api/run/{id}/stop      GET /api/run/{id}
GET  /api/run/{id}/log         GET  /api/run/{id}/metrics   GET /api/runs
GET  /api/runs/active          POST /api/run/{id}/reconstruct
GET  /api/run/{id}/report      GET  /api/run/file            GET /api/file

GET  /api/post/residuals       GET  /api/post/field          GET  /api/post/timeline
GET  /api/post/forces          GET  /api/post/monitored      POST /api/post/dataset
GET  /api/post/functions
GET  /api/post/csv             POST /api/post/report

GET  /api/ml/dataset           GET  /api/ml/models           POST /api/ml/train
POST /api/ml/predict           POST /api/ml/simulate         GET  /api/ml/early-stop
POST /api/ml/bootstrap
GET  /api/ml/zoo               POST /api/ml/zoo/pull        POST /api/ml/zoo/remove

GET  /api/case/{name}/geometry POST /api/case/{name}/geometry/write
POST /api/case/{name}/geometry/mesh  /geometry/snappy       POST /api/case/{name}/geometry/suggest
POST /api/case/{name}/geometry/import  GET /geometry/quality  GET /api/geometry/templates
GET  /api/case/{name}/analysis  POST /api/case/{name}/analysis/upscale
GET  /api/predict/live/{job}   POST /api/predict/watch/{job}  POST /api/predict/{case}
POST /api/predict/anomaly      POST /api/predict/lookahead    GET /api/system/diagnose

POST /api/term                 GET  /api/term                POST /api/term/{id}/input
POST /api/term/{id}/interrupt  GET  /api/term/{id}/buffer    DELETE /api/term/{id}
GET  /api/content/learning     GET  /api/content/glossary
WS   /ws
```

All JSON answers are `{"ok": true, "data": …}` or `{"ok": false, "error": "…"}`.

## Packaging, desktop build and release (2.0)

The GUI ships as a Linux application as well as a checkout. The same FastAPI app
serves both; `gui/desktop/desktop.py` only adds a window, a private workspace and a
per-launch access token, and `gui/foamflow/cli.py` is the `foamflow` command.

```
foamflow                  open the app (window if WebKitGTK is present, else browser)
foamflow --serve          headless: prints the URL, binds 127.0.0.1
foamflow --host 0.0.0.0   reachable from the network (a token is generated)
foamflow --diagnose       JSON report: versions, workspace, OpenFOAM, toolchain
```

New API surface used by the desktop shell and the version pill:

| Route | Purpose |
|---|---|
| `GET /api/health` | liveness probe; never touches disk or the OpenFOAM probe, never needs a token |
| `GET /api/version` | app version, commit, target OpenFOAM, whether binaries were found |
| `GET /api/releases` | latest GitHub releases (offline is not an error) |

Security model (see `gui/backend/security.py` and `gui/tests/security_audit.py`):
cross-origin writes need our own `Host`/`Origin`, bodies are capped at 8 MB,
terminal pastes at 64 KB, `/api/file` resolves symlinks before the workspace check,
a foreign `Host` header (DNS rebinding) is refused, and `FOAMGUI_AUTH_TOKEN` makes
every `/api` and `/ws` request carry `X-FoamFlow-Token` (the served page gets the
token injected, plus CSP and `X-Frame-Options: DENY`). With `FOAMGUI_PROXY_ORIGIN`
set, the process-spawning endpoints require the token.

Optional dependencies: numpy, pandas, matplotlib and scikit-learn are optional. A
slim install still runs the UI, the demo solver, live charts and post-processing
tables; mesh/field rendering and the predictor ask for `foamflow-studio[full]`.

Packaging details and the release checklist: `docs/PACKAGING.md`.
