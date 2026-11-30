"""
FoamFlow Studio -- command line entry point package.

The GUI itself lives in ``backend`` (FastAPI + websocket bus) and ``frontend``
(plain ES modules).  This package is the *launcher*: the thing a Linux package
installs as ``/usr/bin/foamflow`` and the desktop entry starts.
"""
from __future__ import annotations

try:                                    # installed wheel / system package
    from backend.version import VERSION
except Exception:                       # repo checkout: `python -m gui.foamflow`
    from ..backend.version import VERSION  # type: ignore

__version__ = VERSION
__all__ = ["__version__"]
