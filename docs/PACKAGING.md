# Packaging and releasing FoamFlow Studio

Everything needed to turn the checkout into the artifacts that ship with a
release — four Linux packages, a Windows `.zip`/`.msi` and a macOS `.app`/`.dmg` —
and to verify them before publishing.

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
gui/packaging/windows/             PyInstaller spec, WiX source, build-windows.ps1
gui/packaging/macos/               build-macos.sh (PyInstaller .app → zip/dmg)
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

## Windows: `.zip` and `.msi`

Windows has no native OpenFOAM, so this build ships the **GUI, the demo solver and
all post-processing**, and tells you plainly (Tools → *This machine*) that a real
solve needs WSL2. The app does not pretend otherwise, and the frozen binary is
small: Python, FastAPI/uvicorn, numpy and the front end.

```
gui/packaging/windows/build-windows.ps1      # on a Windows box or windows-2022 runner
gui/packaging/windows/foamflow-win.spec      # PyInstaller one-folder build
gui/packaging/windows/foamflow.bat           # launcher inside the folder
gui/packaging/windows/foamflow.wxs           # WiX v3 source for the per-user MSI
gui/packaging/windows/foamflow.ico           # 16…256 px, used by the exe and MSI
gui/foamflow/entry.py                        # frozen entry point (sys.path + GUI dir)
```

`build-windows.ps1` does four things:

1. `PyInstaller foamflow-win.spec` → `dist/FoamFlow Studio/` (`FoamFlow Studio.exe`,
   the `gui/` data files, `_internal/`).
2. `heat.exe dir` harvests that folder into `build/wix/AppFiles.wxs`, `candle.exe`
   compiles it with `foamflow.wxs`, `light.exe` links
   `FoamFlow-Studio-<v>-x64.msi`.
3. Zips the folder into `FoamFlow-Studio-<v>-windows-x64.zip` (portable: unzip and
   double-click the exe).
4. Writes `SHA256SUMS` for both.

The MSI is **per-user** (`InstallScope="perUser"`, no UAC prompt) because the app
writes its workspace to `%LOCALAPPDATA%\FoamFlow Studio\workspace`; installing for
all users would give the first user's data to everyone. It creates a Start-menu
entry and a desktop shortcut.

### Why Windows shows "unrecognized app"

Nothing here is signed. Signing a Windows binary needs an Authenticode certificate
(an OV certificate from a CA, or a hardware/cloud HSM for EV), and this project has
none; Windows therefore treats the exe and the MSI as an unknown publisher, and
SmartScreen says *"Microsoft Defender SmartScreen prevented an unrecognized app from
starting"*. That is a reputation statement about the *publisher*, not a virus report:
the files are the ones this workflow built from the commit the tag points at.

This is **expected** for every unsigned download, and it is the same dialog a brand-new
signed publisher gets until their certificate accumulates reputation. Nothing in the
build is broken; there is no flag that turns it off without a certificate.

#### Getting past it, step by step

1. **Check the download first.** In the folder you downloaded to:

   ```
   certutil -hashfile "FoamFlow-Studio-2.0.3-x64.msi" SHA256
   ```

   The value must match that file's line in `SHA256SUMS` from the release page.

2. **Unblock the file** (Windows marks anything from the internet as blocked):

   ```powershell
   Unblock-File .\FoamFlow-Studio-2.0.3-x64.msi
   Unblock-File .\foamflow-studio-2.0.3-win64.zip
   ```

3. **Run it.** When SmartScreen appears, click the **More info** text in the dialog —
   the *Run anyway* button only appears after you do — then **Run anyway**. For the
   zip, extract it first, then do the same on `FoamFlow Studio.exe`.
4. **If SmartScreen instead says the app "was blocked by your administrator"**, a
   policy owns that machine: ask IT to allow the file, or use the pip install below.
5. **If Windows Defender quarantines it**, add the folder under *Windows Security* →
   *Virus & threat protection* → *Manage settings* → *Exclusions*, or build from source.

A `.bat` launcher next to the exe starts it the same way and is not subject to
SmartScreen's exe prompt, though the exe it launches still is.

#### The alternatives

* **No binary at all.** `pip install 'foamflow-studio[full]'` runs on any OS with
  Python 3.10+, and `python -m gui.smoke_terminal`-style checks work too; nothing is
  downloaded from an unsigned domain.
* **Build it yourself.** `gui/packaging/windows/build-windows.ps1` on a Windows box
  produces the same exe and MSI from source, which your own machine trusts.
* **Sign it.** If you hold a certificate, the build already accepts one:
  `FOAMFLOW_WIN_CERT_BASE64` (a base64 PFX) plus `FOAMFLOW_WIN_CERT_PASSWORD`
  sign `FoamFlow Studio.exe`, the MSI and the zip's contents via `signtool` with a
  SHA-256 timestamp from `http://timestamp.digicert.com`. Both must be set as
  repository secrets; with them unset the build is unsigned exactly as before. A
  failed signature fails the build rather than shipping an unsigned file, and the
  workflow verifies the result with `Get-AuthenticodeSignature` before uploading.
  A newly issued certificate still starts with no reputation, so SmartScreen warnings
  fade only after downloads accumulate; EV certificates are exempt immediately.

WiX v3 is required for the MSI (`candle.exe`/`light.exe`); the GitHub
`windows-2022` image has it. Without WiX the script prints a warning and still
produces the zip — a missing MSI never blocks a release. Both files are attached to the release by the `windows` job in
`.github/workflows/release.yml`, which first runs the backend from the frozen build
on `:8011` and waits for `/api/health` before it uploads anything. That job runs in
parallel with the Linux job and cannot block it: a Windows failure still ships the
Linux artifacts, and the release simply goes out without the zip and MSI. When they
are present, the publish step appends their hashes to `dist/SHA256SUMS`.

## macOS: `.app` and `.dmg`

```bash
bash gui/packaging/macos/build-macos.sh          # on a mac
```

PyInstaller `--windowed` builds `FoamFlow Studio.app` (bundle id
`studio.foamflow.app`, the icon from `packaging/icons`), then the script zips it and
builds a `.dmg` with `hdiutil` when available, plus `SHA256SUMS`. Same rule as
Windows: OpenFOAM is not bundled, the GUI and the demo solver are. The bundle is
unsigned, so first launch needs right-click → *Open* on macOS 10.15+.

## Test the artifacts, not the checkout

```bash
python3 gui/tests/test_release.py --all
```

For each *Linux* artifact it installs into a throwaway prefix, starts the real launcher
with a temporary `FOAMGUI_WORKSPACE`, and checks: `/api/health`, the page, the
front end, `/api/version`, case creation, a demo solve with live metrics, a clean
stop, and that the workspace is where it was asked to be. 44 checks across the four
installable formats (wheel, tarball, .deb, AppDir).

`python3 gui/tests/packaging_audit.py` runs on Linux and checks the Windows files
statically: the shortcut targets, the folder name in the spec vs the build script,
and that every environment variable a launcher sets is one the backend actually
reads. It exists because the first draft had a `.bat` writing
`FOAMFLOW_WORKSPACE` while the backend reads `FOAMGUI_WORKSPACE` — the override was
silently ignored and the data landed somewhere other than the documentation said.
A second draft pointed both MSI shortcuts at `foamflow.exe` while PyInstaller
produced `FoamFlow Studio.exe`.

The Windows and macOS builds are *smoke-tested*, not installed, by their CI jobs:
the frozen executable is started on a spare port and must answer `/api/health`,
serve a page containing "FoamFlow", and create a case. They are cross-built on
GitHub runners and have **not** been run on a real Windows or Mac desktop here, so
treat them as builds that start and serve rather than as finished installers.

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
