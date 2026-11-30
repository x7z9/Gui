"""
FoamFlow Studio — tool registry and managed Python environment.

Two jobs:

1. **Tell the truth about what is available.** For every tool the workflow
   needs (blockMesh, snappyHexMesh, paraFoam, gmsh, python packages, …) report
   found/missing and, if missing, the exact install command.

2. **Run the installs the user asked for** — as a normal job, streamed to the
   browser, visible in history:
   * Python packages → isolated venv at ``gui/workspace/.venv`` (never touches
     system python),
   * system packages → the distro command, printed and optionally executed
     (needs root; the GUI never asks for a password).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config as C, openfoam

PY_STACK = [
    {"pkg": "numpy", "import": "numpy", "why": "arrays — everything numeric"},
    {"pkg": "matplotlib", "import": "matplotlib", "why": "residual / field / force plots"},
    {"pkg": "pandas", "import": "pandas", "why": "CSV datasets for ML"},
    {"pkg": "scikit-learn", "import": "sklearn", "why": "better ML models (optional)"},
    {"pkg": "scipy", "import": "scipy", "why": "faster nearest-cell sampling (optional)"},
    {"pkg": "pyvista", "import": "pyvista", "why": "3-D rendering in Python (optional)"},
]

SYSTEM_TOOLS = [
    {"name": "OpenFOAM 14 (foamRun)", "bin": "foamRun", "kind": "openfoam",
     "apt": "built from source in this repo (see Install)", "why": "the solver engine"},
    {"name": "blockMesh", "bin": "blockMesh", "apt": None, "why": "background mesh"},
    {"name": "snappyHexMesh", "bin": "snappyHexMesh", "apt": None, "why": "STL refinement + layers"},
    {"name": "checkMesh", "bin": "checkMesh", "apt": None, "why": "mesh quality report"},
    {"name": "paraFoam / ParaView", "bin": "paraview", "apt": "paraview", "why": "3-D visualisation"},
    {"name": "mpirun (OpenMPI)", "bin": "mpirun", "apt": "openmpi-bin", "why": "parallel runs"},
    {"name": "gmsh", "bin": "gmsh", "apt": "gmsh", "why": "external mesher"},
    {"name": "gnuplot", "bin": "gnuplot", "apt": "gnuplot", "why": "quick terminal plots"},
]


def python_env_status() -> dict:
    """Which python packages are importable for the GUI (system + venv)?"""
    result = {"venv": str(C.VENV_PYTHON) if C.VENV_PYTHON.exists() else None,
              "python": sys.executable, "packages": []}
    for item in PY_STACK:
        ok_sys = _importable(item["import"], sys.executable)
        ok_venv = bool(C.VENV_PYTHON.exists()) and _importable(item["import"], str(C.VENV_PYTHON))
        result["packages"].append({**item, "system": ok_sys, "venv": ok_venv,
                                   "ok": ok_sys or ok_venv})
    return result


def _importable(module: str, python: str) -> bool:
    try:
        p = subprocess.run([python, "-c", f"import {module}"], capture_output=True,
                           timeout=25, **C.SUBPROCESS_TEXT)
        return p.returncode == 0
    except Exception:
        return False


def system_status() -> list[dict]:
    probe = openfoam.probe()
    bins = probe.get("binaries", {})
    out = []
    for t in SYSTEM_TOOLS:
        path = shutil.which(t["bin"]) or bins.get(t["bin"], {}).get("path")
        out.append({**t, "found": bool(path), "path": path})
    return out


def environment_report() -> dict:
    return {
        "openfoam": openfoam.probe(),
        "systemTools": system_status(),
        "python": python_env_status(),
        "plans": install_commands(),
        "distro": openfoam._distro(),
    }


def install_commands() -> dict:
    plan = openfoam.install_plan()
    return {
        "system": {k: v[0] for k, v in plan["options"].items()},
        "build": plan["steps"][2]["commands"],
        "pythonVenv": [
            f"python3 -m venv {C.VENV_DIR}",
            f"{C.VENV_DIR}/bin/pip install --upgrade pip",
            f"{C.VENV_DIR}/bin/pip install -r {C.REPO_ROOT}/gui/requirements.txt",
        ],
    }


def ensure_venv() -> dict:
    """Create the venv and install gui/requirements.txt into it."""
    cmds = install_commands()["pythonVenv"]
    out = []
    for cmd in cmds:
        p = subprocess.run(cmd, shell=True, capture_output=True, **C.SUBPROCESS_TEXT,
                           timeout=1800)
        out.append({"cmd": cmd, "code": p.returncode,
                    "out": (p.stdout + p.stderr)[-2000:]})
        if p.returncode != 0:
            break
    ok = C.VENV_PYTHON.exists()
    return {"ok": ok, "venv": str(C.VENV_PYTHON) if ok else None, "steps": out}


def runner_command(action: str, packages: list[str] | None = None) -> list[str]:
    """Shell command for the streamed package installs (used by the API)."""
    if action == "python":
        req = C.REPO_ROOT / "gui" / "requirements.txt"
        return C.bash(
                f'python3 -m venv "{C.VENV_DIR}" && '
                f'"{C.VENV_DIR}/bin/pip" install --upgrade pip && '
                f'"{C.VENV_DIR}/bin/pip" install -r "{req}" 2>&1')
    if action == "python-extra":
        pkgs = " ".join(_safe_pkg(p) for p in (packages or [])) or "pyvista"
        return C.bash(f'"{C.VENV_DIR}/bin/pip" install {pkgs} 2>&1')
    if action == "system":
        plan = install_commands()["system"]
        cmds = " && ".join(plan[k] for k in (packages or ["paraview"]) if k in plan)
        return C.bash(cmds + " 2>&1")
    raise ValueError(f"unknown install action {action!r}")


def _safe_pkg(p: str) -> str:
    import re
    if not re.match(r"^[A-Za-z0-9_.\-\[\]>=<,]+$", p):
        raise ValueError(f"unsafe package spec {p!r}")
    return p


# ---------------------------------------------------------------------------
# platform / installation report (the Tools page "diagnose" card)
# ---------------------------------------------------------------------------
def diagnose() -> dict:
    """Everything needed to tell why the app behaves differently on a machine.

    Windows and macOS are first-class for the *GUI*; OpenFOAM itself is not.  The
    report says which of those two situations you are in, rather than leaving the
    user to guess from a failed solver run.
    """
    import json
    import platform as P
    import shutil
    import sys

    from . import config as C, openfoam

    system = P.system()
    probe = {}
    try:
        probe = openfoam.probe()
    except Exception as exc:                       # a broken probe is data too
        probe = {"installed": False, "error": str(exc)}

    # the window: pywebview/WebKitGTK on Linux, WebView2 on Windows, WKWebView on macOS
    window = {"available": False, "kind": "browser"}
    try:
        import importlib.util
        if importlib.util.find_spec("webview"):
            window = {"available": True,
                      "kind": {"Windows": "WebView2 (pywebview)",
                               "Darwin": "WKWebView (pywebview)"}.get(system, "WebKitGTK (pywebview)")}
        else:
            window["hint"] = "pip install pywebview  (Linux also: gir1.2-webkit2-4.1)"
    except Exception:
        pass

    hints = []
    if system == "Windows":
        if not probe.get("installed"):
            hints.append("OpenFOAM does not ship a native Windows build: install WSL2 "
                         "(wsl --install), put OpenFOAM v14 inside it, and point "
                         "FOAMGUI_OF_USER_DIR at the Linux path. The GUI, case editing, "
                         "the demo solver and post-processing all work natively.")
        if not window["available"]:
            hints.append("install WebView2 (ships with Windows 11) and pywebview for a "
                         "native window; otherwise the browser opens")
    if system == "Linux" and not window["available"]:
        hints.append("apt install python3-gi gir1.2-webkit2-4.1 (or pip install pywebview) "
                     "for a native window")
    if not probe.get("installed"):
        hints.append("build the vendored sources on the Install page, or set "
                     "FOAMGUI_OF_USER_DIR to an existing installation")

    ws = C.WORKSPACE
    try:
        free = round(shutil.disk_usage(ws).free / 1e9, 1)
    except OSError:
        free = None
    return {
        "python": {"version": P.python_version(), "executable": sys.executable,
                   "implementation": P.python_implementation()},
        "platform": {"system": system, "machine": P.machine(), "release": P.release(),
                     "frozen": bool(getattr(sys, "frozen", False))},
        "openfoam": {k: probe.get(k) for k in
                     ("installed", "version", "can_build", "build_missing", "WM_PROJECT_DIR", "hint")},
        "window": window,
        "workspace": {"path": str(ws), "writable": os.access(ws, os.W_OK)},
        "disk": {"root": str(ws.anchor or "/"), "freeGb": free},
        "environment": {k: os.environ.get(k) for k in
                        ("FOAMFLOW_GUI_DIR", "FOAMGUI_WORKSPACE", "FOAMGUI_OF_USER_DIR",
                         "FOAMGUI_OF_BIN", "DISPLAY", "WAYLAND_DISPLAY", "WSL_DISTRO_NAME")},
        "hints": hints,
        "json": json.dumps({"system": system}, default=str),
    }
