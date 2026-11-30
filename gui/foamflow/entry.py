#!/usr/bin/env python3
"""Frozen-build entry point.

PyInstaller runs this file as ``__main__``; the package import path is different
from a ``pip`` install (the modules live under ``gui/``), so we put that folder on
``sys.path`` before importing the launcher.  Keeping this tiny and explicit is the
reason a Windows build never needs a sitecustomize hack.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    # datas were collected under "gui/", so that is the import root
    for candidate in (base / "gui", base):
        if (candidate / "foamflow" / "cli.py").exists() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
    os.environ.setdefault("FOAMFLOW_GUI_DIR", str(base / "gui"))

from foamflow.cli import main   # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
