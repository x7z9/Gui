#!/usr/bin/env python3
"""
foamflow --FoamFlow Studio launcher.

    foamflow                 open the app (desktop window if possible, else browser)
    foamflow --serve         start the server and print the URL (headless / remote)
    foamflow --port 9000     pick the port (default 8000, next free one if taken)
    foamflow --open          start the server *and* the desktop window
    foamflow --diagnose      print everything a bug report needs, then exit
    foamflow --version       print the version
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))          # so `backend` is importable


def _version() -> str:
    try:
        from backend.version import VERSION
        return VERSION
    except Exception:
        try:
            from ..backend.version import VERSION
            return VERSION
        except Exception:
            return "0.0.0"


def free_port(preferred: int = 8000, host: str = "127.0.0.1") -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 50)):
        with socket.socket() as s:
            try:
                s.bind((host, port))
                return port
            except OSError:
                continue
    raise SystemExit(f"no free port near {preferred}")


def wait_for(url: str, timeout: float = 30.0) -> bool:
    import urllib.request
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url + "/api/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.25)
    return False


REQUIRED = {"uvicorn": "uvicorn", "fastapi": "fastapi"}
BOOTSTRAP_PACKAGES = ["fastapi>=0.110", "uvicorn>=0.27"]


IS_WINDOWS = os.name == "nt"


def _data_dir() -> Path:
    """Per-user data directory, on every platform.

    Windows uses %LOCALAPPDATA%, macOS ~/Library/Application Support, and the XDG
    path elsewhere — the same rule the Qt/pywebview apps follow, so an uninstall
    that cleans one of them cleans the others.
    """
    if IS_WINDOWS:
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
        return base / "FoamFlow Studio"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "FoamFlow Studio"
    base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    return base / "foamflow-studio"


def _venv_python(venv: Path) -> Path:
    """A venv's interpreter: bin/python on POSIX, Scripts/python.exe on Windows."""
    return venv / ("Scripts/python.exe" if IS_WINDOWS else "bin/python")


def _private_venv() -> Path:
    """Where a self-bootstrapped environment lives (per user, per app)."""
    return Path(os.environ.get("FOAMFLOW_VENV", _data_dir() / ".venv"))


def _bootstrap() -> str | None:
    """Create a private venv with the two runtime deps. Returns its python or None.

    A distributed .deb/tarball cannot assume the system Python already has
    FastAPI.  Rather than fail with a traceback we build a small venv next to the
    user's workspace and use it; the GUI itself is unchanged.  Disable with
    FOAMFLOW_NO_AUTOINSTALL=1 (offline installs / package managers that provide
    python3-fastapi).
    """
    if os.environ.get("FOAMFLOW_NO_AUTOINSTALL"):
        return None
    venv = _private_venv()
    py = _venv_python(venv)
    try:
        if not py.exists():
            print(f"first run: creating a private environment in {venv} …", flush=True)
            if subprocess.run([sys.executable, "-m", "venv", str(venv)],
                              capture_output=True, timeout=180).returncode:
                return None
        print("installing fastapi and uvicorn (one time) …", flush=True)
        r = subprocess.run([str(py), "-m", "pip", "install", "-q", "--disable-pip-version-check",
                            *BOOTSTRAP_PACKAGES], capture_output=True, text=True, timeout=600)
        if r.returncode:
            print((r.stdout or "")[-600:], (r.stderr or "")[-600:], file=sys.stderr)
            return None
        return str(py)
    except Exception as exc:                      # no network, no venv module, timeout
        print(f"could not prepare the environment: {exc}", file=sys.stderr)
        return None


def _reexec(python: str, argv: list[str]) -> None:
    """Restart the launcher inside the bootstrapped environment.

    ``os.execv`` exists on Windows but does not really replace the process (the
    console stays attached to the old one and Ctrl-C lands in the wrong place), so
    there we spawn and forward the exit code instead.
    """
    cmd = [python, "-c",
           "import sys; sys.path.insert(0, sys.argv[1]); "
           "from foamflow.cli import main; sys.exit(main(sys.argv[2:]))",
           str(HERE.parent), *argv]
    if IS_WINDOWS:
        sys.stdout.flush(); sys.stderr.flush()
        raise SystemExit(subprocess.call(cmd))
    os.execv(python, cmd)


def _missing_deps() -> list[str]:
    import importlib.util
    return [pkg for mod, pkg in REQUIRED.items() if importlib.util.find_spec(mod) is None]


def serve(host: str, port: int, token: str | None):
    os.environ.setdefault("FOAMFLOW_APP_NAME", "FoamFlow Studio")
    if token:
        os.environ["FOAMGUI_AUTH_TOKEN"] = token
    missing = _missing_deps()
    if missing:
        # A traceback is the wrong answer for "you installed it without its
        # dependencies": either prepare a private environment or say exactly what
        # to install.
        python = _bootstrap()
        if python:
            _reexec(python, sys.argv[1:])
            return
        print(f"FoamFlow Studio cannot start: missing {', '.join(missing)}.\n"
              f"  pip install {' '.join(missing)}      # or: pip install 'foamflow-studio'\n"
              + ("  Windows: py -m pip install fastapi uvicorn\n" if IS_WINDOWS else
                 "  Debian/Ubuntu: sudo apt install python3-fastapi python3-uvicorn\n"),
              file=sys.stderr, end="")
        return
    import uvicorn
    from backend.server import app
    uvicorn.run(app, host=host, port=port, log_level=os.environ.get("FOAMFLOW_LOG", "warning"))


def open_window(url: str, token: str | None) -> bool:
    """A real window: WebKitGTK through pywebview, or Electron, or a browser."""
    if os.environ.get("FOAMFLOW_NO_WINDOW"):
        return False
    try:
        import webview  # type: ignore
    except Exception:
        webview = None
    if webview is not None:
        os.environ["FOAMFLOW_DESKTOP"] = "1"
        webview.create_window("FoamFlow Studio", url, width=1440, height=940,
                              min_size=(1024, 700), text_select=True)
        webview.start()
        return True
    return False


def diagnose() -> int:
    try:
        from backend import config as C, openfoam, version
    except Exception:
        from ..backend import config as C, openfoam, version  # type: ignore
    probe = openfoam.probe(refresh=True)
    rep = {
        "app": version.info(),
        "workspace": str(C.WORKSPACE),
        "frontend": str(C.FRONTEND_DIR),
        "venv": str(C.VENV_DIR),
        "openfoam": {k: probe.get(k) for k in
                     ("installed", "version", "can_build", "build_missing", "WM_PROJECT_DIR")},
        "binaries": {k: (v or {}).get("path") for k, v in (probe.get("binaries") or {}).items()},
        "python": sys.executable,
        "headless": not bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")),
        "writable_workspace": os.access(C.WORKSPACE, os.W_OK),
        "disk_free_gb": round(shutil.disk_usage(C.WORKSPACE).free / 1e9, 1),
    }
    print(json.dumps(rep, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="foamflow", description="FoamFlow Studio — OpenFOAM v14 workbench")
    ap.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"),
                    help="bind address (0.0.0.0 to allow the network, default 127.0.0.1)")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 8000)))
    ap.add_argument("--serve", action="store_true", help="run in the foreground, print the URL")
    ap.add_argument("--open", dest="open_window_flag", action="store_true",
                    help="open the desktop window")
    ap.add_argument("--no-browser", action="store_true", help="never open a browser")
    ap.add_argument("--token", nargs="?", const="auto", default=os.environ.get("FOAMGUI_AUTH_TOKEN"),
                    help="require a shared secret on every API call (default: auto when bound to 0.0.0.0)")
    ap.add_argument("--workspace", help="directory for cases, runs, reports (default: XDG data dir)")
    ap.add_argument("--log-level", default=os.environ.get("FOAMFLOW_LOG", "warning"),
                    choices=["critical", "error", "warning", "info", "debug"],
                    help="server log verbosity (default: warning; use info when a bug needs tracing)")
    ap.add_argument("--diagnose", action="store_true")
    ap.add_argument("--version", action="store_true")
    args = ap.parse_args(argv)

    if args.version:
        print(f"FoamFlow Studio {_version()}")
        return 0
    if args.diagnose:
        return diagnose()
    if args.workspace:
        os.environ["FOAMGUI_WORKSPACE"] = str(Path(args.workspace).expanduser().resolve())
    os.environ["FOAMFLOW_LOG"] = args.log_level

    token = args.token
    if token == "auto" or (token is None and args.host not in ("127.0.0.1", "localhost", "::1")):
        from backend import security          # noqa: E402  (path set above)
        token = security.random_token()
        print(f"access token: {token}")

    port = free_port(args.port, "127.0.0.1" if args.host in ("127.0.0.1", "::1") else "0.0.0.0")
    url = f"http://{'127.0.0.1' if args.host in ('0.0.0.0', '::') else args.host}:{port}/"
    if token:
        url = f"{url}?token={token}"

    if args.serve:
        print(f"FoamFlow Studio {_version()} on {url}")
        try:
            serve(args.host, port, token)
        except KeyboardInterrupt:
            return 0
        return 0

    # window / browser mode: server in a thread, UI in the foreground
    t = threading.Thread(target=serve, args=(args.host, port, token), daemon=True)
    t.start()
    wait_for(f"http://127.0.0.1:{port}")
    opened = False
    if args.open_window_flag or not args.no_browser:
        opened = open_window(url, token)
    if not opened and not args.no_browser:
        webbrowser.open(url)
        print(f"opened {url}")
    try:
        while t.is_alive():
            t.join(0.5)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
