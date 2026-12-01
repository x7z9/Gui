# FoamFlow Studio 2.0.3 — geometry studio, AI analysis, live forecast, Windows builds

2.0.3 is the release where the GUI starts *predicting* instead of only reporting:
you draw the geometry and it suggests the mesh, you start a solve and it tells you
within seconds whether the residuals will converge, and you press one button on
Post-process and get six plain-language verdicts about the case in front of you.

> OpenFOAM v14 is not bundled. The GUI compiles the vendored `OpenFOAM-14/` sources
> from its own Install page or uses an installation it finds. A machine with only
> Python gets a complete demo mode (a real Taylor–Green solver writing real
> OpenFOAM files), labelled DEMO everywhere it matters.

## Downloads

| Artifact | Platform | Install |
|---|---|---|
| `foamflow-studio_2.0.3_all.deb` | Linux | `sudo apt install ./foamflow-studio_2.0.3_all.deb` → **FoamFlow Studio** in the menu |
| `FoamFlow-Studio-2.0.3-x86_64.AppImage` | Linux | `chmod +x` and run — nothing to install |
| `foamflow-studio-2.0.3.tar.gz` | Linux | `tar xzf … && ./foamflow-studio-2.0.3/install.sh` → `~/.local/bin/foamflow` |
| `foamflow_studio-2.0.3-py3-none-any.whl` | any | `pip install 'foamflow-studio[full]'` → `foamflow` |
| `foamflow-studio-2.0.3-win64.zip` | Windows 10/11 x64 | unzip, double-click `FoamFlow Studio.exe` |
| `FoamFlow-Studio-2.0.3-x64.msi` | Windows 10/11 x64 | double-click — per-user install, no UAC prompt, Start-menu + desktop shortcut |
| `FoamFlow-Studio-2.0.3.app.zip`, `…dmg` | macOS 12+ | unzip / mount, right-click → *Open* (unsigned bundle) |

Verify everything with `sha256sum -c SHA256SUMS`.

## Windows: "unrecognized app" is expected

These files are **unsigned** (there is no Authenticode certificate), so SmartScreen
says *"Microsoft Defender SmartScreen prevented an unrecognized app from starting"*.
It is a statement about the publisher's reputation, not a virus scan, and it is the
same dialog a brand-new signed publisher gets. To install:

```powershell
certutil -hashfile .\FoamFlow-Studio-2.0.3-x64.msi SHA256   # compare with SHA256SUMS
Unblock-File .\FoamFlow-Studio-2.0.3-x64.msi               # same for the .zip
```

Then run the file, click **More info** in the dialog (the *Run anyway* button only
appears afterwards) and choose **Run anyway**. If a policy says the app "was blocked
by your administrator", the machine is managed: use
`pip install 'foamflow-studio[full]'` instead. `docs/PACKAGING.md` has the full
checklist, including how to build the exe yourself and how to sign it if you own a
certificate.

The Windows and macOS files are built on GitHub runners and smoke-tested there (the
frozen executable is started and must answer `/api/health` and serve the page).
They have **not** been installed on a physical Windows or Mac desktop here, so
please treat them as builds that start and serve rather than as signed installers.
Windows ships the GUI, the demo solver and post-processing; a real solve needs
OpenFOAM under WSL2, and the Tools page says exactly that instead of failing at the
solver.

## The new things, in the order you meet them

* **Prepare → Geometry studio.** A backdrop box, six shapes (box, cylinder, sphere,
  plate, cone, wedge) that can be solids or cut-outs, and an STL import that
  measures what you gave it (triangles, area, volume, watertight or not) and fits
  the domain around it. The preview shows the surface, a cut plane or the actual
  voxelised cells; the suggestion table gives cell size, refinement level, block
  count and first-layer thickness, each with the reason. `blockMesh` and
  `snappyHexMesh` start from the same panel and the log states the plan that was
  meshed — the suggestion and the mesh are now provably the same mesh.
* **Solve → live forecast.** A strip under the residuals, updated while the run
  runs: "will converge — ~140 iterations to 1e-4", "converged / steady (that is the
  goal in a transient run)", or "residuals are rising — stop it and reduce deltaT".
  It projects *this* run's own history, so it cannot invent confidence.
* **Post-process → AI analysis.** Six cards: convergence, mesh verdict, field
  statistics, wall forces, y⁺, run family — each with a confidence and a caveat, and
  each saying "unavailable, and here is why" when the case lacks the data. Plus
  field super-resolution and a median/MAD anomaly scan over the live metrics.
* **Predict → model zoo.** Local explainable models and Hugging Face / ONNX entries
  with licence, size and the exact `pip install` line when a backend is missing.
  Nothing is downloaded behind your back; hub models are labelled "not validated on
  your data", local ones carry their leave-one-out score.
* **Tools → This machine.** One page that answers "why does this behave differently
  here?": platform, Python, window toolkit, OpenFOAM, workspace writability, free
  disk, and hints that name the actual command.

## Verification (all run in CI)

```
47 API checks            python3 gui/selftest.py          (56 against a stand-in OpenFOAM)
25 UI checks             node gui/smoke_ui.mjs
 9 front-end renders     node gui/smoke_frontend.mjs      (clicks into the studio and the AI panel)
11 terminal checks       python3 gui/smoke_terminal.py
31 security checks       python3 gui/tests/security_audit.py
33 release checks        python3 gui/tests/test_release.py --all
```

## Known limitations

* Linux is the reference platform. The Windows and macOS artifacts are cross-built
  and smoke-tested, not installed on real desktops here.
* OpenFOAM has no native Windows build; WSL2 is required for a real solve there.
* The 3-D preview is a voxel/cut-plane view, not publication rendering; ParaView is
  still the tool for that (Tools → `paraFoam`).
* The pretrained zoo is a registry: the local models run today, the hub models need
  `huggingface_hub`/`onnxruntime` and are not validated on your data.
* The ML predictor remains a teaching tool: it needs ≥ 3 finished runs and says so.

## From 2.0.1 to 2.0.2

* Field maps render without scipy: bounded, chunked sampling (peak ~6 MB) and, with
  no KD-tree, a coarse-then-repeat pass — 0.9 s instead of "Unable to allocate 19.8 GiB".
* The tab strip keeps all nine words down to 1180 px (the status pills step aside
  first, the emoji below that); `Tools` is no longer pushed off a 1280 px window.
* The frame strip scrolls inside 260 px, so the terminal dock stays visible.
* README screenshots are shot at 1600 × 1000 after the field map and frames really
  render, in light and dark themes.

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
