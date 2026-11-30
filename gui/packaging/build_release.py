#!/usr/bin/env python3
"""
Build the Linux release artifacts for FoamFlow Studio.

    python3 gui/packaging/build_release.py                 # all artifacts into dist/
    python3 gui/packaging/build_release.py --only deb      # one of: wheel tar deb appdir
    python3 gui/packaging/build_release.py --check         # verify an existing dist/

Artifacts
    foamflow_studio-<v>-py3-none-any.whl   pip install foamflow-studio
    foamflow-studio-<v>.tar.gz             portable binary-ish bundle, no root:
                                           ./install.sh && ./foamflow
    foamflow-studio_<v>_amd64.deb          apt install ./…deb  (needs root)
    FoamFlow-Studio-<v>-x86_64.AppDir/     folder that appimagetool turns into an
                                           AppImage on a machine that has it

Nothing here needs network access, root, or a compiler; the packages are pure
Python plus the static front end.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

PKG = Path(__file__).resolve().parent
GUI = PKG.parent
REPO = GUI.parent

APP = "foamflow-studio"
DIST = REPO / "dist"

# what goes into every artifact
COPY_DIRS = ["frontend", "backend", "foamflow", "automation", "desktop"]
COPY_FILES = ["requirements.txt", "run.sh"]
DOC_FILES = [("README.md", REPO / "README.md"), ("LICENSE", REPO / "LICENSE"),
             ("CHANGELOG.md", REPO / "CHANGELOG.md"),
             ("GUI-WORKFLOWS.md", REPO / "docs" / "GUI-WORKFLOWS.md")]


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def version() -> str:
    """Read the version without importing the backend (no side effects)."""
    for line in (GUI / "backend" / "version.py").read_text().splitlines():
        if line.startswith("VERSION = "):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("no VERSION found in backend/version.py")


def ignored(path: Path) -> bool:
    parts = set(path.parts)
    return bool(parts & {"__pycache__", "node_modules", "workspace", ".venv", "dist", ".git"}) \
        or path.suffix in (".pyc", ".pyo")


def tree_files(root: Path) -> list[Path]:
    out = []
    for p in sorted(root.rglob("*")):
        if p.is_file() and not ignored(p.relative_to(root)):
            out.append(p)
    return out


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


V = version()


def write_launcher(dst: Path, style: str = "sh") -> None:
    if style == "sh":
        dst.write_text(f"""#!/bin/sh
# FoamFlow Studio {V} — launcher for the portable bundle
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
PYTHON="${{FOAMFLOW_PYTHON:-python3}}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python3 is required (sudo apt install python3 python3-venv)" >&2; exit 127
fi
exec "$PYTHON" -c 'import sys; lib = sys.argv.pop(1); sys.path.insert(0, lib); from foamflow.cli import main; sys.exit(main())' \\
     "$here/lib" "$@"
""")
        dst.chmod(0o755)


def stage_common(dst: Path) -> None:
    """Copy the application into dst (shared by every artifact)."""
    for d in COPY_DIRS:
        src = GUI / d
        if not src.exists():
            continue
        target = dst / d if d != "foamflow" else dst / "foamflow"
        shutil.copytree(src, target, ignore=shutil.ignore_patterns(
            "__pycache__", "*.pyc", "workspace", "node_modules", ".venv"))
    for f in COPY_FILES:
        src = GUI / f
        if src.exists():
            shutil.copy2(src, dst / f)


# --------------------------------------------------------------------------
# 1. wheel
# --------------------------------------------------------------------------
def build_wheel() -> Path:
    out = DIST / "wheel"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    st = subprocess.run([sys.executable, "-m", "pip", "wheel", "--no-deps", "--no-build-isolation",
                         "-w", str(out), str(GUI)], capture_output=True, text=True)
    if st.returncode != 0:
        print(st.stdout[-3000:]); print(st.stderr[-3000:])
        raise SystemExit("wheel build failed")
    whl = next(out.glob("*.whl"))
    final = DIST / whl.name
    shutil.move(str(whl), final)
    return final


# --------------------------------------------------------------------------
# 2. portable tarball
# --------------------------------------------------------------------------
def build_tar() -> Path:
    root = DIST / f"{APP}-{V}"
    shutil.rmtree(root, ignore_errors=True)
    lib = root / "lib"
    lib.mkdir(parents=True)
    stage_common(lib)
    (root / "share").mkdir()
    for name, src in DOC_FILES:
        if src.exists():
            shutil.copy2(src, root / "share" / name)
    shutil.copy2(PKG / "icons" / "ff-512.png", root / "share" / "icon.png")
    (root / "install.sh").write_text(f"""#!/bin/sh
# FoamFlow Studio {V} — per-user install (no root needed)
set -e
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
prefix="${{PREFIX:-$HOME/.local}}"
mkdir -p "$prefix/opt/foamflow-studio" "$prefix/bin" "$prefix/share/applications" \\
         "$prefix/share/icons/hicolor/512x512/apps"
cp -a "$here/lib/." "$prefix/opt/foamflow-studio/"
cat > "$prefix/bin/foamflow" <<LAUNCHER
#!/bin/sh
exec python3 -c 'import sys; sys.path.insert(0, "'"$prefix"'/opt/foamflow-studio"); from foamflow.cli import main; sys.exit(main())' "\$@"
LAUNCHER
chmod +x "$prefix/bin/foamflow"
cp "$here/share/icon.png" "$prefix/share/icons/hicolor/512x512/apps/foamflow-studio.png"
sed "s|Exec=foamflow|Exec=$prefix/bin/foamflow|" "$here/share/FoamFlow-Studio.desktop" \\
    > "$prefix/share/applications/foamflow-studio.desktop"
echo "installed to $prefix/opt/foamflow-studio — run: $prefix/bin/foamflow"
""")
    (root / "install.sh").chmod(0o755)
    (root / "foamflow").symlink_to(Path("lib") / "run.sh")
    write_launcher(root / "foamflow.sh")
    shutil.copy2(PKG / "foamflow-studio.desktop", root / "share" / "FoamFlow-Studio.desktop")
    tar = DIST / f"{APP}-{V}.tar.gz"
    with tarfile.open(tar, "w:gz") as t:
        t.add(root, arcname=f"{APP}-{V}")
    return tar


# --------------------------------------------------------------------------
# 3. .deb
# --------------------------------------------------------------------------
def build_deb() -> Path:
    from_python = DIST / f"{APP}_{V}_all"
    shutil.rmtree(from_python, ignore_errors=True)
    root = from_python
    (root / "DEBIAN").mkdir(parents=True)
    appdir = root / "usr" / "lib" / "foamflow-studio"
    stage_common(appdir)
    share = root / "usr" / "share"
    (share / "applications").mkdir(parents=True)
    (share / "metainfo").mkdir(parents=True)
    for px in (512, 256, 128, 64, 48, 32):
        d = share / "icons" / "hicolor" / f"{px}x{px}" / "apps"
        d.mkdir(parents=True)
        shutil.copy2(PKG / "icons" / f"ff-{px}.png", d / "foamflow-studio.png")
    svg = share / "icons" / "hicolor" / "scalable" / "apps"
    svg.mkdir(parents=True)
    shutil.copy2(PKG / "icons" / "ff.svg", svg / "foamflow-studio.svg")
    shutil.copy2(PKG / "foamflow-studio.desktop", share / "applications" / "foamflow-studio.desktop")
    shutil.copy2(PKG / "foamflow-studio.appdata.xml", share / "metainfo" / "io.github.x7z9.FoamFlowStudio.appdata.xml")
    doc = root / "usr" / "share" / "doc" / APP
    doc.mkdir(parents=True)
    for name, src in DOC_FILES:
        if src.exists():
            shutil.copy2(src, doc / name)
    (root / "usr" / "bin").mkdir(parents=True)
    launcher = root / "usr" / "bin" / "foamflow"
    launcher.write_text(f"""#!/bin/sh
# FoamFlow Studio {V} (Debian package launcher)
PYTHON="${{FOAMFLOW_PYTHON:-python3}}"
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python3 is required: sudo apt install python3" >&2; exit 127
fi
exec "$PYTHON" -c 'import sys; sys.path.insert(0, "/usr/lib/foamflow-studio"); from foamflow.cli import main; sys.exit(main())' "$@"
""")
    launcher.chmod(0o755)
    size = sum(f.stat().st_size for f in from_python.rglob("*") if f.is_file())
    (root / "DEBIAN" / "control").write_text(f"""Package: {APP}
Version: {V}
Section: science
Priority: optional
Architecture: all
Maintainer: Yadagiri <x7z9@users.noreply.github.com>
Installed-Size: {max(1, size // 1024)}
Depends: python3 (>= 3.10), python3-venv, python3-pip
Recommends: python3-numpy, python3-scipy, python3-pandas, python3-matplotlib, python3-sklearn, python3-gi, gir1.2-webkit2-4.1
Suggests: paraview, openfoam
Homepage: https://github.com/x7z9/Gui
Description: Real-time desktop GUI for OpenFOAM v14
 FoamFlow Studio covers the whole OpenFOAM workflow in one window: case creation
 from the shipped tutorials, the mesh pipeline, serial or parallel solves with
 live residuals, Courant number and log output, a real terminal inside the case
 directory, post-processing (fields, forces, probes, reports), Python automation
 and a small machine-learning predictor.
 .
 OpenFOAM itself is not bundled in this package; install it separately or build
 the vendored v14 tree from the Install page.
""")
    (root / "DEBIAN" / "postinst").write_text("""#!/bin/sh
set -e
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database -q /usr/share/applications || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -q -t -f /usr/share/icons/hicolor || true
fi
exit 0
""")
    (root / "DEBIAN" / "postinst").chmod(0o755)
    (root / "DEBIAN" / "prerm").write_text("""#!/bin/sh
set -e
exit 0
""")
    (root / "DEBIAN" / "prerm").chmod(0o755)
    deb = DIST / f"{APP}_{V}_all.deb"
    have_dpkg = shutil.which("dpkg-deb") is not None
    if have_dpkg:
        st = subprocess.run(["dpkg-deb", "--root-owner-group", "-Zgzip", "--build", str(root), str(deb)],
                            capture_output=True, text=True)
        if st.returncode != 0:
            print(st.stdout[-2000:], st.stderr[-2000:])
            raise SystemExit("dpkg-deb failed")
    else:
        deb = _deb_from_ar(root, deb)
    return deb


def _deb_from_ar(root: Path, out: Path) -> Path:
    """Fallback for machines without dpkg: build the ar archive ourselves."""
    work = DIST / "_debwork"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    data_tar = work / "data.tar.gz"
    ctrl_tar = work / "control.tar.gz"
    with tarfile.open(data_tar, "w:gz") as t:
        for p in sorted(root.rglob("*")):
            if p.parts[len(root.parts)] == "DEBIAN":
                continue
            t.add(p, arcname=str(p.relative_to(root)), recursive=False)
    with tarfile.open(ctrl_tar, "w:gz") as t:
        t.add(root / "DEBIAN" / "control", arcname="./control")
    with open(out, "wb") as f:
        f.write(b"!<arch>\n")
        for name, path in (("debian-binary", None), ("control.tar.gz", ctrl_tar),
                           ("data.tar.gz", data_tar)):
            body = b"2.0\n" if path is None else path.read_bytes()
            hdr = f"{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(body):<10}`\n".encode()
            f.write(hdr + body + (b"\n" if len(body) % 2 else b""))
    return out


# --------------------------------------------------------------------------
# 4. AppDir
# --------------------------------------------------------------------------
def build_appdir() -> Path:
    root = DIST / f"FoamFlow-Studio-{V}-x86_64.AppDir"
    shutil.rmtree(root, ignore_errors=True)
    (root / "usr" / "lib" / APP).mkdir(parents=True)
    stage_common(root / "usr" / "lib" / APP)
    (root / "usr" / "bin").mkdir(parents=True)
    launch = root / "AppRun"
    launch.write_text(f"""#!/bin/sh
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
export FOAMFLOW_APPIMAGE=1
PYTHON="${{FOAMFLOW_PYTHON:-python3}}"
exec "$PYTHON" -c 'import sys; lib = sys.argv.pop(1); sys.path.insert(0, lib); from foamflow.cli import main; sys.exit(main())' \\
     "$here/usr/lib/{APP}" "$@"
""")
    launch.chmod(0o755)
    (root / "usr" / "bin" / "foamflow").symlink_to("../../AppRun")
    shutil.copy2(PKG / "icons" / "ff-512.png", root / f"{APP}.png")
    (root / ".DirIcon").symlink_to(f"{APP}.png")
    shutil.copy2(PKG / "icons" / "ff.svg", root / f"{APP}.svg")
    shutil.copy2(PKG / "foamflow-studio.desktop", root / f"{APP}.desktop")
    meta = root / "usr" / "share" / "metainfo"
    meta.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PKG / "foamflow-studio.appdata.xml",
                 meta / "io.github.x7z9.FoamFlowStudio.appdata.xml")
    # Always ship the AppDir as a tarball: `tar xf` + `./AppRun` runs it without
    # root or an install step, even on a machine without appimagetool.  The
    # single-file .AppImage is produced below when appimagetool is available.
    tarball = DIST / f"FoamFlow-Studio-{V}-x86_64.AppDir.tar.gz"
    with tarfile.open(tarball, "w:gz") as t:
        t.add(root, arcname=root.name)

    # appimagetool, if present, produces the single-file AppImage
    tool = shutil.which("appimagetool")
    if tool:
        env = {**os.environ, "ARCH": "x86_64"}
        subprocess.run([tool, "--no-appstream", str(root), str(DIST / f"FoamFlow-Studio-{V}-x86_64.AppImage")],
                       env=env, check=False)
    return root


# --------------------------------------------------------------------------
# checks / manifest
# --------------------------------------------------------------------------
def check_dist() -> int:
    print(f"verifying {DIST}")
    ok = True
    for p in sorted(DIST.glob("*")):
        if p.is_file():
            print(f"  {p.name:48} {p.stat().st_size / 1e6:8.2f} MB  sha256 {sha256(p)[:16]}…")
    tar_appdir = next(iter(sorted(DIST.glob("*.AppDir.tar.gz"))), None)
    if tar_appdir:
        with tarfile.open(tar_appdir) as t:
            names = t.getnames()
        for must in ("AppRun", "usr/lib/foamflow-studio/backend/server.py"):
            present = any(n.endswith(must) for n in names)
            print(f"  AppDir contains {must}: {present}")
            ok &= present
    deb = next(iter(sorted(DIST.glob("*.deb"))), None)
    if deb and shutil.which("dpkg-deb"):
        r = subprocess.run(["dpkg-deb", "-I", str(deb)], capture_output=True, text=True)
        print("  deb control:", "ok" if r.returncode == 0 else "BROKEN")
        ok &= r.returncode == 0
        r = subprocess.run(["dpkg-deb", "-c", str(deb)], capture_output=True, text=True)
        files = [l for l in r.stdout.splitlines() if "foamflow" in l]
        print(f"  deb files containing 'foamflow': {len(files)}")
        ok &= len(files) > 10
    whl = next(iter(sorted(DIST.glob("*.whl"))), None)
    if whl:
        with zipfile.ZipFile(whl) as z:
            names = z.namelist()
        for must in ("backend/server.py", "frontend/index.html", "foamflow/cli.py"):
            present = any(n.endswith(must) for n in names)
            print(f"  wheel contains {must}: {present}")
            ok &= present
    # NB: two tarballs exist (the code bundle and the AppDir); pick deliberately
    tar = next((p for p in sorted(DIST.glob("*.tar.gz"))
                if not p.name.endswith(".AppDir.tar.gz")), None)
    if tar:
        with tarfile.open(tar) as t:
            names = t.getnames()
        for must in ("install.sh", "lib/backend/server.py", "lib/frontend/index.html"):
            present = any(n.endswith(must) for n in names)
            print(f"  tarball contains {must}: {present}")
            ok &= present
    return 0 if ok else 1


def manifest(paths: list[Path]) -> None:
    lines = [f"# FoamFlow Studio {V} — release artifacts", ""]
    for p in paths:
        if p and Path(p).is_file():
            lines.append(f"{sha256(Path(p))}  {Path(p).name}")
    (DIST / "SHA256SUMS").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=["wheel", "tar", "deb", "appdir"], action="append")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    DIST.mkdir(parents=True, exist_ok=True)
    if args.check:
        return check_dist()
    targets = args.only or ["wheel", "tar", "deb", "appdir"]
    made = []
    for t in targets:
        print(f"building {t} …")
        made.append({"wheel": build_wheel, "tar": build_tar,
                     "deb": build_deb, "appdir": build_appdir}[t]())
    manifest([p for p in made if isinstance(p, Path)])
    return check_dist()


if __name__ == "__main__":
    sys.exit(main())
