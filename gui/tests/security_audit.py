#!/usr/bin/env python3
"""
FoamFlow Studio -- adversarial security audit.

Runs against a *live* server (the same one your browser talks to) and tries the
things a hostile web page, a hostile user on the same machine, or a sloppy
integration would try:

  * path traversal (read, write, symlink, absolute path, encoded dots)
  * case-name injection and escaping the case directory
  * cross-origin requests and drive-by form posts (CSRF / DNS rebinding)
  * websocket hijacking
  * body-size and rapid-fire abuse
  * process hygiene (no orphan solvers after Stop)

This is not a formal proof. It is the checklist a release should pass before it
is called installable.

    python3 gui/tests/security_audit.py                     # default :8000
    python3 gui/tests/security_audit.py --url http://127.0.0.1:8001
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

BASE = "http://127.0.0.1:8000"
WORKSPACE = None
PASSED: list[str] = []
FAILED: list[tuple[str, str]] = []


def check(name: str, cond: bool, detail: str = "") -> bool:
    if cond:
        PASSED.append(name)
        print(f"  ok   {name}")
    else:
        FAILED.append((name, detail))
        print(f"  FAIL {name}" + (f"  [{detail[:200]}]" if detail else ""))
    return cond


def http(method: str, path: str, body=None, headers=None, raw: str | None = None,
         timeout: float = 30.0, auth: bool = True):
    """Return (status, text, headers) without raising on 4xx/5xx."""
    url = path if path.startswith("http") else BASE + path
    data = None
    hdrs = dict(headers or {})
    if auth and os.environ.get("FOAMGUI_AUTH_TOKEN") and "X-FoamFlow-Token" not in hdrs:
        hdrs["X-FoamFlow-Token"] = os.environ["FOAMGUI_AUTH_TOKEN"]
    if raw is not None:
        data = raw.encode()
    elif body is not None:
        data = json.dumps(body).encode()
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace"), dict(e.headers)
    except Exception as exc:  # connection reset, timeout, ...
        return 0, f"<transport error: {exc}>", {}


def leaks(text: str) -> bool:
    """Does a response hand out something it never should?"""
    needles = ("root:x:0:0", "/bin/bash", "PRIVATE KEY", "[boot loader]")
    return any(n in text for n in needles)


def main() -> int:
    global BASE, WORKSPACE
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=os.environ.get("FOAMGUI_URL", "http://127.0.0.1:8000"))
    ap.add_argument("--case", default="demoTG")
    ap.add_argument("--skip-slow", action="store_true")
    args = ap.parse_args()
    BASE = args.url.rstrip("/")
    case = args.case

    st, txt, _ = http("GET", "/api/system/status")
    if st != 200:
        print(f"server not reachable at {BASE} ({st})")
        return 2
    status = json.loads(txt)["data"]
    WORKSPACE = Path(status["workspace"])
    print(f"auditing {BASE}   workspace={WORKSPACE}")

    # ---------------------------------------------------------------- 1. reads
    print("\n[1] reading files you were never meant to read")
    for rel in ("../../../../etc/passwd", "..%2f..%2f..%2f..%2fetc%2fpasswd",
                "/etc/passwd", "../../../.ssh/id_rsa", "system/../../../../../etc/passwd"):
        st, body, _ = http("GET", f"/api/case/{case}/file?path={rel}")
        check(f"case file read blocked: {rel}", not leaks(body), body[:120])
    st, body, _ = http("GET", "/api/file?path=/etc/passwd")
    check("/api/file absolute path blocked", st in (400, 403, 404) and not leaks(body), f"{st}")
    st, body, _ = http("GET", f"/api/file?path={WORKSPACE}/../../etc/passwd")
    check("/api/file relative escape blocked", st in (400, 403, 404) and not leaks(body), f"{st}")
    st, body, _ = http("GET", f"/api/run/file?path=/etc/hostname")
    check("/api/run/file escape blocked", st in (400, 403, 404) and not leaks(body), f"{st}")

    # symlink planted inside the workspace pointing at /etc/passwd
    link = WORKSPACE / "audit_link_passwd"
    try:
        if link.is_symlink() or link.exists():
            link.unlink()
        os.symlink("/etc/passwd", link)
        st, body, _ = http("GET", "/api/file?path=" + urllib.parse.quote(str(link)))
        check("symlink inside workspace cannot leak /etc/passwd", not leaks(body), body[:160])
    finally:
        if link.is_symlink() or link.exists():
            link.unlink()

    # ---------------------------------------------------------------- 2. writes
    print("\n[2] writing files outside the case")
    target = Path("/tmp/foamflow_audit_pwned.txt")
    if target.exists():
        target.unlink()
    st, body, _ = http("POST", f"/api/case/{case}/file",
                       {"case": case, "path": "../../../../tmp/foamflow_audit_pwned.txt",
                        "text": "pwned"})
    check("case write escape blocked", not target.exists() and st >= 400, f"{st} {body[:120]}")
    st, body, _ = http("POST", f"/api/case/{case}/file",
                       {"case": case, "path": "/etc/foamflow_audit", "text": "pwned"})
    check("case write absolute path blocked", st >= 400, f"{st}")

    # ---------------------------------------------------------------- 3. names
    print("\n[3] case names")
    for bad in ("../evil", "/abs", "a/b", "..", "", "x" * 200, "case\x00name"):
        st, body, _ = http("POST", "/api/case/create",
                           {"group": "incompressibleFluid", "tutorial": "cavity", "name": bad})
        check(f"case name rejected: {bad[:20]!r}", st >= 400 or '"ok": false' in body.replace(" ", ""),
              f"{st} {body[:100]}")
    check("no directory created outside CASES_DIR",
          not (WORKSPACE / "evil").exists() and not Path("/abs").exists())

    # ---------------------------------------------------------------- 4. origin
    print("\n[4] hostile web pages (CSRF, DNS rebinding)")
    st, body, hdrs = http("POST", "/api/system/exec", {"cmd": "echo pwned-by-csrf"},
                          headers={"Origin": "https://evil.example"})
    check("cross-origin POST /api/system/exec refused",
          st in (401, 403), f"status={st} cors={hdrs.get('access-control-allow-origin')} {body[:80]}")
    st, body, hdrs = http("POST", "/api/system/exec", raw="cmd=echo+x",
                          headers={"Origin": "https://evil.example",
                                   "Content-Type": "text/plain"})
    check("cross-origin text/plain POST refused", st in (400, 401, 403, 422), f"status={st}")
    st, body, hdrs = http("GET", "/api/cases", headers={"Origin": "https://evil.example"})
    check("no wildcard CORS header on reads",
          hdrs.get("access-control-allow-origin") in (None, ""), str(hdrs.get("access-control-allow-origin")))
    st, body, _ = http("POST", "/api/system/exec", {"cmd": "echo ok"})
    check("same-origin style POST still works", st == 200 and '"ok":true' in body.replace(" ", ""),
          f"{st} {body[:100]}")

    st, body, _ = http("GET", "/api/cases", headers={"Host": "evil.example"})
    check("Host: evil.example refused (DNS rebinding)", st in (400, 403, 421), f"{st}")

    # ---------------------------------------------------------------- 5. token
    print("\n[5] optional shared-secret mode")
    token = os.environ.get("FOAMGUI_AUTH_TOKEN")
    if token:
        st, _, _ = http("GET", "/api/cases", auth=False)
        check("request without token rejected", st == 401, f"{st}")
        st, _, _ = http("GET", "/api/cases", headers={"X-FoamFlow-Token": token})
        check("request with token accepted", st == 200, f"{st}")
    else:
        print("  --   FOAMGUI_AUTH_TOKEN not set on the server, skipping")

    # ---------------------------------------------------------------- 6. websocket
    print("\n[6] websocket hijacking")
    try:
        from websocket import create_connection  # type: ignore
    except Exception:
        create_connection = None
    if create_connection:
        url = BASE.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
        for origin in ("https://evil.example", BASE, None):
            try:
                ws = create_connection(url, timeout=5, origin=origin,
                                       header=(["X-FoamFlow-Token: " + token] if token else None))
                hello = ws.recv()
                ws.close()
                allowed = True
            except Exception as exc:
                hello, allowed = str(exc)[:80], False
            if origin == "https://evil.example":
                check("foreign-origin websocket refused", not allowed, hello)
            else:
                check(f"websocket accepted from {origin or 'no origin'}", allowed, hello)
    else:
        print("  --   websocket-client not installed, skipping")

    # ---------------------------------------------------------------- 7. bodies
    print("\n[7] abuse: giant bodies, floods")
    st, body, _ = http("POST", "/api/term", {})
    tid = (json.loads(body).get("data") or {}).get("id") if st == 200 else None
    if tid:
        big = "x" * (4 * 1024 * 1024)
        t0 = time.time()
        st, body, _ = http("POST", f"/api/term/{tid}/input", {"data": big})
        dt = time.time() - t0
        check("4 MB terminal input rejected or bounded",
              st >= 400 or dt < 5, f"status={st} took={dt:.1f}s")
        http("DELETE", f"/api/term/{tid}")
    t0 = time.time()
    codes = []
    for _ in range(40):
        s, _, _ = http("GET", "/api/system/status")
        codes.append(s)
    check("40 rapid requests all answered", codes.count(200) >= 39, str(sorted(set(codes))))
    check("flood finished quickly", time.time() - t0 < 20, f"{time.time() - t0:.1f}s")
    st, _, _ = http("GET", "/api/system/status")
    check("server alive after abuse", st == 200, f"{st}")

    # ---------------------------------------------------------------- 8. processes
    if not args.skip_slow:
        print("\n[8] process hygiene (start, stop, check for orphans)")
        st, body, _ = http("POST", "/api/run/start",
                           {"case": case, "cores": 1, "demo": True})
        job = (json.loads(body).get("data") or {}).get("id") if st == 200 else None
        if job:
            time.sleep(3)
            http("POST", f"/api/run/{job}/stop")
            time.sleep(3)
            st, body, _ = http("GET", f"/api/run/{job}")
            stt = (json.loads(body)["data"] or {}).get("status")
            check("stopped run reports stopped", stt in ("stopped", "done", "failed"), str(stt))
            kids = []
            try:
                server_pid = int(os.environ.get("FOAMGUI_PID", "0"))
                if server_pid:
                    kids = Path(f"/proc/{server_pid}/task/{server_pid}/children").read_text().split()
            except Exception:
                pass
            leftovers = []
            for pid in kids:
                try:
                    cmd = Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\x00", b" ").decode()
                    if "demo_solver" in cmd or "foamRun" in cmd or "mpirun" in cmd:
                        leftovers.append(cmd.strip())
                except Exception:
                    pass
            check("no orphan solver after Stop", not leftovers, str(leftovers)[:160])

    # ---------------------------------------------------------------- report
    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)}/{total} security checks passed")
    if FAILED:
        print("\nfindings to fix:")
        for name, detail in FAILED:
            print(f"  * {name}" + (f" -- {detail[:160]}" if detail else ""))
        return 1
    print("no findings")
    return 0


if __name__ == "__main__":
    sys.exit(main())
