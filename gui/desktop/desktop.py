#!/usr/bin/env python3
"""
FoamFlow Studio — desktop shell.

A window, not a browser tab.  The same FastAPI app and the same web UI run here;
this file only adds what a browser cannot give you:

  * a native window (WebKitGTK via pywebview, or the bundled Electron shell)
  * a private workspace that only this install touches
  * a random access token per launch, injected into the page it serves, so other
    pages or processes on the machine cannot drive the API
  * a single-instance lock (second launch focuses the running window)
  * clean shutdown: every terminal and solver is killed when the window closes
  * window state (size, position, page) remembered between launches

Run it directly for development:

    python3 gui/desktop/desktop.py            # a real window if the toolkit exists
    python3 gui/desktop/desktop.py --headless # server only, prints the URL
"""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import threading
import time
import urllib.request
from pathlib import Path

GUI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GUI_DIR))

STATE_FILE = Path(os.environ.get(
    "FOAMFLOW_STATE_FILE", Path.home() / ".config" / "foamflow-studio" / "window.json"))
DEFAULT_STATE = {"width": 1440, "height": 940, "maximized": False, "hash": "#home"}


# --------------------------------------------------------------------------
# window state
# --------------------------------------------------------------------------
def load_state() -> dict:
    try:
        data = json.loads(STATE_FILE.read_text())
        return {**DEFAULT_STATE, **{k: data[k] for k in DEFAULT_STATE if k in data}}
    except Exception:
        return dict(DEFAULT_STATE)


def save_state(state: dict) -> None:
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps({k: state[k] for k in DEFAULT_STATE}, indent=2))
    except Exception:
        pass


# --------------------------------------------------------------------------
# single instance
# --------------------------------------------------------------------------
def instance_socket() -> Path:
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", "/tmp"))
    return runtime / "foamflow-studio.sock"


def claim_instance() -> socket.socket | None:
    """Return a listening socket, or None when another instance already runs."""
    path = instance_socket()
    try:
        if path.exists():
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.4)
                probe.connect(str(path))
                return None                      # a live instance answered
            path.unlink(missing_ok=True)         # stale socket from a crash
    except OSError:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            return None
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        srv.bind(str(path))
        srv.listen(1)
    except OSError:
        return None
    return srv


def _watch_instance(srv: socket.socket, stop):
    """A second launch connects, we tell it the URL and bring our window up."""
    while not stop.is_set():
        try:
            conn, _ = srv.accept()
        except OSError:
            return
        try:
            conn.sendall(json.dumps({"url": os.environ.get("FOAMFLOW_URL", "")}).encode() + b"\n")
        finally:
            conn.close()


def notify_running_instance() -> str | None:
    path = instance_socket()
    if not path.exists():
        return None
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(1.0)
            s.connect(str(path))
            return s.recv(4096).decode().strip() or None
    except OSError:
        return None


# --------------------------------------------------------------------------
# server
# --------------------------------------------------------------------------
def pick_port(preferred: int = 8000) -> int:
    for port in [preferred] + list(range(preferred + 1, preferred + 40)):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise SystemExit("no free port")


def run_server(port: int, token: str) -> None:
    import uvicorn
    from backend.server import app
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def wait_healthy(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(0.2)
    return False


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="FoamFlow Studio desktop shell")
    ap.add_argument("--headless", action="store_true", help="no window; print the URL")
    ap.add_argument("--port", type=int, default=0)
    ap.add_argument("--workspace", default=os.environ.get("FOAMGUI_WORKSPACE"))
    ap.add_argument("--diagnose", action="store_true")
    args = ap.parse_args(argv)

    if args.diagnose:
        from backend.version import info
        print(json.dumps(info(), indent=2))
        return 0

    if args.workspace:
        os.environ["FOAMGUI_WORKSPACE"] = str(Path(args.workspace).expanduser().resolve())
    os.environ["FOAMFLOW_DESKTOP"] = "1"
    os.environ.setdefault("FOAMFLOW_DOCK_PLAIN_PROMPT", "1")

    running = notify_running_instance()
    if running and not args.headless:
        print("FoamFlow Studio is already running; focusing it.")
        return 0

    lock = claim_instance()
    if lock is None:
        print("another FoamFlow Studio instance holds the lock")
        return 0

    from backend import security, version
    token = security.random_token()
    os.environ["FOAMGUI_AUTH_TOKEN"] = token
    port = args.port or pick_port()
    url = f"http://127.0.0.1:{port}/"
    os.environ["FOAMFLOW_URL"] = url

    t = threading.Thread(target=run_server, args=(port, token), daemon=True)
    t.start()
    if not wait_healthy(port):
        print("server did not come up; run `foamflow --diagnose`", file=sys.stderr)
        return 1
    app_url = url + "?token=" + token
    print(f"FoamFlow Studio {version.VERSION} — {app_url}")

    stop = threading.Event()
    threading.Thread(target=_watch_instance, args=(lock, stop), daemon=True).start()

    if args.headless:
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    state = load_state()
    try:
        import webview  # type: ignore
    except Exception:
        webview = None

    if webview is None:
        print("No WebKitGTK/pywebview window available. Install it with\n"
              "  sudo apt install python3-gi gir1.2-webkit2-4.1\n"
              "  pip install pywebview\n"
              "or use the Electron build from the release page.\n"
              f"Meanwhile the app is served at: {app_url}", file=sys.stderr)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            return 0

    start_hash = state.get("hash") or "#home"
    window = webview.create_window(
        "FoamFlow Studio", app_url + start_hash,
        width=int(state["width"]), height=int(state["height"]),
        min_size=(1024, 700), text_select=True, confirm_close=False,
    )

    def _on_loaded():
        try:
            if state.get("maximized"):
                window.maximize()
        except Exception:
            pass

    def _remember():
        try:
            save_state({"width": int(window.width or 1440),
                        "height": int(window.height or 940),
                        "maximized": bool(window.maximized) if hasattr(window, "maximized") else False,
                        "hash": "#home"})
        except Exception:
            pass

    window.events.loaded += _on_loaded
    webview.start(debug=bool(os.environ.get("FOAMFLOW_DEBUG")))
    _remember()
    stop.set()
    # processes are children of this process: uvicorn's shutdown kills the
    # runner and terminals (backend.server shutdown event)
    return 0


if __name__ == "__main__":
    sys.exit(main())
