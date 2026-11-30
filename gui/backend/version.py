"""
FoamFlow Studio -- one version number for the GUI, the API, the packages and the
desktop shell.  Bump ``VERSION`` and everything else follows.
"""
from __future__ import annotations

import os
import platform
import subprocess
from pathlib import Path

from .config import SUBPROCESS_TEXT

VERSION = "2.0.3"
APP_NAME = "FoamFlow Studio"
APP_SLUG = "foamflow-studio"
REPO = "x7z9/Gui"
TARGET_OPENFOAM = "14"


def version_tuple(v: str = VERSION) -> tuple[int, ...]:
    core = v.split("-", 1)[0].split("+", 1)[0]
    out = []
    for part in core.split("."):
        try:
            out.append(int(part))
        except ValueError:
            break
    return tuple(out)


def release_channel() -> str:
    return "dev" if version_tuple() and os.environ.get("FOAMFLOW_CHANNEL") == "dev" else "stable"


def git_commit(default: str = "unknown") -> str:
    override = os.environ.get("FOAMFLOW_COMMIT")
    if override:
        return override
    try:
        return subprocess.run(["git", "-C", str(Path(__file__).resolve().parents[2]),
                               "rev-parse", "--short", "HEAD"],
                              capture_output=True, timeout=5,
                              **SUBPROCESS_TEXT).stdout.strip() or default
    except Exception:
        return default


def info() -> dict:
    import sys
    from . import openfoam
    try:
        of = openfoam.probe()
        ofv = of.get("version") or TARGET_OPENFOAM
        installed = bool(of.get("installed"))
    except Exception:
        ofv, installed = TARGET_OPENFOAM, False
    return {
        "name": APP_NAME,
        "version": VERSION,
        "version_tuple": list(version_tuple()),
        "channel": release_channel(),
        "commit": git_commit(),
        "openfoam_target": TARGET_OPENFOAM,
        "openfoam_found": ofv if installed else None,
        "openfoam_installed": installed,
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "machine": platform.machine(),
        "desktop": bool(os.environ.get("FOAMFLOW_DESKTOP")),
        "repo": REPO,
        "releases": f"https://github.com/{REPO}/releases",
    }
