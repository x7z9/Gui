# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for FoamFlow Studio on Windows.

Build (on a Windows runner):

    py -m pip install pyinstaller
    py -m PyInstaller gui/packaging/windows/foamflow-win.spec --noconfirm

Produces ``dist/FoamFlow Studio/FoamFlow Studio.exe`` plus the front-end and demo
files.  The
result is one folder (not one file): the case workspace is a real directory tree
that users edit, and a one-file exe would unpack itself to a temp folder on every
start, which is slow and hides their files.

The launcher is ``gui/foamflow/entry.py``; ``FOAMFLOW_GUI_DIR`` tells the backend
where the front-end and automation folders ended up.
"""
import os
import sys
from pathlib import Path

REPO = Path(SPECPATH).resolve().parents[2]          # .../<repo>
_here = Path(SPECPATH).resolve()
for _cand in (_here.parents[2], _here.parents[1], _here.parents[0]):   # repo → gui → packaging
    if (_cand / "gui" / "frontend" / "index.html").exists():
        REPO = _cand
GUI = REPO / "gui"
assert (GUI / "frontend" / "index.html").exists(), f"front-end not found under {GUI}"

datas = [
    (str(GUI / "frontend"), "gui/frontend"),
    (str(GUI / "automation"), "gui/automation"),
    (str(GUI / "backend" / "demo"), "gui/backend/demo"),
    (str(GUI / "backend" / "content"), "gui/backend/content"),
    (str(REPO / "docs"), "docs"),
]
for extra in ("README.md", "CHANGELOG.md", "RELEASE_NOTES.md", "LICENSE"):
    if (REPO / extra).exists():
        datas.append((str(REPO / extra), "."))
# the vendored OpenFOAM sources are NOT bundled (600 MB+): the Install page builds
# them from a checkout or uses an installed copy.

hiddenimports = [
    "uvicorn.logging", "uvicorn.loops", "uvicorn.loops.auto",
    "uvicorn.protocols", "uvicorn.protocols.http", "uvicorn.protocols.http.auto",
    "uvicorn.protocols.websockets", "uvicorn.protocols.websockets.auto",
    "uvicorn.lifespan", "uvicorn.lifespan.on",
    "gui.backend.server", "gui.backend.terminal",
]

a = Analysis(
    [str(GUI / "foamflow" / "entry.py")],
    pathex=[str(GUI)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "test", "unittest", "pydoc_data"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="FoamFlow Studio",     # the name the zip, the shortcut and the MSI use
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,              # a console is the honest place for solver logs
    icon=(str(REPO / "gui/packaging/windows/foamflow.ico")
          if (REPO / "gui/packaging/windows/foamflow.ico").exists() else None),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="FoamFlow Studio",
)
