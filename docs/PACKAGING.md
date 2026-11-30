# Packaging and releasing FoamFlow Studio

Everything needed to turn the checkout into the four artifacts that ship with a
release, and to verify them before publishing.

```
gui/pyproject.toml                 the Python package (name: foamflow-studio)
gui/desktop/desktop.py             the desktop shell (window, token, single instance)
gui/foamflow/cli.py                the `foamflow` launcher (window / --serve / --diagnose)
gui/packaging/build_release.py     builds every artifact into ../../dist/
gui/packaging/wheel-install.cfg    metadata for distro packaging tools
gui/packaging/foamflow-studio.desktop        menu entry
gui/packaging/foamflow-studio.appdata.xml    AppStream metadata (gnome-software, KDE)
gui/packaging/icons/               ff.svg + 512/256/128/64/48/32 PNG
gui/tests/test_release.py          installs each artifact and drives it end-to-end
.github/workflows/ci.yml           tests on every push
.github/workflows/release.yml      builds + publishes on a v* tag
```

## Build

```bash
python3 gui/packaging/build_release.py                # all four
python3 gui/packaging/build_release.py --only deb     # just one
python3 gui/packaging/build_release.py --check        # verify an existing dist/
```

No network, no root, no compiler: the payload is Python plus the static front end.
`dist/` is git-ignored.

| Artifact | Built from | Notes |
|---|---|---|
| `foamflow_studio-<v>-py3-none-any.whl` | `pip wheel` on `gui/` | installs `backend`, `frontend`, `automation`, `desktop`, `foamflow` |
| `foamflow-studio-<v>.tar.gz` | staged copy + `install.sh` | per-user install into `PREFIX` (default `~/.local`) |
| `foamflow-studio_<v>_all.deb` | staged tree + `DEBIAN/` | `dpkg-deb`, falls back to a hand-built `ar` archive |
| `FoamFlow-Studio-<v>-x86_64.AppDir/` + `.tar.gz` | staged tree + `AppRun` | `tar xf` + `./AppRun` needs no root and no install; `appimagetool` turns the folder into a single-file `.AppImage` when available |

`dist/SHA256SUMS` is written last; the release body is `RELEASE_NOTES.md`.

## Test the artifacts, not the checkout

```bash
python3 gui/tests/test_release.py --all
```

For each artifact it installs into a throwaway prefix, starts the real launcher
with a temporary `FOAMGUI_WORKSPACE`, and checks: `/api/health`, the page, the
front end, `/api/version`, case creation, a demo solve with live metrics, a clean
stop, and that the workspace is where it was asked to be. 44 checks across the four
installable formats (wheel, tarball, .deb, AppDir).

## Release checklist

1. Bump `VERSION` in `gui/backend/version.py` and `version` in `gui/pyproject.toml`.
2. Add a `CHANGELOG.md` section and refresh `RELEASE_NOTES.md`.
3. `python3 gui/packaging/build_release.py && python3 gui/tests/test_release.py --all`
4. `git tag -a v2.0.0 -m "FoamFlow Studio 2.0.0" && git push origin v2.0.0`
   — the release workflow rebuilds, re-tests and attaches the artifacts.
5. If CI cannot run (no runner), upload by hand:
   ```bash
   gh release create v2.0.0 --title "FoamFlow Studio 2.0.0" --notes-file RELEASE_NOTES.md \
      dist/foamflow_studio-2.0.0-py3-none-any.whl dist/foamflow-studio-2.0.0.tar.gz \
      dist/foamflow-studio_2.0.0_all.deb dist/SHA256SUMS
   ```

## First run on a machine without FastAPI

The `.deb` and tarball use the system Python, which on a fresh Ubuntu does not have
FastAPI yet. Instead of a traceback the launcher creates a private environment
(`~/.local/share/foamflow-studio/.venv`, override with `FOAMFLOW_VENV`) and
pip-installs *fastapi* and *uvicorn* there — once, ~2 MB, no root. Machines that
manage Python themselves set `FOAMFLOW_NO_AUTOINSTALL=1` and provide
`python3-fastapi` (the `.deb` recommends doing exactly that). The release test
simulates both worlds: a normal machine and `env -i` with a Python that has no
FastAPI at all.

## Why the desktop shell is small

The GUI is a FastAPI app plus ES modules, so "desktop" only needs a window and a
process owner. `desktop.py` starts uvicorn on loopback with a random token, points
a WebKitGTK window (pywebview) at `http://127.0.0.1:<port>/?token=…`, and on exit
tears the server down (which kills the runner's solvers and every pty). An Electron
shell would add 60–100 MB for the same result; bundling Python would add ~40 MB.
The packages stay under 0.2 MB and use the system Python instead.

## Environment variables that matter to packagers

| Variable | Meaning |
|---|---|
| `FOAMFLOW_PYTHON` | interpreter the launcher scripts use (default `python3`) |
| `FOAMFLOW_GUI_DIR` | where `frontend/` lives (set automatically for installs) |
| `FOAMGUI_WORKSPACE` | cases/runs/reports root (default: `gui/workspace` in a checkout, `~/.local/share/foamflow-studio` when installed) |
| `FOAMGUI_AUTH_TOKEN` | shared secret for the API and websocket |
| `FOAMGUI_ALLOWED_ORIGINS` | extra allowed `Host`/`Origin` values, comma separated, `*` for any |
| `FOAMGUI_PROXY_ORIGIN` | set when served through a port forward: process-spawning endpoints then require the token |
