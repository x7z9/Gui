#!/usr/bin/env python3
"""Static checks for the Windows packaging — runnable on Linux, in CI.

Nothing here needs Windows or WiX; it catches the mistakes that only a Windows box
would otherwise reveal at install time: a shortcut pointing at an executable name
PyInstaller never produces, a launcher setting an environment variable the backend
does not read, or the spec and the build script disagreeing about the folder name.
"""
import re
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
spec = (root / 'gui/packaging/windows/foamflow-win.spec').read_text()
wxs = (root / 'gui/packaging/windows/foamflow.wxs').read_text()
bat = (root / 'gui/packaging/windows/foamflow.bat').read_text()
ps1 = (root / 'gui/packaging/windows/build-windows.ps1').read_text()
config = (root / 'gui/backend/config.py').read_text()
errors: list[str] = []
# the *first* name= in the spec is the EXE; COLLECT repeats it at the end
exe = re.search(r'EXE\([\s\S]*?name="([^"]+)"', spec).group(1)
print("exe:", exe + ".exe")
# only look at quoted XML attributes and set "VAR=..." lines, so prose cannot trip it
targets = set(re.findall(r'Target="\[APPLICATIONFOLDER\]([^"]+\.exe)"', wxs))
targets |= set(re.findall(r'set "PY=%HERE%([^"]+\.exe)"', bat))
for ref in targets:
    if ref != exe + ".exe":
        errors.append(f"a shortcut/launcher targets {ref!r}, the build produces {exe}.exe")
coll = re.search(r'COLLECT\(', spec) and re.search(r'name="([^"]+)",\s*\n\)', spec).group(1)
if coll not in ps1:
    errors.append(f"spec COLLECT name {coll!r} missing from build-windows.ps1")
read = set(re.findall(r'environ(?:\.get|\.setdefault)?\(["\'](\w+)["\']', config))
for v in sorted(set(re.findall(r'set "(\w+)=', bat))):
    if v in ('HERE', 'PY'):
        continue
    if v not in read:
        errors.append(f"launcher sets {v}, config.py never reads it")
# the release workflow must look for the same exe this spec produces
rel = (root / '.github/workflows/release.yml').read_text()
for path in re.findall(r'"dist/([^"]+\.exe)"', rel):
    if f"{coll}/{exe}.exe" not in path:
        errors.append(f"release.yml starts {path!r}, the build produces {coll}/{exe}.exe")
for var in re.findall(r'\$env:(FOAM[A-Z_]+)', rel):
    if var not in read:
        errors.append(f"release.yml sets {var}, config.py never reads it")

# Power-Shell: no relative -out after Push-Location (that is how the MSI ended up
# in the source folder, with light.exe exiting 0 and no file in dist/windows)
after_push = ps1.split("Push-Location")[-1]
for m in re.finditer(r"-out\s+(\S+)", after_push):
    target = m.group(1).strip('`"').rstrip(",")
    ok = (target.startswith("$")
          or target.startswith("(Join-Path $")          # already absolute
          or target.startswith("[System.IO.Path]::"))   # made absolute explicitly
    if not ok:
        errors.append(f"build-windows.ps1: relative -out {target!r} after Push-Location")
if "$msiFull" not in after_push:
    errors.append("build-windows.ps1: light.exe must write to an absolute $msiFull path")

# The PyInstaller spec must find the repo itself: parents[3] from
# gui/packaging/windows lands above the checkout, and its front-end assert then
# dies with a message about a missing GUI (that is exactly what broke the release).
spec = (root / 'gui/packaging/windows/foamflow-win.spec').read_text()
m = re.search(r"^REPO = Path\(SPECPATH\)\.resolve\(\)\.parents\[(\d+)\]", spec, re.M)
if m and int(m.group(1)) != 2:
    errors.append(f"foamflow-win.spec: REPO uses parents[{m.group(1)}], "
                  "gui/packaging/windows needs parents[2]")
if '"frontend" / "index.html"' not in spec:
    errors.append("foamflow-win.spec: no front-end presence assert")

# The build script must not rely on `py`: dependencies are installed with `python`
# on the runner, and a different interpreter freezes a different environment.
if re.search(r"^\s*py -m ", ps1, re.M):
    errors.append("build-windows.ps1 runs `py -m …` instead of the `python` on PATH")

# Publishing must happen in a job that waits for both builds, from downloaded
# artifacts, with no `upload-files.txt` in them (a `files:` entry is a glob, so that
# file itself was published as an asset once).
import yaml as _yaml
wf = _yaml.safe_load((root / '.github/workflows/release.yml').read_text())
jobs = wf.get('jobs', {})
rel = jobs.get('release', {})
if not rel:
    errors.append("release.yml: no separate release job")
else:
    if set(rel.get('needs', [])) != {'publish', 'windows'}:
        errors.append(f"release.yml: release needs both builds, has {rel.get('needs')}")
    files = None
    for st in rel.get('steps', []):
        files = (st.get('with') or {}).get('files', files)
    if not files or 'upload-files' in str(files):
        errors.append(f"release.yml: release files must be the artifact glob, is {files!r}")
if any('upload-files.txt' in str(st.get('with', {})) for st in rel.get('steps', [])):
    errors.append("release.yml: upload-files.txt would be published as an asset")

# only the two build artifacts may be published; nothing else is downloaded
# two separate artifact downloads hung for ten minutes; one merged download plus a
# keep-list is the shape that works, and it must strip diagnostics before publishing.
n_dl = sum('download-artifact' in str(st.get('uses', '')) for st in rel.get('steps', []))
if n_dl != 1:
    errors.append(f"release.yml: release job downloads artifacts {n_dl} times (one merged download)")
if 'build-windows.log' not in str(rel):
    errors.append("release.yml: release job does not strip the build log")

# The release notes must name the files this build actually produces: the Windows
# zip was documented under a name that never existed.
notes = (root / 'RELEASE_NOTES.md').read_text()
zip_name = re.search(r'win64\.zip"?\)', ps1)
version = re.search(r'VERSION = "([^"]+)"', (root / 'gui/backend/version.py').read_text()).group(1)
zip_actual = f"foamflow-studio-{version}-win64.zip"
msi_actual = f"FoamFlow-Studio-{version}-x64.msi"
for name in (zip_actual, msi_actual):
    if name not in notes:
        errors.append(f"RELEASE_NOTES.md does not name {name}")
for stale in ("windows-x64.zip",):
    if stale in notes:
        errors.append(f"RELEASE_NOTES.md advertises {stale}, which nothing produces")

# Signing is optional but the hook must exist and stay optional: an unset secret
# must produce exactly the unsigned build people are told about.
if 'FOAMFLOW_WIN_CERT_BASE64' not in ps1 or 'signtool.exe' not in ps1:
    errors.append("build-windows.ps1 has no optional signing hook")
rel_text = (root / '.github/workflows/release.yml').read_text()
if 'FOAMFLOW_WIN_CERT_BASE64' not in rel_text and 'FOAMFLOW_WIN_CERT_BASE64' in ps1:
    errors.append("release.yml does not pass the signing secrets to the Windows build")
for f in ('RELEASE_NOTES.md', 'docs/PACKAGING.md'):
    if 'SmartScreen' not in (root / f).read_text():
        errors.append(f"{f} does not explain the Windows SmartScreen warning")

# Signing: a configured certificate must never silently ship an unsigned file, and a
# zip is not signable at all.
if re.search(r"signtool failed[^\n]*Write-Warning", ps1):
    errors.append("build-windows.ps1: a failed signature is only a warning")
if re.search(r"Sign-File \$zip", ps1):
    errors.append("build-windows.ps1: signs the .zip (not a PE file — nothing to sign)")
if 'Get-AuthenticodeSignature' not in ps1:
    errors.append("build-windows.ps1: does not verify the signature it applied")
# The exe should carry version metadata: an anonymous binary is what makes the
# SmartScreen dialog so alarming.
spec_txt = (root / 'gui/packaging/windows/foamflow-win.spec').read_text()
if 'version=' not in spec_txt or 'VSVersionInfo' not in spec_txt:
    errors.append("foamflow-win.spec: no file version resource for the exe")

# "$name:" inside a double-quoted string parses as a scoped variable and fails the
# whole script at parse time — that is how the signature check broke the build.
for n, line in enumerate(ps1.splitlines(), 1):
    if line.lstrip().startswith('#'):
        continue
    for m in re.finditer(r'"[^"\n]*\$([A-Za-z_][A-Za-z0-9_]*):(?!:)', line):
        if m.group(1) != "env":
            errors.append(f"build-windows.ps1:{n}: ${m.group(1)}: in a string — write ${{{m.group(1)}}}:")

print(f"folder {coll!r}; {len(errors)} problems")
for e in errors: print("  ✗", e)
if not errors:
    print("Windows packaging is self-consistent: exe name, folder name, shortcuts, "
          "launcher variables.")
sys.exit(1 if errors else 0)
