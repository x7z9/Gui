"""
FoamFlow Studio — shared configuration.

One place that answers: where do cases live, where is OpenFOAM, which python,
which binaries?  Everything is overridable with environment variables so the
GUI can be run on any machine without editing code.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]          # .../Gui, or the install prefix
PKG_DIR = Path(__file__).resolve().parent                # .../gui/backend (or site-packages/…/backend)
GUI_DIR = Path(os.environ.get("FOAMFLOW_GUI_DIR", PKG_DIR.parent)).resolve()
FRONTEND_DIR = GUI_DIR / "frontend"
DEMO_DIR = PKG_DIR / "demo"                              # packaged demo solver
AUTOMATION_DIR = GUI_DIR / "automation"
DOCS_DIR = REPO_ROOT / "docs"


def _default_workspace() -> Path:
    """Repo checkout -> gui/workspace (git-ignored), installed package -> XDG data."""
    if (GUI_DIR / "run.sh").exists():
        return GUI_DIR / "workspace"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "foamflow-studio"


# Where user cases / runs are written.  Kept outside git (see .gitignore).
# Text from every child process is UTF-8: on Windows the default is the console code
# page (cp1252), where one UTF-8 byte raises UnicodeDecodeError instead of returning a
# result. errors="replace" keeps a stray byte from killing a request.
SUBPROCESS_TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}

WORKSPACE = Path(os.environ.get("FOAMGUI_WORKSPACE", _default_workspace())).resolve()
CASES_DIR = WORKSPACE / "cases"
RUNS_DIR = WORKSPACE / "runs"
REPORTS_DIR = WORKSPACE / "reports"
DATASETS_DIR = WORKSPACE / "datasets"
MODELS_DIR = WORKSPACE / "models"
PACKAGES_DIR = WORKSPACE / "packages"
TUTORIALS_STAGED = WORKSPACE / "tutorials"
for _d in (WORKSPACE, CASES_DIR, RUNS_DIR, REPORTS_DIR, DATASETS_DIR,
           MODELS_DIR, PACKAGES_DIR, TUTORIALS_STAGED):
    _d.mkdir(parents=True, exist_ok=True)

VENV_DIR = Path(os.environ.get("FOAMGUI_VENV", WORKSPACE / ".venv"))
VENV_PYTHON = VENV_DIR / "bin" / "python"

# --------------------------------------------------------------------------
# OpenFOAM installation (openfoam.org, version 14)
# --------------------------------------------------------------------------
OF_SOURCE = Path(os.environ.get("FOAMGUI_OF_SOURCE", REPO_ROOT / "OpenFOAM-14"))
THIRDPARTY = Path(os.environ.get("FOAMGUI_THIRDPARTY", REPO_ROOT / "thirdparty"))
OF_USER_DIR = Path(os.environ.get("FOAMGUI_OF_USER_DIR", Path.home() / "OpenFOAM"))
OF_PLATFORM_BIN = Path(os.environ.get("FOAMGUI_OF_BIN", OF_USER_DIR / "platforms" / "linux64GccDPInt32Opt" / "bin"))
OF_BASHRC = OF_USER_DIR / "etc" / "bashrc"
OF_PROBE_FILE = WORKSPACE / "openfoam_env.json"          # cached probe result

# Absolute path of the tutorial tree inside the vendored sources
TUTORIALS_SRC = OF_SOURCE / "tutorials"

# Timeouts (seconds)
PROBE_TIMEOUT = 60
BUILD_TIMEOUT = 3 * 60 * 60


# Shell invocation for command strings.  ``-l`` makes bash read /etc/profile, whose
# ``for`` loops in this image leak an invalid ``return`` into the job's stdin — so
# jobs that do not need a profile use a plain non-interactive shell.
SHELL = ["bash", "-c"]


def bash(script: str) -> list[str]:
    """argv for running a shell command string (prefer this over ``-lc``)."""
    return [*SHELL, script]


def which(cmd: str) -> str | None:
    """`which` that also looks in common OpenFOAM locations."""
    found = shutil.which(cmd)
    if found:
        return found
    for base in (OF_PLATFORM_BIN, OF_USER_DIR / "platforms" / "linux64GccDPInt32Opt" / "bin"):
        cand = base / cmd
        if cand.exists():
            return str(cand)
    return None


def platform_libdir() -> Path:
    """platforms/<WM_OPTIONS>/lib next to the bin dir if possible."""
    return OF_PLATFORM_BIN.parent / "lib"
