"""
FoamFlow Studio — running simulations.

Handles the three ways a case gets solved:

1. **OpenFOAM**, serial:     ``foamRun`` (or the legacy executable the case names)
2. **OpenFOAM**, parallel:   ``decomposePar`` → ``mpirun -np N foamRun -parallel``
   (→ ``reconstructPar`` optionally afterwards)
3. **Demo solver**:           ``backend/demo/demo_solver.py`` — only when
   OpenFOAM is not installed, always labelled DEMO in the UI/log.

All of them go through the same :class:`runner.Runner`, so the browser gets an
identical live experience: log lines, `Time = …` progress, residual JSONL,
start/stop, history, report.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import time
from pathlib import Path

from . import caseio, config as C, openfoam
from .runner import Job, Runner

DEMO_BANNER = (
    "DEMO MODE — OpenFOAM is not installed/compiled on this machine, so the "
    "built-in 2-D Taylor–Green vortex demo runs instead.\n"
    "Everything else (case files, logs, time directories, charts, reports) is "
    "real and produced exactly like a normal run."
)

# names that are legacy executables in v14 (kept for older cases)
LEGACY_APPS = {
    "icoFoam", "simpleFoam", "pimpleFoam", "pisoFoam", "rhoPimpleFoam",
    "rhoSimpleFoam", "rhoCentralFoam", "reactingFoam", "interFoam",
    "compressibleInterFoam", "multiphaseEulerFoam", "buoyantFoam",
    "solidDisplacementFoam", "laplacianFoam", "scalarTransportFoam",
}


def _app_exists(name: str) -> bool:
    probe = openfoam.probe()
    return bool(probe.get("binaries", {}).get(name, {}).get("ok")) or shutil.which(name) is not None


def resolve_controller(case: Path) -> dict:
    """What exactly should be executed for this case?"""
    solver = caseio.solver_of(case) or "incompressibleFluid"
    if solver in LEGACY_APPS:
        return {"mode": "legacy", "app": solver, "cmd": [solver],
                "label": f"legacy solver {solver}",
                "note": "The case names an older executable; v14 still builds most of them."}
    return {"mode": "module", "app": "foamRun", "module": solver,
            "cmd": ["foamRun", "-solver", solver],
            "label": f"foamRun -solver {solver}",
            "note": "OpenFOAM v14 executes solver modules through the foamRun application."}


def _mpirun() -> str:
    return shutil.which("mpirun") or shutil.which("mpiexec") or "mpirun"


def start(case: str, runner: Runner, *, cores: int = 1, demo: bool | None = None,
          reconstruct: bool = False, extra_args: str = "", label: str | None = None) -> dict:
    path = C.CASES_DIR / case
    if not caseio.is_case(path):
        raise ValueError(f"Unknown case {case!r}")

    probe = openfoam.probe()
    installed = probe.get("installed", False)
    if demo is None:
        demo = not installed

    ctrl = caseio.strip_comments(caseio.read_text(path / "system" / "controlDict"))
    time_end = None
    m = re.search(r"endTime\s+([-\d.eE+]+)\s*;", ctrl)
    if m:
        try:
            time_end = float(m.group(1))
        except ValueError:
            pass

    runs_dir = C.RUNS_DIR
    if demo:
        emit = runs_dir / f"pending-{int(time.time()*1000)}.jsonl"
        job = runner.start(
            kind="solve", title=label or f"DEMO solve · {case}",
            cmd=["python3", str(C.DEMO_DIR / "demo_solver.py"), "--case", str(path),
                 "--emit", str(emit)],
            cwd=path, case=path,
            meta={"mode": "demo", "case": case, "emit": str(emit), "timeEnd": time_end},
        )
        _rewrite_emit_path(job, emit)
        job.meta["banner"] = DEMO_BANNER
        runner.bus.broadcast("job", {"event": "banner", "jobId": job.id, "text": DEMO_BANNER})
        return job.summary()

    env = openfoam.runtime_env()
    target = resolve_controller(path)
    if cores and cores > 1:
        # 1. make sure the mesh is decomposed
        # show the decomposition output when it fails, instead of silently carrying on
        cmd = C.bash(
            'echo "== decomposePar ==\n"; '
            'if ! decomposePar -force > log.decomposePar 2>&1; then '
            'cat log.decomposePar; echo "decomposePar FAILED — see the lines above"; exit 1; fi; '
            'echo "mesh decomposed into ' + str(cores) + ' parts (log.decomposePar)"; '
            f'{_mpirun()} --allow-run-as-root -np {cores} {target["app"]} '
            f'{"-solver " + target["module"] if target["mode"] == "module" else ""} '
            f'-parallel {extra_args} 2>&1 | tee log.{target["app"]}')
        title = label or f"{case} · {cores} cores · {target['label']}"
        meta = {"mode": "parallel", "case": case, "cores": cores,
                "app": target["label"], "timeEnd": time_end, "reconstruct": reconstruct}
    else:
        args = extra_args.split() if extra_args else []
        cmd_list = target["cmd"] + args + (["-parallel"] if "parallel" in extra_args else [])
        cmd = C.bash(f'{" ".join(cmd_list)} 2>&1 | tee log.{target["app"]}')
        title = label or f"{case} · {target['label']}"
        meta = {"mode": "serial", "case": case, "app": target["label"], "timeEnd": time_end}

    emit = runs_dir / f"pending-{int(time.time()*1000)}.jsonl"
    meta["emit"] = str(emit)
    job = runner.start(kind="solve", title=title, cmd=cmd, cwd=path, env=env,
                       case=path, meta=meta)
    _start_log_followers(job, path, runner)
    if reconstruct and meta.get("mode") == "parallel":
        # merging processor*/ is the usual last step of a parallel study; do it as its
        # own visible job as soon as the solver exits successfully
        def _then(j: Job) -> None:
            if j.status != "done":
                return
            reconstruct_case(job.meta["case"], runner, cores or 2)
            runner.bus.broadcast("joblog", {"jobId": job.id,
                                            "line": "→ reconstructPar launched (merging processor folders)"})
        job.on_exit = _then
    return job.summary()


def _rewrite_emit_path(job, emit: Path) -> None:
    """The demo solver gets a per-job metrics file; normalise its path."""
    final = C.RUNS_DIR / job.id / "metrics.jsonl"
    _RENAME_MAP[job.id] = (emit, final)


_RENAME_MAP: dict[str, tuple[Path, Path]] = {}


def metrics_path(job_id: str) -> Path:
    return C.RUNS_DIR / job_id / "metrics.jsonl"


def resolve_metrics(job_id: str) -> Path | None:
    """Where are this job's live metrics? (demo: moved jsonl, OF: foamLog .dat)."""
    final = metrics_path(job_id)
    if final.exists():
        return final
    pending = _RENAME_MAP.get(job_id)
    if pending and pending[0].exists():
        return pending[0]
    return None


def _start_log_followers(job, case: Path, runner: Runner) -> None:
    """Tail log.foamRun for real OpenFOAM runs → live residuals for the charts."""
    import threading
    final = metrics_path(job.id)
    final.parent.mkdir(parents=True, exist_ok=True)

    def follow() -> None:
        import time as _t
        deadline = _t.time() + 6 * 3600
        seen = 0
        residuals: dict[str, float] = {}
        while _t.time() < deadline:
            log = case / "log.foamRun"
            if not log.exists():
                log = next(iter(sorted(case.glob("log.*"), key=lambda p: p.stat().st_mtime,
                                       reverse=True)), None)
            if log and log.exists():
                try:
                    text = log.read_text(errors="replace")
                except OSError:
                    text = ""
                for line in text.splitlines()[seen:]:
                    m = re.search(r"Solving for (\w+), Initial residual = ([-+0-9.eE]+)", line)
                    if m:
                        residuals[m.group(1)] = float(m.group(2))
                    mt = re.match(r"^Time = ([-+0-9.eE]+)", line.strip())
                    if mt:
                        try:
                            t = float(mt.group(1))
                        except ValueError:
                            continue
                        payload = {"time": t, "residuals": dict(residuals),
                                   "progress": job.progress, "source": "openfoam"}
                        with open(final, "a") as fh:
                            fh.write(json.dumps(payload) + "\n")
                        runner.bus.broadcast("metrics", {"jobId": job.id, **payload})
                seen = len(text.splitlines())
            if job.status not in ("running", "starting"):
                break
            _t.sleep(1.5)

    threading.Thread(target=follow, daemon=True).start()


def finalise_metrics(job_id: str) -> dict:
    """Move the demo metrics file into the run directory and record the end state."""
    src, dst = _RENAME_MAP.pop(job_id, (None, None))
    if src and src.exists():
        dst.parent.mkdir(parents=True, exist_ok=True)
        if dst.exists():
            dst.unlink()
        shutil.move(str(src), str(dst))
    return {"metrics": str(metrics_path(job_id))}


def reconstruct_case(case: str, runner: Runner, cores: int = 4) -> dict:
    """Alias kept for callers that want the job dict of reconstructPar."""
    return reconstruct(case, runner, cores)


def reconstruct(case: str, runner: Runner, cores: int = 4) -> dict:
    path = C.CASES_DIR / case
    return runner.start(kind="post", title=f"reconstructPar · {case}",
                        cmd=C.bash("reconstructPar 2>&1 | tee log.reconstructPar"),
                        cwd=path, env=openfoam.runtime_env(), case=path,
                        meta={"case": case, "step": "reconstructPar"}).summary()


def utility(case: str, runner: Runner, app: str, args: list[str] | None = None,
            label: str | None = None) -> dict:
    """Run any OpenFOAM utility (blockMesh, checkMesh, foamToVTK, …) in a case."""
    if not re.match(r"^[A-Za-z0-9_.\-]+$", app):
        raise ValueError("invalid application name")
    path = C.CASES_DIR / case
    args = args or []
    cmd = C.bash(f'{app} {" ".join(args)} 2>&1 | tee log.{app}')
    return runner.start(kind="utility", title=label or f"{app} · {case}", cmd=cmd,
                        cwd=path, env=openfoam.runtime_env(), case=path,
                        meta={"case": case, "app": app, "args": args}).summary()
