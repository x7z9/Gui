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
                           timeout=25, text=True)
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
        p = subprocess.run(cmd, shell=True, capture_output=True, text=True,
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
