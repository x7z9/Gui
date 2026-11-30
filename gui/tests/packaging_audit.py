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

# The publisher must be given existing files: softprops/action-gh-release fails the
# step on a glob that matches nothing, which is what broke the Linux job twice.
rel = (root / '.github/workflows/release.yml').read_text()
if 'upload-files.txt' not in rel:
    errors.append("release.yml: the release file list is not filtered to existing files")
if re.search(r"^\s+dist/\*", rel, re.M):
    errors.append("release.yml: passes raw dist globs to the release publisher")

# WiX authoring rules candle rejects with CNDL0062: a Component nested under a
# Directory must not repeat @Directory (that silently produced no .wixobj).
for m in re.finditer(r"<Component\b[^>]*>", wxs):
    if 'Directory="' in m.group(0):
        errors.append(f"foamflow.wxs: nested Component repeats @Directory: {m.group(0)[:60]}")
if wxs.count('Id="DesktopFolder"') != 1:
    errors.append("foamflow.wxs: DesktopFolder must be declared exactly once")
# candle must be checked, not just light — otherwise its error hides behind LGHT0103
for tool, out in (("candle.exe", "$appObj"), ("candle.exe", "$harvestObj"), ("heat.exe", "$harvest")):
    call = ps1.find(f'& (Join-Path $wix "{tool}")')
    if call == -1:
        errors.append(f"build-windows.ps1 never runs {tool}")
        continue
    # the guard must mention both the exit code and the file that must exist
    guard = ps1[call:call + 700]
    if "LASTEXITCODE" not in guard or "Test-Path" not in guard:
        errors.append(f"build-windows.ps1 does not verify {tool} (exit code and output file)")

# The MSI is per-user by design; light must suppress the ICEs that assume otherwise.
if 'InstallScope="perUser"' in wxs or 'LocalAppDataFolder' in wxs:
    for ice in ("ICE38", "ICE64"):
        if f"-sice:{ice}" not in ps1:
            errors.append(f"build-windows.ps1: per-user MSI must suppress {ice}")

# -Include is inert without a wildcard path: that made the checksum step see no files
for m in re.finditer(r"Get-ChildItem[^\n]*-Include", ps1):
    if '\\*' not in m.group(0) and '*' not in m.group(0).split('-Include')[0]:
        errors.append("build-windows.ps1: Get-ChildItem -Include needs a wildcard path")

print(f"folder {coll!r}; {len(errors)} problems")
for e in errors: print("  ✗", e)
if not errors:
    print("Windows packaging is self-consistent: exe name, folder name, shortcuts, "
          "launcher variables.")
sys.exit(1 if errors else 0)
