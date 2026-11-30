#!/usr/bin/env python3
"""End-to-end self-test of FoamFlow Studio.

Drives the running server exactly the way the browser does and asserts that
every stage of the workflow returns real data:

    1. page + static assets            7. field maps, timeline, dataset, report
    2. system status / env             8. machine-learning dataset + model
    3. case creation                   9. terminal: create, type, read back
    4. case files / controlDict       10. utilities and raw shell commands
    5. boundaries / mesh              11. live WebSocket stream during a run
    6. run: start, live metrics, stop

Usage::

    python3 gui/selftest.py                       # demo engine, port 8000
    python3 gui/selftest.py --url http://127.0.0.1:8001 --engine openfoam

``--engine openfoam`` additionally proves the *real* solver path: it runs a case
with ``demo:false``, expects ``mode`` to be ``serial``/``parallel`` (not
``demo``), checks that ``log.foamRun`` parsing produced metrics, runs the case in
parallel with 2 ranks, reconstructs, exports VTK and reads the resulting time
directories back. Against a build without OpenFOAM it is expected to fail; use
``gui/dev/fake_openfoam.py`` to exercise it.

Exit code 0 means every check passed. Each line is printed as
``✓ check`` or ``✗ check — why``; the run is cleaned up at the end unless
``--keep`` is given.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000"
CASE = "selftestCase"
RESULTS: list[tuple[bool, str, str]] = []


def check(ok: bool, label: str, detail: str = "") -> bool:
    RESULTS.append((ok, label, detail))
    mark = "✓" if ok else "✗"
    print(f"{mark} {label}" + (f" — {detail}" if detail and not ok else ""), flush=True)
    return ok


def req(method: str, path: str, body: dict | None = None, raw: bool = False):
    data = None if body is None else json.dumps(body).encode()
    r = urllib.request.Request(BASE + path, data=data, method=method)
    if data:
        r.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(r, timeout=120) as resp:
            payload = resp.read()
            if raw:
                return resp.status, payload, resp.headers.get("Content-Type", "")
            return resp.status, json.loads(payload or b"{}"), "application/json"
    except urllib.error.HTTPError as exc:
        payload = exc.read()
        if raw:
            return exc.code, payload, exc.headers.get("Content-Type", "")
        try:
            return exc.code, json.loads(payload), "application/json"
        except Exception:
            return exc.code, {"raw": payload[:300].decode(errors="replace")}, "text/plain"


def get(path: str, raw: bool = False):
    return req("GET", path, raw=raw)


def post(path: str, body: dict | None = None):
    return req("POST", path, body or {})


def ok_data(resp):
    """Return `data` on success, else None (and record a failure)."""
    code, body, _mime = resp
    if code == 200 and isinstance(body, dict) and body.get("ok"):
        return body.get("data")
    check(False, "  (call failed)", f"HTTP {code}: {str(body)[:200]}")
    return None


# --------------------------------------------------------------------------- steps
def step_page():
    code, body, ctype = get("/", raw=True)
    check(code == 200 and b"FoamFlow" in body, "index.html served", f"HTTP {code}")
    ok = True
    for asset in ("/static/css/app.css", "/static/js/app.js", "/static/js/views/solver.js"):
        c, b, ct = get(asset, raw=True)
        ok &= c == 200 and len(b) > 200
    check(ok, "CSS/JS assets load")


def step_system():
    d = ok_data(get("/api/system/status"))
    if d:
        check("python" in json.dumps(d).lower() or "cores" in json.dumps(d),
              "system status reports the machine", str(list(d))[:120])
    plan = ok_data(get("/api/system/plan"))
    check(bool(plan), "install plan available", str(plan)[:120])
    steps = (plan or {}).get("steps") or []
    check(bool(steps) and all(s.get("commands") for s in steps),
          f"install plan has {len(steps)} runnable steps")
    of = (d or {}).get("openfoam") or {}
    check("can_build" in of, "probe reports whether the toolchain can build")
    # a real build must either start or explain exactly what to install
    r = req("POST", "/api/system/build", {"demo": False})
    body = r[1]
    if body.get("ok"):
        job = body["data"]
        check(True, f"build job started ({job['title']})")
        post(f"/api/run/{job['id']}/stop")
    else:
        msg = str(body.get("error", ""))
        check("missing build tools" in msg and "apt-get" in msg,
              "real build refused with the exact install command", msg[:160])


def step_case():
    post(f"/api/cases/{CASE}", {}) if False else None
    req("DELETE", f"/api/cases/{CASE}")
    d = ok_data(post("/api/cases", {"kind": "preview", "name": CASE}))
    if not d:
        return False
    check(True, f"case created at {d.get('path', '?')}")
    d2 = ok_data(get(f"/api/cases/{CASE}"))
    check(bool(d2), "case info readable")
    f = ok_data(get(f"/api/case/{CASE}/file?path=system/controlDict"))
    text = f.get("text", "") if isinstance(f, dict) else str(f)
    check("endTime" in text, "controlDict readable through the API")
    upd = ok_data(post(f"/api/case/{CASE}/control", {"entries": {"endTime": "0.4", "deltaT": "0.004"}}))
    f = ok_data(get(f"/api/case/{CASE}/file?path=system/controlDict"))
    check("0.4" in str(f.get("text", "")), "controlDict updated (endTime=0.4)")
    return True


def step_boundary_and_mesh():
    b = ok_data(get(f"/api/case/{CASE}/boundary"))
    check(bool(b), "boundary patches listed", str(b)[:120])
    m = ok_data(get(f"/api/case/{CASE}/mesh"))
    check(bool(m), "mesh summary available", str(m)[:160])
    p = ok_data(get(f"/api/case/{CASE}/mesh/pipeline"))
    check(bool(p), "mesh pipeline steps listed", str(p)[:120])


def step_mesh_field_agreement():
    """Re-mesh a case in the studio, then solve: the fields must still line up.

    The demo solver writes one value per cell, so it has to own the mesh; when it
    did not, a 1,080-cell studio mesh sat under 2,304 field values and the field
    pane answered with an index error three pages away from the cause.
    """
    name = f"{CASE}Remesh"
    d = ok_data(post("/api/cases", {"kind": "preview", "name": name,
                                    "description": "mesh agreement", "controller": "incompressibleFluid"}))
    if not d:
        return
    mesh = ok_data(post(f"/api/case/{name}/geometry/mesh", {"level": 1}))
    check(bool(mesh) and mesh.get("cells"), "geometry studio meshed the case",
          str(mesh)[:120])
    started = ok_data(post("/api/run/start", {"case": name, "demo": True}))
    if not started:
        return
    deadline = time.time() + 90
    while time.time() < deadline:
        run = ok_data(get(f"/api/run/{started['id']}"))
        if run and run.get("status") not in ("running", "starting", "stopping"):
            break
        time.sleep(1.0)
    field = ok_data(get(f"/api/post/field?case={name}&field=U&component=mag"))
    check(bool(field) and field.get("url"), "field map after a re-mesh + solve", str(field)[:140])
    analysis = ok_data(get(f"/api/case/{name}/analysis?field=U&component=mag"))
    card = (analysis or {}).get("analyses", {}).get("field", {})
    check(bool(card.get("available")), "field statistics after a re-mesh + solve",
          str(card.get("why") or card)[:140])
    req("DELETE", f"/api/cases/{name}")


def step_run():
    d = ok_data(post("/api/run/start", {"case": CASE, "cores": 1, "demo": True}))
    if not d:
        return None
    job = d["id"]
    rows = []
    deadline = time.time() + 60
    while time.time() < deadline:
        time.sleep(1.0)
        m = ok_data(get(f"/api/run/{job}/metrics"))
        rows = m if isinstance(m, list) else (m or {}).get("rows", m or [])
        if len(rows) >= 12:
            break
    check(len(rows) >= 12, f"live metrics streaming ({len(rows)} rows so far)")
    if rows:
        r = rows[-1]
        check(isinstance(r.get("residuals"), dict) and "Ux" in r["residuals"],
              "residual fields present (Ux/Uy/p)", str(r)[:150])
        check(r.get("time") is not None, "time advancing", str(r.get("time")))
    # stop mid-run to prove the stop path
    code, body, _ = post(f"/api/run/{job}/stop")
    check(code == 200, "stop run accepted", str(body)[:120])
    time.sleep(1.5)
    j = ok_data(get(f"/api/run/{job}"))
    check(j and j.get("status") in ("cancelled", "canceling", "stopped", "done", "failed"),
          "run reached a final state", str((j or {}).get("status")))
    log = ok_data(get(f"/api/run/{job}/log?tail=200"))
    txt = "\n".join(log.get("lines", [])) if isinstance(log, dict) else str(log)
    check("FoamFlow" in txt or "Time =" in txt or "DEMO" in txt, "run log captured", txt[-200:])
    return job


def step_post(job):
    r = ok_data(get(f"/api/post/residuals?jobId={job}"))
    check(bool(r) and (r.get("series") or r.get("url")), "residual series + plot", str(r)[:160])
    if isinstance(r, dict) and r.get("url"):
        path = r["url"].replace("/api/file?path=", "")
        c, b, ct = get("/api/file?path=" + urllib.parse.quote(path), raw=True)
        check(c == 200 and len(b) > 1000 and "image" in ct, "residual PNG served", f"{c} {ct}")
    f = ok_data(get(f"/api/post/field?case={CASE}&field=U"))
    check(bool(f) and f.get("url"), "field map rendered", str(f)[:160])
    if isinstance(f, dict) and f.get("url"):
        c, b, ct = get(f["url"], raw=True)
        check(c == 200 and "image" in ct, "field PNG served via /api/file", f"{c} {ct}")
    t = ok_data(get(f"/api/post/timeline?case={CASE}"))
    frames = t if isinstance(t, list) else (t or {}).get("frames", [])
    check(bool(frames), f"timeline frames ({len(frames)})", str(t)[:150])
    ds = ok_data(post("/api/post/dataset", {"case": CASE}))
    check(bool(ds), "dataset CSV written", str(ds)[:160])
    rp = ok_data(post("/api/post/report", {"case": CASE}))
    url = (rp or {}).get("url") or (rp or {}).get("file")
    if url:
        c, b, ct = get(url, raw=True)
        check(c == 200 and b"<html" in b.lower(), "HTML report downloadable",
              f"{c} {ct} {str(b)[:120]}")
        c2, b2, _ = get(url + ("&" if "?" in url else "?") + "download=true", raw=True)
        cd = ""
        check(c2 == 200 and len(b2) > 1000, "report download variant serves the bytes", f"{c2}")
    else:
        check(bool(rp), "HTML report generated", str(rp)[:160])


def step_presets():
    """Function-object and boundary presets — the newest wiring."""
    pr = ok_data(get("/api/presets"))
    check(bool(pr) and pr.get("functionObjects") and pr.get("boundaries"),
          "presets offered (function objects + boundaries)")
    b = ok_data(get(f"/api/case/{CASE}/boundary"))
    patches = (b or {}).get("patches") or []
    if patches:
        r = ok_data(post(f"/api/case/{CASE}/boundary-preset",
                         {"preset": "stationary wall", "patch": patches[-1]}))
        check(bool(r) and r.get("applied"), "boundary preset applied",
              str(r)[:140])
    f = ok_data(post(f"/api/case/{CASE}/function", {"preset": "probes",
                                                    "fields": ["U", "p"],
                                                    "points": "(1 0.5 0.005)"}))
    check(bool(f), "function object written to system/functions", str(f)[:140])
    ctrl = ok_data(get(f"/api/case/{CASE}/file?path=system/controlDict"))
    check("functions" in str((ctrl or {}).get("text", "")),
          "controlDict now loads system/functions")
    fo = ok_data(get(f"/api/post/functions?case={CASE}"))
    check(bool(fo) and "objects" in (fo or {}), "postProcessing/ reader answers",
          str(fo)[:120])


def step_ml():
    d = ok_data(get("/api/ml/dataset"))
    runs = (d or {}).get("runs", []) if isinstance(d, dict) else []
    check(bool(runs), f"training rows collected ({len(runs)} runs)")
    if len(runs) >= 3:
        m = ok_data(post("/api/ml/train", {"kind": "outcome", "target": "n_samples"}))
        check(bool(m) and "metrics" in (m or {}), "model trained with CV metrics", str(m)[:150])
        target_run = runs[0].get("run")
        p = ok_data(post("/api/ml/predict", {"runId": target_run}))
        check(bool(p) and "prediction" in (p or {}), "prediction for a run", str(p)[:140])
    else:
        check(True, "model training skipped (needs 3+ runs — use Create demo training set)")


def step_terminal():
    d = ok_data(post("/api/term", {"case": CASE, "title": "selftest"}))
    if not d:
        return
    tid = d["id"]
    time.sleep(0.8)
    post(f"/api/term/{tid}/input", {"data": "pwd\n"})
    time.sleep(1.5)
    buf = ok_data(get(f"/api/term/{tid}/buffer"))
    text = (buf or {}).get("buffer", "")
    check("pwd" in text or CASE in text, "live terminal: typed command sent + echoed", text[-200:])
    post(f"/api/term/{tid}/input", {"data": "echo TERMINAL_OK_$((6*7))\n"})
    time.sleep(1.2)
    buf = ok_data(get(f"/api/term/{tid}/buffer"))
    check("TERMINAL_OK_42" in (buf or {}).get("buffer", ""), "terminal evaluates shell arithmetic")
    code, _body, _ = post(f"/api/term/{tid}/interrupt")
    check(code == 200, "terminal Ctrl-C accepted")
    tabs = ok_data(get("/api/term"))
    check(bool(tabs), f"terminal tabs listed ({len(tabs or [])})")
    req("DELETE", f"/api/term/{tid}")


def step_openfoam(job_unused=None):
    """Real-solver checks (only meaningful with --engine openfoam)."""
    d = ok_data(post("/api/run/start", {"case": CASE, "cores": 1, "demo": False}))
    if not d:
        return
    job = d["id"]
    mode = (d.get("meta") or {}).get("mode")
    check(mode in ("serial", "parallel"), "solver ran through foamRun (not the demo)",
          f"mode={mode}")
    deadline = time.time() + 90
    rows = []
    while time.time() < deadline:
        time.sleep(1.5)
        m = ok_data(get(f"/api/run/{job}/metrics"))
        rows = (m or {}).get("rows", []) if isinstance(m, dict) else (m or [])
        j = ok_data(get(f"/api/run/{job}"))
        if (j or {}).get("status") not in ("running", "starting", "stopping"):
            break
    check(len(rows) >= 5, f"log.foamRun parsed into metrics ({len(rows)} rows)")
    if rows:
        check(rows[-1].get("source") == "openfoam", "metrics tagged as OpenFOAM",
              str(rows[-1])[:120])
    times = ok_data(get(f"/api/case/{CASE}/times"))
    tl = (times or {}).get("times", [])
    check(len(tl) >= 2, f"time directories written ({tl})")
    # parallel + reconstruct
    d2 = ok_data(post("/api/run/start", {"case": CASE, "cores": 2, "demo": False,
                                         "reconstruct": True}))
    if d2:
        j2 = d2["id"]
        check((d2.get("meta") or {}).get("mode") == "parallel", "2-core run uses decomposePar+mpirun",
              str(d2.get("meta"))[:160])
        deadline = time.time() + 90
        while time.time() < deadline:
            time.sleep(1.5)
            st = (ok_data(get(f"/api/run/{j2}")) or {}).get("status")
            if st not in ("running", "starting", "stopping"):
                break
        log = "\n".join((ok_data(get(f"/api/run/{j2}/log?tail=400")) or {}).get("lines", []))
        check("mesh decomposed" in log or "Decomposing" in log,
              "parallel run decomposed the mesh", log[:200])
        auto = []
        for _ in range(8):
            recent = ok_data(get("/api/runs?limit=40")) or []
            auto = [r for r in recent if (r.get("meta") or {}).get("step") == "reconstructPar"
                    and (r.get("meta") or {}).get("case") == CASE
                    and r.get("created", 0) >= (d2.get("created") or 0)]
            if auto:
                break
            time.sleep(1.0)
        check(bool(auto), "reconstructPar ran automatically after the parallel run",
              str([r["title"] for r in recent])[:160])
        # field rendering must stay bounded (a size mix-up once asked for 20 GiB)
        t0 = time.time()
        img = ok_data(get(f"/api/case/{CASE}/render?field=U&component=mag"))
        check(bool(img) and time.time() - t0 < 30, "field map renders in bounded memory",
              str(img)[:140])
        rc = ok_data(post(f"/api/run/{j2}/reconstruct", {}))
        check(bool(rc), "reconstructPar can also be launched by hand", str(rc)[:120])
        time.sleep(2)
    # utilities on the case
    for app in ("foamToVTK", "checkMesh"):
        u = ok_data(post(f"/api/case/{CASE}/utility", {"app": app, "args": []}))
        if not u:
            continue
        time.sleep(3)
        txt = "\n".join((ok_data(get(f"/api/run/{u['id']}/log?tail=200")) or {}).get("lines", []))
        check("End" in txt or "OK" in txt, f"{app} ran", txt[-160:])
    f = ok_data(get(f"/api/post/field?case={CASE}&field=U"))
    check(bool(f) and (f or {}).get("cells"), "field map read from a real time directory",
          str(f)[:160])


def step_utility():
    d = ok_data(post(f"/api/case/{CASE}/utility", {"app": "checkMesh", "args": []}))
    check(bool(d) and d.get("id"), "utility launched (or reported as unavailable)", str(d)[:140])
    d = ok_data(post("/api/system/exec", {"cmd": "echo SHELL_OK_$((2+3))"}))
    if d:
        time.sleep(1.2)
        log = ok_data(get(f"/api/run/{d['id']}/log"))
        txt = "\n".join((log or {}).get("lines", []))
        check("SHELL_OK_5" in txt, "raw shell command output captured", txt[-200:])


async def step_websocket():
    try:
        import websockets
    except ImportError:
        check(True, "WebSocket test skipped (pip install websockets)")
        return
    kinds: list[str] = []
    job_id = None
    try:
        async with websockets.connect(BASE.replace("http", "ws") + "/ws") as ws:
            hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
            check(hello.get("kind") in ("hello", "ping"), f"WebSocket handshake ({hello.get('kind')})")
    except Exception as exc:  # noqa: BLE001
        check(False, "WebSocket handshake", str(exc))
        return
    # start a run and watch a live stream
    d = ok_data(post("/api/run/start", {"case": CASE, "cores": 1, "demo": True}))
    if not d:
        return
    job_id = d["id"]

    async def watch():
        async with websockets.connect(BASE.replace("http", "ws") + "/ws") as ws:
            end = time.time() + 25
            while time.time() < end:
                try:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), 3))
                except asyncio.TimeoutError:
                    continue
                if msg.get("jobId") == job_id or msg.get("id") == job_id or msg.get("kind") in ("metrics", "joblog"):
                    kinds.append(msg.get("kind"))
                if {"joblog", "metrics"} <= set(kinds):
                    return

    try:
        await asyncio.wait_for(watch(), 30)
    except Exception:  # noqa: BLE001
        pass
    check("joblog" in kinds, "live log lines pushed over WebSocket", str(set(kinds)))
    check("metrics" in kinds, "live metrics pushed over WebSocket", str(set(kinds)))
    ok_data(post(f"/api/run/{job_id}/stop"))


def main() -> int:
    global BASE
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=BASE)
    ap.add_argument("--keep", action="store_true", help="keep the test case and runs")
    ap.add_argument("--engine", choices=["demo", "openfoam"], default="demo",
                    help="demo: the built-in solver; openfoam: require the real binaries")
    args = ap.parse_args()
    BASE = args.url.rstrip("/")
    print(f"FoamFlow Studio self-test against {BASE}\n")
    t0 = time.time()
    step_page()
    step_system()
    if step_case():
        step_boundary_and_mesh()
        job = step_run()
        if job:
            step_post(job)
        step_presets()
        step_ml()
        step_terminal()
        step_utility()
        step_mesh_field_agreement()
        if args.engine == "openfoam":
            step_openfoam()
        asyncio.run(step_websocket())
    if not args.keep:
        req("DELETE", f"/api/cases/{CASE}")
        print("\n(cleaned up the test case)")

    bad = [r for r in RESULTS if not r[0]]
    print(f"\n{len(RESULTS) - len(bad)}/{len(RESULTS)} checks passed in {time.time() - t0:.1f}s")
    if bad:
        print("\nFailures:")
        for _, label, detail in bad:
            print(f"  • {label}: {detail}")
        return 1
    return 0


if __name__ == "__main__":
    import urllib.parse  # noqa: E402  (used inside step_post)
    sys.exit(main())
