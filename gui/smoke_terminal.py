#!/usr/bin/env python3
"""Prove the terminal dock is a *real shell*, not a command runner.

The terminal is what makes the GUI usable during a simulation: you type into a
live pty while the solver streams underneath. This script drives that pty through
the same HTTP API the browser uses and checks the behaviours a shell must have:

* state persists between commands (``cd`` then ``pwd``, ``x=1`` then ``echo $x``),
* a program can be interrupted with Ctrl-C,
* output of a long-running command keeps streaming,
* the terminal is rooted in the case you opened it for,
* the OpenFOAM environment is loaded (verified against a prefix that has it),
* killing the terminal closes it cleanly.

    python3 gui/smoke_terminal.py                       # :8000
    python3 gui/smoke_terminal.py --url http://127.0.0.1:8001 --case ofCase

Exit code 0 = the shell behaves.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")
results: list[tuple[bool, str, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    results.append((ok, label, detail))
    print(f"{'✓' if ok else '✗'} {label}" + (f" — {detail}" if detail and not ok else ""),
          flush=True)
    return ok


def call(method: str, path: str, body: dict | None = None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        try:
            return json.loads(exc.read())
        except Exception:
            return {"ok": False, "error": f"HTTP {exc.code}"}


def text_of(tid: str) -> str:
    body = call("GET", f"/api/term/{tid}/buffer")
    raw = (body.get("data") or {}).get("buffer", "")
    return ANSI.sub("", raw)


def wait_for(tid: str, pattern: str, timeout: float = 8.0) -> tuple[bool, str]:
    end = time.time() + timeout
    txt = ""
    while time.time() < end:
        txt = text_of(tid)
        if re.search(pattern, txt):
            return True, txt
        time.sleep(0.25)
    return False, txt


def main() -> int:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=BASE)
    ap.add_argument("--case", default=None, help="open the terminal inside this case")
    args = ap.parse_args()
    BASE = args.url.rstrip("/")

    print(f"terminal smoke test against {BASE}\n")
    if args.case:
        info = call("GET", f"/api/cases/{args.case}")
        if not info.get("ok"):
            call("POST", "/api/cases", {"kind": "preview", "name": args.case})
    body = call("POST", "/api/term", {"case": args.case, "title": "smoke"})
    if not (body.get("ok") and body.get("data")):
        check(False, "terminal created", str(body)[:200])
        return 1
    term = body["data"]
    tid = term["id"]
    check(True, f"terminal created ({term.get('mode', '?')} mode)")
    time.sleep(1.0)

    # the banner is the shell's prompt, not a typed command: no "echo -e" echo
    head = text_of(tid)
    check("FoamFlow terminal" in head, "banner printed on start", head[:200])
    check("echo -e" not in head, "banner is not an echoed command line", head[:200])

    # the shell is interactive and rooted where we asked
    call("POST", f"/api/term/{tid}/input", {"data": "pwd\n"})
    ok, txt = wait_for(tid, r"/")
    check(ok, "shell answers 'pwd'", txt[-160:])
    if args.case:
        # the echoed prompt (title, cwd) appears above the pwd output
        check(args.case in txt, f"terminal opened inside case {args.case}", txt[-200:])

    # state persists → it is a real shell, not `bash -c` per line
    call("POST", f"/api/term/{tid}/input", {"data": "cd /tmp && touch foamflow_marker\n"})
    time.sleep(1.0)
    call("POST", f"/api/term/{tid}/input", {"data": "pwd\n"})
    ok, txt = wait_for(tid, r"/tmp")
    check(ok, "cd persisted between commands", txt[-160:])
    call("POST", f"/api/term/{tid}/input", {"data": "echo MARKER_$((6*7))\n"})
    ok, txt = wait_for(tid, r"MARKER_42")
    check(ok, "shell arithmetic evaluated in the session", txt[-160:])
    call("POST", f"/api/term/{tid}/input", {"data": "export FF_X=hello\n"})
    time.sleep(0.6)
    call("POST", f"/api/term/{tid}/input", {"data": "echo got_$FF_X\n"})
    ok, txt = wait_for(tid, r"got_hello")
    check(ok, "exported variable survives to the next line", txt[-160:])

    # a foreground program can be interrupted
    call("POST", f"/api/term/{tid}/input", {"data": "echo BEFORE_LOOP; sleep 120; echo AFTER_LOOP\n"})
    ok, txt = wait_for(tid, r"BEFORE_LOOP", timeout=6)
    check(ok, "long command started", txt[-120:])
    call("POST", f"/api/term/{tid}/interrupt")
    time.sleep(1.5)
    call("POST", f"/api/term/{tid}/input", {"data": "echo STILL_ALIVE\n"})
    ok, txt = wait_for(tid, r"STILL_ALIVE", timeout=8)
    check(ok, "Ctrl-C stopped the program, shell still alive", txt[-200:])

    # OpenFOAM environment (only when the server has it)
    status = (call("GET", "/api/system/status").get("data") or {}).get("openfoam") or {}
    if status.get("installed"):
        call("POST", f"/api/term/{tid}/input", {"data": "echo WMV=$WM_PROJECT_VERSION; command -v foamRun\n"})
        ok, txt = wait_for(tid, r"WMV=")
        check(ok and "foamRun" in txt, "OpenFOAM environment is loaded in the shell", txt[-200:])
    else:
        check(True, "OpenFOAM environment check skipped (not installed on this machine)")

    # tabs are independent
    tab2 = (call("POST", "/api/term", {"title": "second"}) or {}).get("data") or {}
    if tab2.get("id"):
        call("POST", f"/api/term/{tab2['id']}/input", {"data": "pwd\n"})
        home = (tab2.get("cwd") or "").rstrip("/")
        # wait for the *output* of pwd, not for the echoed command line
        ok2, t2 = wait_for(tab2["id"], r"\bpwd\b[^\n]*\n[^\n]*\b" + re.escape(home) + r"\b")
        after = t2.split("pwd")[-1]
        # it starts where it was opened, not where the first tab cd-ed.  Compare
        # the pwd *output line* with the tab's cwd: a substring test is wrong when
        # the workspace itself lives under /tmp (it does in the fake-OF prefix).
        lines = [ln.strip() for ln in after.splitlines() if ln.strip().endswith(("/cases", "/tmp"))]
        check(bool(home) and home in lines,
              "a second terminal starts in its own directory, independent of the first",
              f"home={home} lines={lines[:4]}")
        tabs = call("GET", "/api/term").get("data") or []
        check(len(tabs) >= 2, f"terminal list shows both tabs ({len(tabs)})")
        call("DELETE", f"/api/term/{tab2['id']}")

    call("DELETE", f"/api/term/{tid}")
    time.sleep(0.8)
    tabs = call("GET", "/api/term").get("data") or []
    check(all(t["id"] != tid for t in tabs), "terminal closed and removed")

    bad = [r for r in results if not r[0]]
    print(f"\n{len(results) - len(bad)}/{len(results)} terminal checks passed")
    if bad:
        for _, label, detail in bad:
            print(f"  • {label}: {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
