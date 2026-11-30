"""
FoamFlow Studio — FastAPI server.

The whole REST surface of the GUI, plus one websocket that carries:

    job        – lifecycle events (created/started/exit) with progress
    joblog     – every stdout line of every job, as it appears
    metrics    – live residual/continuity/Courant numbers (charts)
    term       – raw bytes of interactive terminals

Start it with ``./gui/run.sh`` (uvicorn gui.backend.server:app).
"""
from __future__ import annotations

import asyncio
import json
import mimetypes
import os
import shutil
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles

from . import (analysis, caseio, cases, config as C, dumps, geometry, meshing, ml,
               model_zoo, openfoam, post, predict, security, simulate, tools)
from .bus import Bus

# --------------------------------------------------------------------------
# app / singletons
# --------------------------------------------------------------------------
bus = Bus()
from .version import VERSION, info as version_info, REPO as _REPO   # noqa: E402

app = FastAPI(title="FoamFlow Studio", version=VERSION)
app.mount("/static", StaticFiles(directory=C.FRONTEND_DIR), name="static")

# --------------------------------------------------------------------------
# guards (see security.py): origin, host, optional token, body cap
# --------------------------------------------------------------------------
def _request_token(request: Request) -> str | None:
    return request.query_params.get("token") or request.headers.get(security.TOKEN_HEADER)


def _guard(request: Request) -> JSONResponse | None:
    """None = allowed, otherwise the response to send."""
    host = request.headers.get("host", "")
    if not security.host_allowed(host, request.url.hostname):
        return err("host not allowed (set FOAMGUI_ALLOWED_ORIGINS to accept it)", 403)
    if request.method not in security.SAFE_METHODS:
        if not security.origin_allowed(request.headers.get("origin")
                                       or request.headers.get("referer"), host):
            return err("cross-origin request refused", 403)
        ctype = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
        if ctype and ctype not in ("application/json", "application/x-www-form-urlencoded",
                                   "multipart/form-data", "text/plain"):
            return err(f"unsupported content type {ctype!r}", 415)
        if ctype == "text/plain":
            return err("text/plain bodies are refused (use application/json)", 415)
    if request.url.path.startswith("/api") and request.url.path != "/api/health" \
            and not security.token_ok(request.headers, _request_token(request)):
        return err("missing or wrong X-FoamFlow-Token", 401)
    try:
        if int(request.headers.get("content-length") or 0) > security.MAX_BODY:
            return err(f"body too large (limit {security.MAX_BODY // (1024 * 1024)} MB)", 413)
    except ValueError:
        return err("bad content-length", 400)
    return None


@app.middleware("http")
async def _guards(request: Request, call_next):
    blocked = _guard(request)
    if blocked is not None:
        return blocked
    return await call_next(request)


_STARTED = time.time()
_runner = None
_terminals = None


def _local_only(request: Request) -> Response | None:
    """Process-spawning endpoints are for this machine only.

    A browser preview (or any port-forwarded session) reaches the API over the
    network; that is the GUI.  But nobody outside should be able to start
    processes, so when the server was told it lives behind a proxy
    (FOAMGUI_PROXY_ORIGIN) shell/solver/terminal calls must be accompanied by
    the session token.
    """
    if not os.environ.get("FOAMGUI_PROXY_ORIGIN"):
        return None
    if security.token_ok(request.headers, _request_token(request)):
        return None
    return err("this endpoint can start processes; an access token is required "
               "when FoamFlow is reached through a proxy", 403)


def get_runner():
    global _runner
    if _runner is None:
        from .runner import Runner
        from .terminal import TerminalManager
        _runner = Runner(bus)
    return _runner


def get_terminals():
    global _terminals
    if _terminals is None:
        from .terminal import TerminalManager
        _terminals = TerminalManager(bus)
    return _terminals


@app.on_event("startup")
async def _startup() -> None:
    get_runner()
    get_terminals()
    bus.attach_loop(asyncio.get_running_loop())
    security.set_workspace_root(C.WORKSPACE)
    # warm the environment probe in the background (can take a second)
    asyncio.get_running_loop().run_in_executor(None, openfoam.probe)


@app.on_event("shutdown")
async def _shutdown() -> None:
    if _runner:
        _runner.shutdown()
    if _terminals:
        _terminals.close_all()


def ok(data) -> JSONResponse:
    return JSONResponse({"ok": True, "data": data})


def err(message: str, status: int = 400, hint: str | None = None) -> JSONResponse:
    body = {"ok": False, "error": message}
    if hint:
        body["hint"] = hint
    return JSONResponse(body, status_code=status)


@app.exception_handler(Exception)
async def _unhandled(request: Request, exc: Exception):
    # Strip the workspace root from tracebacks/messages: absolute paths are
    # user information, and the response is readable by anything that can reach
    # the port.
    msg = security.redact(f"{type(exc).__name__}: {exc}", [str(C.WORKSPACE)])
    return JSONResponse({"ok": False, "error": msg}, status_code=500)


@app.get("/api/health")
async def health():
    """Liveness probe: no auth, no OpenFOAM probe, no disk access. /api/version
    has the interesting report."""
    return ok({"alive": True, "uptime": round(time.time() - _STARTED, 1)})


@app.get("/api/version")
async def version_status():
    return ok(version_info())


@app.get("/api/releases")
async def releases(limit: int = 5):
    """Latest releases from GitHub, cached. Offline is not an error."""
    import urllib.request
    url = f"https://api.github.com/repos/{_REPO}/releases?per_page={max(1, min(limit, 30))}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                              "User-Agent": "foamflow-studio"})
    try:
        with urllib.request.urlopen(req, timeout=6) as r:
            items = json.loads(r.read().decode())
        return ok({"releases": [{"tag": it.get("tag_name"), "name": it.get("name"),
                                 "published": it.get("published_at"), "url": it.get("html_url"),
                                 "prerelease": it.get("prerelease"),
                                 "assets": [{"name": a["name"], "size": a["size"],
                                             "url": a["browser_download_url"]}
                                            for a in it.get("assets", [])]}
                                for it in items], "repo": _REPO})
    except Exception as exc:
        return ok({"releases": [], "repo": _REPO, "offline": str(exc)[:120]})


# --------------------------------------------------------------------------
# front end
# --------------------------------------------------------------------------
@app.get("/")
async def index():
    """The page.  In token mode the secret is injected into <head> so the app
    (and only the app we served) can talk to the API."""
    html = (C.FRONTEND_DIR / "index.html").read_text(encoding="utf-8", errors="replace")
    tok = security.auth_token()
    html = html.replace("__FOAMFLOW_TOKEN__", tok or "")
    headers = {"Cache-Control": "no-store"} if tok else {}
    if tok:
        # only our own inline module script may run
        headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; "
            "connect-src 'self' ws: wss:; font-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'")
        headers["X-Frame-Options"] = "DENY"
    return PlainTextResponse(html, media_type="text/html", headers=headers)


@app.get("/healthz")
async def healthz():
    return {"ok": True, "time": time.time(), "subscribers": bus.subscribers}


# --------------------------------------------------------------------------
# content: glossary, learning paths, docs
# --------------------------------------------------------------------------
def _content(name: str) -> dict:
    p = Path(__file__).resolve().parent / "content" / name
    return json.loads(p.read_text(encoding="utf-8", errors="replace"))


@app.get("/api/content/learning")
async def learning():
    return ok(_content("learning_paths.json"))


@app.get("/api/content/glossary")
async def glossary():
    return ok(_content("glossary.json"))


@app.get("/api/content/structure")
async def structure():
    """Serve the generated file-structure map as markdown (Tools → Docs)."""
    p = C.DOCS_DIR / "STRUCTURE-OpenFOAM-14.md"
    return ok({"markdown": p.read_text(encoding="utf-8", errors="replace") if p.exists() else "", "path": str(p)})


@app.get("/api/content/readme")
async def readme():
    return ok({"markdown": (C.REPO_ROOT / "README.md").read_text(encoding="utf-8", errors="replace")})


# --------------------------------------------------------------------------
# system / environment
# --------------------------------------------------------------------------
@app.get("/api/system/status")
async def system_status(refresh: bool = False):
    probe = openfoam.probe(refresh=refresh)
    return ok({
        "openfoam": probe,
        "runner": {"active": get_runner().active(), "known": len(get_runner().jobs)},
        "terminals": get_terminals().list(),
        "workspace": str(C.WORKSPACE),
        "cases": len(cases.list_cases()),
        "demo": {"available": True, "why": "built-in 2-D Taylor–Green vortex demonstrator"},
        "cores": os.cpu_count(),
        "python": {"executable": shutil.which("python3"), "version": _py_version()},
    })


def _py_version() -> str:
    import platform
    return platform.python_version()


@app.get("/api/system/plan")
async def system_plan():
    return ok(openfoam.install_plan())


@app.get("/api/system/env-report")
async def env_report():
    return ok(await asyncio.get_running_loop().run_in_executor(None, tools.environment_report))


@app.get("/api/system/diagnose")
async def system_diagnose():
    """Platform, window toolkit, OpenFOAM and workspace — for the Tools page."""
    return ok(await asyncio.get_running_loop().run_in_executor(None, tools.diagnose))


@app.post("/api/system/probe")
async def probe_again():
    return ok(openfoam.probe(refresh=True))


@app.post("/api/system/symlinks")
async def make_symlinks():
    return ok({"messages": openfoam.prepare_symlinks()})


@app.post("/api/system/build")
async def build(request: Request, payload: dict | None = None):
    blocked = _local_only(request)
    if blocked is not None:
        return blocked

    """Compile the vendored tree — or, when asked for ``demo``, rehearse the flow.

    ``demo: true`` runs a *simulated* Allwmake whose every line starts with DEMO, so
    the streaming log / progress bar can be tried on a machine that cannot build.
    A real build is refused up front when the compiler toolchain is absent, with the
    exact packages to install instead of 30 seconds of failing cmake output.
    """
    payload = payload or {}
    probe = openfoam.probe()
    demo = payload.get("demo")
    if demo is None:
        demo = not probe.get("can_build", probe.get("installed", False))
    if demo:
        cmd, cwd, env = (C.bash(
                           f'python3 "{C.DEMO_DIR / "build_sim.py"}" -j {os.cpu_count() or 2} 2>&1'),
                         str(C.OF_SOURCE), openfoam.runtime_env())
    else:
        missing = [t for t, okk in (probe.get("build_tools") or {}).items() if not okk]
        if missing:
            plan = openfoam.install_plan()
            hint = "\n".join(plan["steps"][0]["commands"])
            return err("Cannot build yet — missing build tools: " + ", ".join(missing) +
                       ". Install them first:\n\n" + hint +
                       "\n\nOr tick “demo build” to rehearse the flow without compiling.")
        cmd, cwd, env = openfoam.build_command(cores=payload.get("cores"),
                                               clean=payload.get("clean", False))
    job = get_runner().start(kind="build", title="Build OpenFOAM-14" + (" (DEMO)" if demo else ""),
                             cmd=cmd, cwd=cwd, env=env, meta={"demo": bool(demo)})
    return ok(job.summary())


@app.post("/api/system/apk-search")
async def apt_search(payload: dict | None = None):
    term = (payload or {}).get("term", "openfoam")
    return ok(await asyncio.get_running_loop().run_in_executor(
        None, openfoam.apt_search, term))


# --------------------------------------------------------------------------
# tools / packages
# --------------------------------------------------------------------------
@app.get("/api/tools/status")
async def tools_status():
    return ok(await asyncio.get_running_loop().run_in_executor(None, tools.environment_report))


@app.post("/api/tools/install")
async def tools_install(payload: dict):
    action = payload.get("action", "python")
    cmd = tools.runner_command(action, payload.get("packages"))
    title = {"python": "Install Python packages (venv)",
             "python-extra": "Install extra Python packages",
             "system": "Install system packages"}.get(action, "Install")
    job = get_runner().start(kind="install", title=title, cmd=cmd,
                             cwd=C.WORKSPACE, env=openfoam.runtime_env(),
                             meta={"action": action, "packages": payload.get("packages")})
    return ok(job.summary())


# --------------------------------------------------------------------------
# tutorials & cases
# --------------------------------------------------------------------------
@app.get("/api/tutorials")
async def tutorials():
    return ok({"groups": cases.list_tutorial_groups(), "root": str(C.TUTORIALS_SRC)})


@app.get("/api/cases")
async def list_cases():
    items = cases.list_cases()
    # Case folders that lost their dictionaries (half-finished delete) used to make a
    # run "unknown" while it was still writing.  Repair them, then list again.
    orphans = cases.recover_orphans()
    if orphans:
        items = cases.list_cases()
    return ok(items)


@app.post("/api/cases")
async def create_case(payload: dict):
    kind = payload.get("kind", "tutorial")
    try:
        if kind == "tutorial":
            data = cases.create_from_tutorial(payload["group"], payload["tutorial"],
                                              payload["name"],
                                              payload.get("controller"))
        elif kind == "preview":
            data = cases.create_from_preview(payload["name"],
                                             payload.get("description", "GUI preview case"))
        elif kind == "clone":
            data = cases.clone(payload["from"], payload["name"],
                               payload.get("clean", True))
        elif kind == "empty":
            name = caseio.safe_name(payload["name"], "case name")
            path = C.CASES_DIR / name
            path.mkdir(parents=True, exist_ok=False)
            caseio.write_default_control(path, payload.get("controller", "incompressibleFluid"))
            data = {"case": name, "path": str(path), **caseio.status_of_case(path)}
        else:
            return err(f"unknown creation kind {kind!r}")
        return ok(data)
    except (caseio.CaseError, FileExistsError, OSError) as exc:
        return err(str(exc))


@app.post("/api/cases/recover")
async def cases_recover():
    """Rewrite the missing dictionaries of half-deleted case folders."""
    return ok({"repaired": cases.recover_orphans()})


@app.get("/api/cases/{name}")
async def case_info(name: str):
    try:
        return ok(cases.info(name))
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc), 404)


@app.delete("/api/cases/{name}")
async def case_delete(name: str):
    try:
        cases.delete(name)
        return ok({"deleted": name})
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.post("/api/cases/{name}/clean")
async def case_clean(name: str):
    try:
        removed = caseio.clean_case(cases.case_path(name))
        return ok({"removed": removed})
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.get("/api/case/{name}/file")
async def case_file(name: str, path: str):
    try:
        return ok(cases.read_file(name, path))
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc), 404)


@app.post("/api/case/{name}/file")
async def case_write(payload: dict):
    try:
        return ok(cases.write_file(payload["case"], payload["path"], payload["text"]))
    except (KeyError, caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/control")
async def case_control(name: str, payload: dict):
    try:
        return ok(cases.update_control(name, payload))
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/controller")
async def case_controller(name: str, payload: dict):
    try:
        return ok(cases.set_controller(name, payload["controller"]))
    except (KeyError, caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.get("/api/case/{name}/boundary")
async def case_boundary(name: str):
    try:
        return ok(cases.boundary_summary(name))
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/boundary")
async def case_boundary_set(name: str, payload: dict):
    try:
        return ok(cases.set_boundary(name, payload["field"], payload["patch"],
                                     payload["type"], payload.get("params", {})))
    except (KeyError, caseio.CaseError, OSError, ValueError) as exc:
        return err(str(exc))


@app.get("/api/case/{name}/mesh")
async def case_mesh(name: str):
    try:
        return ok(cases.mesh_status(name))
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.get("/api/case/{name}/mesh/pipeline")
async def mesh_pipeline(name: str):
    try:
        p = cases.case_path(name)
        return ok({"steps": cases._step_status(p)})
    except (caseio.CaseError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/mesh/{step}")
async def mesh_run(name: str, step: str, payload: dict | None = None):
    payload = payload or {}
    app_ = {"blockMesh": "blockMesh", "snappyHexMesh": "snappyHexMesh",
            "checkMesh": "checkMesh", "surfaceCheck": "surfaceCheck",
            "renumberMesh": "renumberMesh", "decomposePar": "decomposePar",
            "createPatch": "createPatch", "extrudeMesh": "extrudeMesh",
            "createBaffles": "createBaffles"}.get(step)
    if not app_:
        return err(f"unknown mesh step {step!r}")
    if not openfoam.probe().get("installed") and app_ != "checkMesh":
        hdr = ("DEMO: OpenFOAM is not installed, so the mesh step cannot really run.\n"
               "Install/build OpenFOAM on the Install page, then press this again.\n")
        job = get_runner().start(
            kind="mesh", title=f"{app_} · {name} (not available)",
            cmd=C.bash(f'echo {json.dumps(hdr)}; sleep 1; echo "[no-op]"'),
            cwd=C.CASES_DIR / name, meta={"case": name, "app": app_, "demo_noop": True})
        return ok(job.summary())
    args = payload.get("args") or (["-overwrite"] if app_ in
                                  ("snappyHexMesh", "createPatch", "createBaffles") else [])
    try:
        return ok(simulate.utility(name, get_runner(), app_, list(args)))
    except Exception as exc:
        return err(str(exc))


# --------------------------------------------------------------------------
# geometry / meshing (the visual snappyHexMesh workflow)
# --------------------------------------------------------------------------
RENDERS = C.WORKSPACE / "renders"


@app.get("/api/geometry/templates")
async def geometry_templates():
    return ok(meshing.templates())


@app.get("/api/case/{name}/geometry")
async def geometry_get(name: str):
    try:
        dom = meshing.load(name)
        return ok({"domain": dom.to_json(), "problems": dom.validate(),
                   "primitives": geometry.PRIMITIVES,
                   "shapes": list(geometry.SHAPES),
                   "hasDescription": (meshing.case_dir(name) / meshing.DESC_NAME).exists()})
    except (FileNotFoundError, geometry.GeometryError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry")
async def geometry_put(name: str, payload: dict):
    """Save a domain description (optionally without touching the case files)."""
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or payload)
        problems = dom.validate()
        if payload.get("write", True):
            meshing.write_case(name, dom,
                               level=int(payload.get("level", 2)),
                               layers=int(payload.get("layers", 3)),
                               budget=payload.get("budget"))
        else:
            meshing.save(name, dom)
        return ok({"domain": dom.to_json(), "problems": problems})
    except (FileNotFoundError, geometry.GeometryError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/preview")
async def geometry_preview(name: str, payload: dict | None = None):
    """Render the domain (surface / cut-away / voxels) — cached by content."""
    payload = payload or {}
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        mode = payload.get("mode", "surface")
        az = float(payload.get("azimuth", -55))
        el = float(payload.get("elevation", 22))
        import hashlib
        key = hashlib.sha1(json.dumps([dom.to_json(), mode, az, el],
                                      sort_keys=True).encode()).hexdigest()[:16]
        out = RENDERS / f"geom_{name}_{mode}_{key}.png"
        if not out.exists():
            geometry.render_preview(dom, out, mode=mode, azimuth=az, elevation=el,
                                    selected=payload.get("selected"))
        return ok({"url": f"/api/file?path={out}", "file": str(out),
                   "problems": dom.validate()})
    except (FileNotFoundError, geometry.GeometryError, ValueError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/suggest")
async def geometry_suggest(name: str, payload: dict | None = None):
    """Auto-suggestion: cell size, level, divisions, layers, y⁺ — with reasons."""
    payload = payload or {}
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        sug = geometry.auto_suggest(
            dom,
            level=payload.get("level"),
            max_cells=(int(payload["budget"]) if payload.get("budget") else None),
            flow_speed=float(payload.get("speed", 1.0)),
            kinematic_viscosity=float(payload.get("nu", 1e-5)),
            target_yplus=float(payload.get("yplus", 1.0)),
            snappy=bool(payload.get("snappy", True)))
        return ok(sug)
    except (geometry.GeometryError, ValueError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/stl")
async def geometry_stl(name: str, payload: dict | None = None):
    """Write constant/triSurface/*.stl for the domain and report what is in them."""
    payload = payload or {}
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        d = meshing.case_dir(name) / "constant" / "triSurface"
        out = []
        for s in dom.obstacle_shapes():
            single = geometry.Domain(backdrop=dom.backdrop, shapes=[s], name=dom.name)
            f = d / f"{meshing._safe(s.name)}.stl"
            geometry.Domain.to_stl(single, f)
            out.append({"name": s.name, "file": str(f),
                        "url": f"/api/file?path={f}", **geometry.stl_stats(geometry.read_stl(f))})
        return ok({"surfaces": out})
    except (FileNotFoundError, geometry.GeometryError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/import")
async def geometry_import(name: str, payload: dict):
    """Import an STL (CAD export) as an obstacle and wire it into snappy.

    The file is copied into constant/triSurface/, measured, and the domain gains a
    description that points at it — so the preview, the cell estimate and the
    snappy dictionary all know about the geometry the user actually has.
    """
    src = (payload.get("path") or "").strip()
    if not src:
        return err("give the path of an STL file (or upload it to the workspace first)")
    p = Path(src).expanduser()
    if not p.exists():
        return err(f"{p} does not exist")
    try:
        tris = geometry.read_stl(p)
        stats = geometry.stl_stats(tris)
    except geometry.GeometryError as exc:
        return err(str(exc))
    d = meshing.case_dir(name) / "constant" / "triSurface"
    d.mkdir(parents=True, exist_ok=True)
    target = d / meshing._safe(p.stem + ".stl")
    target.write_bytes(p.read_bytes())
    lo, hi = stats["bounds"]
    margin = 0.25 * max(hi[i] - lo[i] for i in range(3)) or 0.1
    dom = geometry.Domain(backdrop=([lo[i] - margin for i in range(3)],
                                    [hi[i] + margin for i in range(3)]),
                          shapes=[geometry.Shape("box", {"min": lo, "max": hi},
                                                 name=meshing._safe(p.stem))], name=name)
    meshing.save(name, dom)
    return ok({"file": str(target), "url": f"/api/file?path={target}",
               "stats": stats, "domain": dom.to_json(),
               "note": "the domain was fitted around the imported surface; press "
                       "Write dictionaries to reference the STL directly"})


@app.get("/api/case/{name}/geometry/quality")
async def geometry_quality(name: str):
    """checkMesh-style numbers, computed from the polyMesh that is on disk."""
    try:
        return ok(meshing.mesh_quality(name))
    except Exception as exc:                       # no mesh yet is a normal answer
        return err(str(exc))


@app.post("/api/case/{name}/geometry/write")
async def geometry_write(name: str, payload: dict | None = None):
    """Write blockMeshDict + snappyHexMeshDict + STL from the current domain."""
    payload = payload or {}
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        info = meshing.write_case(name, dom, level=int(payload.get("level", 2)),
                                  layers=int(payload.get("layers", 3)),
                                  budget=payload.get("budget"),
                                  snappy=bool(payload.get("snappy", True)))
        return ok({**info, "plan": info["plan"]})
    except (FileNotFoundError, geometry.GeometryError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/mesh")
async def geometry_mesh(name: str, payload: dict | None = None):
    """blockMesh — the real binary when OpenFOAM exists, the demo mesher otherwise."""
    payload = payload or {}
    proj = openfoam.probe()
    runner = get_runner()
    try:
        # The studio always edits *its* domain: whatever is on screen is what gets
        # meshed.  Re-meshing a stale blockMeshDict and showing the new suggestions
        # next to it (33,800 promised, 1,600 delivered) is how a tool loses trust.
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        written = meshing.write_case(name, dom, level=int(payload.get("level", 2)),
                                     layers=int(payload.get("layers", 3)),
                                     budget=payload.get("budget"),
                                     snappy=bool(payload.get("snappy", True)))
        if proj.get("installed"):
            job = simulate.utility(name, runner, "blockMesh", [])
            job.meta["engine"] = "openfoam"
            return ok({**job.summary(), "plan": written["plan"]})
        t0 = time.time()
        out = meshing.demo_blockmesh(name)
        return ok({"demo": True, "seconds": round(time.time() - t0, 2), **out,
                   "plan": written["plan"], "dict": "system/blockMeshDict",
                   "note": "OpenFOAM is not installed, so this polyMesh was built by the "
                           "built-in mesher from your system/blockMeshDict. It is a real "
                           "polyMesh: field maps, checkMesh-style metrics and the demo "
                           "solver all read it. snappyHexMesh needs the real binary."})
    except (FileNotFoundError, geometry.GeometryError, ValueError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/geometry/snappy")
async def geometry_snappy(name: str, payload: dict | None = None):
    """snappyHexMesh — real when installed; otherwise a dry run with real estimates."""
    payload = payload or {}
    proj = openfoam.probe()
    runner = get_runner()
    try:
        dom = geometry.Domain.from_json(payload.get("domain") or meshing.load(name).to_json())
        if proj.get("installed"):
            meshing.write_case(name, dom, level=int(payload.get("level", 2)),
                               layers=int(payload.get("layers", 3)),
                               budget=payload.get("budget"),
                               snappy=bool(payload.get("snappy", True)))
            args = ["-overwrite"] if payload.get("overwrite", True) else []
            return ok(simulate.utility(name, runner, "snappyHexMesh", args).summary())
        return ok(meshing.demo_snappy(name, dom, int(payload.get("level", 2))))
    except (FileNotFoundError, geometry.GeometryError, OSError) as exc:
        return err(str(exc))


@app.get("/api/presets")
async def presets():
    """Function-object and boundary-condition presets the UI offers."""
    return ok({"functionObjects": cases.function_presets(), "boundaries": cases.bc_presets()})


@app.post("/api/case/{name}/function")
async def case_function(name: str, payload: dict):
    """Add one preset function object (forces, probes, yPlus …) to system/functions."""
    try:
        return ok(cases.set_function_object_named(
            payload["preset"], name, patch=payload.get("patch", ""),
            fields=" ".join(payload.get("fields", [])) if isinstance(payload.get("fields"), list)
            else payload.get("fields", ""),
            points=payload.get("points", "")))
    except (caseio.CaseError, KeyError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/boundary-preset")
async def case_boundary_preset(name: str, payload: dict):
    """Apply a named BC preset (inlet velocity, outlet pressure …) to one patch."""
    try:
        return ok(cases.apply_bc_preset(name, payload["preset"], payload["patch"]))
    except (caseio.CaseError, KeyError, OSError) as exc:
        return err(str(exc))


@app.post("/api/case/{name}/utility")
async def case_utility(request: Request, name: str, payload: dict):
    """Run any OpenFOAM utility inside a case (foamToVTK, postProcess, foamLog…)."""
    blocked = _local_only(request)
    if blocked is not None:
        return blocked
    app_ = str(payload.get("app", "")).strip()
    args = [str(a) for a in payload.get("args", [])]
    try:
        if not openfoam.probe().get("installed"):
            hdr = ("DEMO: OpenFOAM is not installed, so this utility cannot run for real.\n"
                   "Build OpenFOAM-14 on the Install page, then try again.\n")
            job = get_runner().start(
                kind="utility", title=f"{app_ or 'utility'} · {name} (not available)",
                cmd=C.bash(f'echo {json.dumps(hdr)}; sleep 0.5'),
                cwd=C.CASES_DIR / name, meta={"case": name, "app": app_, "demo_noop": True})
            return ok(job.summary())
        return ok(simulate.utility(name, get_runner(), app_, args))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/system/exec")
async def system_exec(request: Request, payload: dict):
    blocked = _local_only(request)
    if blocked is not None:
        return blocked

    """Run an arbitrary shell command in the workspace with the OpenFOAM env."""
    cmd = str(payload.get("cmd", "")).strip()
    if not cmd:
        return err("empty command")
    cwd = Path(payload.get("cwd") or C.WORKSPACE)
    if not cwd.exists():
        cwd = C.WORKSPACE
    job = get_runner().start(kind="shell", title=cmd[:60], cmd=C.bash(cmd),
                             cwd=cwd, env=openfoam.runtime_env())
    return ok(job.summary())


@app.get("/api/case/{name}/render")
async def case_render(name: str, field: str = "U", component: str = "mag",
                      time: float | None = None):
    try:
        return ok(post.plot_field(name, field, component, time))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/file")
async def workspace_file(path: str, download: bool = False):
    """Serve any file inside the workspace (PNGs, CSVs, reports…)."""
    if not security.inside_workspace(path):
        return err("file not found", 404)
    p = Path(path)
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    if download:
        return FileResponse(p, media_type=mime, filename=p.name)
    inline = ["image/png", "image/jpeg", "text/html", "text/csv", "text/plain",
              "application/json", "image/svg+xml"]
    return FileResponse(p, media_type=mime,
                        headers={"Content-Disposition": "inline"} if mime in inline else None)


@app.get("/api/case/{name}/times")
async def case_times(name: str):
    try:
        return ok({"times": post.timesteps(name)})
    except Exception as exc:
        return err(str(exc))


# --------------------------------------------------------------------------
# runs
# --------------------------------------------------------------------------
@app.post("/api/run/start")
async def run_start(request: Request, payload: dict):
    blocked = _local_only(request)
    if blocked is not None:
        return blocked

    try:
        summary = simulate.start(
            payload["case"], get_runner(),
            cores=int(payload.get("cores", 1)),
            demo=payload.get("demo"),
            reconstruct=payload.get("reconstruct", False),
            extra_args=payload.get("extraArgs", ""),
            label=payload.get("label"))
        job = get_runner().get(summary["id"])
        if job and job.meta.get("emit"):
            _watch_metrics(job)
        return ok(summary)
    except (KeyError, ValueError, OSError) as exc:
        return err(str(exc))


def _watch_metrics(job) -> None:
    """Relay a job's JSONL metrics → websocket 'metrics' events + move when done."""
    emit = Path(job.meta.get("emit", ""))
    final = C.RUNS_DIR / job.id / "metrics.jsonl"

    async def pump() -> None:
        seen = 0
        while True:
            try:
                if emit.exists():
                    lines = emit.read_text(errors="replace").splitlines()
                    for line in lines[seen:]:
                        try:
                            obj = json.loads(line)
                        except ValueError:
                            continue
                        bus.broadcast("metrics", {"jobId": job.id, **obj})
                    seen = len(lines)
                if job.status not in ("running", "starting"):
                    break
            except OSError:
                pass
            await asyncio.sleep(0.4)
        simulate.finalise_metrics(job.id)

    asyncio.create_task(pump())


@app.post("/api/run/{job_id}/stop")
async def run_stop(job_id: str):
    done = get_runner().stop(job_id)
    return ok({"stopped": done})


@app.get("/api/run/{job_id}")
async def run_get(job_id: str):
    job = get_runner().get(job_id)
    if not job:
        return err("unknown run", 404)
    return ok({**job.summary(), "log": job.lines[-1500:]})


@app.get("/api/run/{job_id}/log")
async def run_log(job_id: str, tail: int = 800):
    return ok({"jobId": job_id, "lines": get_runner().lines(job_id, tail)})


@app.get("/api/runs")
async def runs_list(limit: int = 40, kind: str | None = None):
    return ok(get_runner().list(limit=limit, kind=kind))


@app.get("/api/runs/active")
async def runs_active():
    return ok(get_runner().active())


@app.get("/api/run/{job_id}/metrics")
async def run_metrics(job_id: str):
    from .simulate import resolve_metrics
    p = resolve_metrics(job_id)
    rows = []
    if p and p.exists():
        for line in p.read_text(errors="replace").splitlines():
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return ok({"jobId": job_id, "rows": rows[-800:], "file": str(p) if p else None})


@app.post("/api/run/{job_id}/reconstruct")
async def run_reconstruct(job_id: str, payload: dict | None = None):
    job = get_runner().get(job_id)
    if not job or not job.case:
        return err("unknown run", 404)
    cores = int((payload or {}).get("cores", 4))
    return ok(simulate.reconstruct(Path(job.case).name, get_runner(), cores))


@app.get("/api/run/{job_id}/report")
async def run_report(job_id: str):
    job = get_runner().get(job_id)
    if not job or not job.case:
        return err("unknown run", 404)
    try:
        return ok(post.html_report(Path(job.case).name, job_id))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/run/file")
async def run_file(path: str, download: bool = False):
    """Open a run artifact inline; ``?download=true`` sends it as an attachment."""
    if not security.inside_workspace(path):
        return err("file not found", 404)
    p = Path(path)
    mime = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
    if download:
        return FileResponse(p, media_type=mime, filename=p.name)
    return FileResponse(p, media_type=mime, headers={"Content-Disposition": "inline"})


# --------------------------------------------------------------------------
# post-processing
# --------------------------------------------------------------------------
@app.get("/api/post/residuals")
async def post_residuals(jobId: str):
    try:
        data = post.plot_residuals(jobId)
        return ok(data)
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/field")
async def post_field(case: str, field: str = "U", component: str = "mag",
                     time: float | None = None):
    try:
        return ok(post.plot_field(case, field, component, time))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/timeline")
async def post_timeline(case: str, field: str = "U", component: str = "mag",
                        every: int = 1):
    try:
        return ok(post.timeline(case, field, component, every))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/forces")
async def post_forces(case: str):
    try:
        return ok(post.forces(case))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/monitored")
async def post_monitored(case: str):
    try:
        return ok(post.monitored(case))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/functions")
async def post_functions(case: str):
    """Everything the case's function objects have written into postProcessing/."""
    try:
        return ok(post.functions(case))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/post/dataset")
async def post_dataset(payload: dict):
    try:
        return ok(post.build_dataset(payload["case"]))
    except Exception as exc:
        return err(str(exc))


@app.get("/api/post/csv")
async def post_csv(case: str):
    try:
        return ok(post.csv_rows(case))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/post/report")
async def post_report(payload: dict):
    try:
        return ok(post.html_report(payload["case"], payload.get("jobId")))
    except Exception as exc:
        return err(str(exc))


# --------------------------------------------------------------------------
# ML
# --------------------------------------------------------------------------
@app.get("/api/ml/dataset")
async def ml_dataset():
    return ok(await asyncio.get_running_loop().run_in_executor(None, ml_data_overview))


def ml_data_overview():
    from .ml_data import dataset_overview
    return dataset_overview()


# --------------------------------------------------------------------------
# model zoo (pretrained / Hub models) — list, install hints, pull, infer
# --------------------------------------------------------------------------
@app.get("/api/ml/zoo")
async def ml_zoo():
    return ok({"models": model_zoo.zoo(), "backends": model_zoo.backends(),
               "suggested": model_zoo.suggested(),
               "hubDir": str(model_zoo.HUB_DIR)})


@app.post("/api/ml/zoo/pull")
async def ml_zoo_pull(payload: dict):
    """Download a model, or register a local .onnx file.  Never installs packages."""
    model_id = (payload.get("id") or "").strip()
    if not model_id:
        return err("give a model id (a Hugging Face repo, or onnx:/path/to/file.onnx)")
    res = model_zoo.pull(model_id, repo=payload.get("repo"),
                         backend=payload.get("backend", "huggingface_hub"))
    return ok(res) if res.get("ok") else err(res.get("error", "pull failed"),
                                             hint=res.get("hint"))


@app.post("/api/ml/zoo/remove")
async def ml_zoo_remove(payload: dict):
    return ok(model_zoo.remove(payload.get("id", "")))


@app.post("/api/ml/zoo/infer")
async def ml_zoo_infer(payload: dict):
    """Run a pulled ONNX model on one feature vector."""
    model_id = payload.get("id", "")
    entry = next((m for m in model_zoo._hub_index()["models"] if m["id"] == model_id), None)
    if not entry or not entry.get("file"):
        return err("that model is not a local .onnx file — pull it first")
    try:
        return ok(model_zoo.infer_onnx(Path(entry["file"]),
                                       [float(x) for x in payload.get("features", [])]))
    except Exception as exc:
        return err(f"{type(exc).__name__}: {exc}")


# --------------------------------------------------------------------------
# analyses (post-processing questions answered with numbers)
# --------------------------------------------------------------------------
@app.get("/api/case/{name}/analysis")
async def case_analysis(name: str, what: str = "all", field: str = "U",
                        component: str = "mag", time: float | None = None):
    try:
        return ok(analysis.analyse(name, what, field=field, component=component, time=time))
    except FileNotFoundError as exc:
        return err(str(exc))


@app.get("/api/case/{name}/analysis/{what}")
async def case_analysis_one(name: str, what: str, field: str = "U",
                            component: str = "mag", time: float | None = None,
                            speed: float | None = None, nu: float | None = None):
    try:
        return ok(analysis.analyse(name, what, field=field, component=component,
                                   time=time, speed=speed, nu=nu)["analyses"].get(
                                       what, {"available": False, "why": "unknown analysis"}))
    except FileNotFoundError as exc:
        return err(str(exc))


@app.post("/api/case/{name}/analysis/upscale")
async def case_upscale(name: str, payload: dict | None = None):
    """Field super-resolution preview: coarse sample → fine grid, as a PNG."""
    payload = payload or {}
    try:
        s = dumps.sample_field(C.CASES_DIR / name, payload.get("field", "U"),
                               payload.get("time"), component=payload.get("component", "mag"),
                               width=110, height=80)
        up = model_zoo.upscale_field(s["values"], s["width"], s["height"],
                                     factor=int(payload.get("factor", 3)))
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        key = f"{name}_{payload.get('field', 'U')}_{int(time.time())}"
        out = (C.WORKSPACE / "renders") / f"upscale_{key}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        fig, axes = plt.subplots(1, 2, figsize=(10, 4))
        axes[0].imshow(s["values"], origin="lower", cmap="viridis")
        axes[0].set_title(f"native sample {s['width']}×{s['height']}")
        axes[1].imshow(up["values"], origin="lower", cmap="viridis")
        axes[1].set_title(f"upscaled ×{up['factor']} ({up['shape'][0]}×{up['shape'][1]})")
        for a in axes:
            a.set_xticks([]); a.set_yticks([])
        fig.tight_layout()
        fig.savefig(out, dpi=110)
        plt.close(fig)
        return ok({"url": f"/api/file?path={out}", "file": str(out), **{
            k: v for k, v in up.items() if k != "values"}})
    except Exception as exc:
        return err(str(exc))


# --------------------------------------------------------------------------
# live prediction (surrogate + forecast + anomaly watch)
# --------------------------------------------------------------------------
@app.get("/api/predict/live/{job_id}")
async def predict_live(job_id: str, target: float = 1e-4):
    rows = predict.history_windows(job_id)
    if not rows:
        return err("no live metrics for this job (it may have finished, or it is not "
                   "a solver run)")
    job = get_runner().get(job_id)
    spi = None
    if job and job.started and rows:
        spi = max(1e-3, (time.time() - job.started) / max(1, len(rows)))
    return ok({"jobId": job_id,
               "forecast": predict.live_forecast(rows, target=target, seconds_per_iteration=spi),
               "anomaly": predict.anomaly(rows),
               "points": len(rows)})


@app.post("/api/predict/watch/{job_id}")
async def predict_watch(job_id: str, payload: dict | None = None):
    """Start a background watcher that pushes forecasts for this job."""
    payload = payload or {}
    job = get_runner().get(job_id)
    if not job:
        return err("no such job")
    if job.status not in ("running", "starting"):
        return err(f"job {job_id} is {job.status}; live prediction needs a running job")
    w = predict.watch(bus, get_runner(), job_id,
                      interval=float(payload.get("interval", 3.0)),
                      target=float(payload.get("target", 1e-4)))
    return ok({"watching": job_id, "interval": w.interval, "target": w.target})


@app.get("/api/predict/surrogate/{case}")
async def predict_surrogate(case: str, model: str | None = None):
    return ok(predict.surrogate(case, model))


@app.get("/api/predict/yplus")
async def predict_yplus(first_layer: float, speed: float = 1.0, nu: float = 1e-5,
                        length: float = 1.0, target: float | None = 1.0):
    return ok(model_zoo.first_cell_yplus(first_layer, speed, nu, length, target))


@app.get("/api/predict/drag")
async def predict_drag(reynolds: float, area: float = 1.0,
                       reference_area: float | None = None, shape: str = "bluff"):
    return ok(model_zoo.drag_prior(reynolds, area, reference_area, shape))


@app.get("/api/ml/models")
async def ml_models():
    return ok(ml.list_models())


@app.post("/api/ml/train")
async def ml_train(request: Request, payload: dict):
    blocked = _local_only(request)
    if blocked is not None:
        return blocked

    try:
        return ok(await asyncio.get_running_loop().run_in_executor(
            None, ml.train, payload.get("kind", "outcome"),
            payload.get("target", "final_residual_mean"),
            float(payload.get("alpha", 1.0))))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/ml/predict")
async def ml_predict(payload: dict):
    try:
        if "runId" in payload and payload["runId"]:
            return ok(ml.predict_from_run(payload["runId"], payload.get("model")))
        return ok(ml.predict(payload["model"], payload.get("features", {})))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/ml/simulate")
async def ml_simulate(payload: dict | None = None):
    try:
        payload = payload or {}
        return ok(ml.simulate_new_run(payload.get("kind", "outcome"),
                                      int(payload.get("samples", 5))))
    except Exception as exc:
        return err(str(exc))


@app.post("/api/ml/bootstrap")
async def ml_bootstrap(payload: dict | None = None):
    """Create a small demo training set (clearly labelled DEMO) and stream it."""
    payload = payload or {}
    runs = int(payload.get("runs", 5))
    cmd = C.bash(
           f'python3 "{C.AUTOMATION_DIR / "bootstrap_dataset.py"}" --runs {runs} 2>&1')
    job = get_runner().start(kind="ml", title=f"Demo training set ({runs} runs)",
                             cmd=cmd, cwd=C.WORKSPACE, meta={"action": "bootstrap"})
    return ok(job.summary())


@app.get("/api/ml/early-stop")
async def ml_early_stop(runId: str):
    """Predict the final state of a *running* job from its first iterations."""
    try:
        from .ml_data import collect_training_rows
        rows, _ = collect_training_rows("early_stop")
        if len(rows) < 3:
            return ok({"available": False,
                       "reason": f"{len(rows)} training runs — need at least 3"})
        return ok(ml.predict_from_run(runId))
    except Exception as exc:
        return err(str(exc))


# --------------------------------------------------------------------------
# terminal
# --------------------------------------------------------------------------
@app.post("/api/term")
async def term_create(request: Request, payload: dict | None = None):
    payload = payload or {}
    blocked = _local_only(request)
    if blocked is not None:
        return blocked

    cwd = Path(payload.get("cwd") or C.CASES_DIR)
    if payload.get("case"):
        cand = C.CASES_DIR / caseio.safe_name(payload["case"], "case name")
        if cand.is_dir():
            cwd = cand
    if not cwd.exists():
        cwd = C.WORKSPACE
    term = get_terminals().create(cwd, payload.get("title", "shell"))
    return ok({"id": term.id, "mode": term.mode, "cwd": str(cwd), "title": term.title})


@app.get("/api/term")
async def term_list():
    return ok(get_terminals().list())


@app.post("/api/term/{term_id}/input")
async def term_input(term_id: str, payload: dict):
    term = get_terminals().get(term_id)
    if not term:
        return err("unknown terminal", 404)
    data = payload.get("data", "")
    if payload.get("line"):
        data += "\n"
    if not isinstance(data, str):
        return err("data must be a string")
    if len(data) > security.MAX_TERMINAL_WRITE:
        return err(f"paste too large (limit {security.MAX_TERMINAL_WRITE // 1024} KB "
                   "-- write a file and run it instead)", 413)
    term.write(data)
    return ok({"written": len(data)})


@app.post("/api/term/{term_id}/interrupt")
async def term_interrupt(term_id: str):
    term = get_terminals().get(term_id)
    if not term:
        return err("unknown terminal", 404)
    term.interrupt()
    return ok({"interrupted": True})


@app.get("/api/term/{term_id}/buffer")
async def term_buffer(term_id: str):
    term = get_terminals().get(term_id)
    if not term:
        return err("unknown terminal", 404)
    return ok({"buffer": term.buffer[-60000:]})


@app.delete("/api/term/{term_id}")
async def term_close(term_id: str):
    return ok({"closed": get_terminals().close(term_id)})


# --------------------------------------------------------------------------
# websocket
# --------------------------------------------------------------------------
@app.websocket("/ws")
async def ws(websocket: WebSocket):
    host = websocket.headers.get("host", "")
    origin = websocket.headers.get("origin")
    if not security.host_allowed(host, websocket.url.hostname) or \
            not security.origin_allowed(origin, host) or \
            not security.token_ok(websocket.headers, websocket.query_params.get("token")):
        await websocket.close(code=1008)      # policy violation: never accept
        return
    try:
        await websocket.accept()
    except RuntimeError:
        return
    q = bus.subscribe()
    try:
        await websocket.send_text(json.dumps({"kind": "hello", "payload": {
            "jobs": get_runner().list(20), "terminals": get_terminals().list()}}))
        while True:
            try:
                text = await asyncio.wait_for(q.get(), timeout=20)
                await websocket.send_text(text)
            except asyncio.TimeoutError:
                await websocket.send_text(json.dumps({"kind": "ping", "payload": {}}))
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        bus.unsubscribe(q)
