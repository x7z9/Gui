"""
FoamFlow Studio — job runner.

One abstraction for "start a process, watch it live, stop it":

* ``Job``      – a managed child process (solver, mesher, build, python script)
* stdout/stderr streamed line-by-line into an in-memory ring buffer *and* the
  websocket bus, so the browser console shows output the moment it appears;
* every job writes ``runs/<id>/log.txt`` + ``runs/<id>/job.json`` so history
  survives a page reload / server restart;
* OpenFOAM fatal errors are recognised and turned into a friendly message.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import config as C
from .config import SUBPROCESS_TEXT
from . import openfoam

MAX_LINES = 4000
FATALS = [
    (re.compile(r"FOAM FATAL (?:IO )?ERROR"), "OpenFOAM fatal error"),
    (re.compile(r"FOAM FATAL"), "OpenFOAM fatal error"),
    (re.compile(r"Segmentation fault"), "Segmentation fault"),
    (re.compile(r"mpirun.*exited with non-zero"), "MPI aborted"),
]


@dataclass
class Job:
    id: str
    kind: str
    title: str
    cmd: list[str]
    cwd: str
    env: dict
    case: Optional[str] = None
    meta: dict = field(default_factory=dict)
    status: str = "starting"          # starting | running | stopping | done | failed | stopped
    exit_code: Optional[int] = None
    error: Optional[str] = None
    created: float = field(default_factory=time.time)
    started: Optional[float] = None
    ended: Optional[float] = None
    lines: list[str] = field(default_factory=list)
    progress: float = 0.0
    time_now: Optional[float] = None
    time_end: Optional[float] = None
    on_exit: Optional[object] = None      # optional callable(Job) after the process ends
    process: Optional[subprocess.Popen] = None
    _stop_requested: bool = False

    # --- derived -----------------------------------------------------------
    @property
    def logfile(self) -> Path:
        return C.RUNS_DIR / self.id / "log.txt"

    @property
    def duration(self) -> float:
        end = self.ended or time.time()
        return round(end - (self.started or self.created), 1)

    def summary(self) -> dict:
        return {
            "id": self.id, "kind": self.kind, "title": self.title,
            "status": self.status, "exitCode": self.exit_code, "error": self.error,
            "cwd": self.cwd, "case": self.case, "meta": self.meta,
            "created": self.created, "started": self.started, "ended": self.ended,
            "duration": self.duration, "progress": round(self.progress, 3),
            "timeNow": self.time_now, "timeEnd": self.time_end,
            "lines": len(self.lines),
            "cmd": " ".join(self.cmd) if isinstance(self.cmd, list) else str(self.cmd),
        }


def _signal_group(proc, sig: str) -> None:
    """Signal the whole process group where that exists, else just the child.

    Windows has neither ``os.getpgid`` nor ``signal.SIGKILL``; touching either one
    raised AttributeError, which the old ``except OSError`` could not catch — so
    "Stop" on a Windows build would have crashed the request instead of stopping
    the solver.
    """
    if os.name == "posix":
        try:
            os.killpg(os.getpgid(proc.pid), getattr(signal, f"SIG{sig}"))
            return
        except (OSError, AttributeError):
            pass
    try:
        proc.terminate() if sig == "TERM" else proc.kill()
    except OSError:
        pass


class Runner:
    def __init__(self, bus, clock=None):
        """
        bus    – object with ``broadcast(kind, payload)`` (websocket fan-out)
        clock  – optional callable returning epoch seconds (tests)
        """
        self.bus = bus
        self.jobs: dict[str, Job] = {}
        self.lock = threading.RLock()
        self._load_history()

    # -- persistence --------------------------------------------------------
    def _load_history(self) -> None:
        for meta_file in sorted(C.RUNS_DIR.glob("*/job.json")):
            try:
                data = json.loads(meta_file.read_text(encoding="utf-8", errors="replace"))
                job = Job(
                    id=data["id"], kind=data.get("kind", "case"), title=data.get("title", ""),
                    cmd=data.get("cmd", []), cwd=data.get("cwd", ""), env={},
                    case=data.get("case"), meta=data.get("meta", {}),
                    status=data.get("status", "done"), exit_code=data.get("exitCode"),
                    error=data.get("error"), created=data.get("created", 0),
                    started=data.get("started"), ended=data.get("ended"),
                    progress=data.get("progress", 0.0), time_now=data.get("timeNow"),
                    time_end=data.get("timeEnd"),
                )
                log = C.RUNS_DIR / job.id / "log.txt"
                if log.exists():
                    job.lines = log.read_text(errors="replace").splitlines()[-MAX_LINES:]
                if job.status in ("running", "starting", "stopping"):
                    job.status, job.error = "stopped", "server restarted while running"
                self.jobs[job.id] = job
            except Exception:
                continue

    def _save(self, job: Job) -> None:
        d = C.RUNS_DIR / job.id
        d.mkdir(parents=True, exist_ok=True)
        payload = job.summary()
        payload["cmd"] = job.cmd
        (d / "job.json").write_text(json.dumps(payload, indent=2))

    # -- lifecycle ----------------------------------------------------------
    def start(self, kind: str, title: str, cmd: list[str], cwd: str | Path,
              env: dict | None = None, case: str | Path | None = None,
              meta: dict | None = None) -> Job:
        job_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]
        job = Job(id=job_id, kind=kind, title=title,
                  cmd=cmd if isinstance(cmd, list) else [cmd],
                  cwd=str(cwd), env=env or openfoam.runtime_env(),
                  case=str(case) if case else None, meta=meta or {})
        with self.lock:
            self.jobs[job.id] = job
            self._save(job)
        if isinstance(cmd, str):
            job.cmd = C.bash(cmd)

        self._broadcast("job", {"event": "created", **job.summary()})
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def _run(self, job: Job) -> None:
        job.logfile.parent.mkdir(parents=True, exist_ok=True)
        log = open(job.logfile, "a", encoding="utf-8", errors="replace")
        job.started = time.time()
        job.status = "running"
        self._save(job)
        try:
            proc = subprocess.Popen(
                job.cmd, cwd=job.cwd, env=job.env, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=1, **SUBPROCESS_TEXT,
                preexec_fn=os.setsid if os.name == "posix" else None,
            )
        except OSError as exc:
            job.status, job.error = "failed", f"Could not start: {exc}"
            log.write(job.error + "\n")
            log.close()
            self._broadcast("job", {"event": "exit", **job.summary()})
            self._save(job)
            return

        job.process = proc
        self._broadcast("job", {"event": "started", **job.summary()})

        # stream
        assert proc.stdout is not None
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            log.write(line + "\n")
            job.lines.append(line)
            if len(job.lines) > MAX_LINES:
                del job.lines[: len(job.lines) - MAX_LINES]
            self.bus.broadcast("joblog", {"jobId": job.id, "line": line})
            self._scan(job, line)

        proc.wait()
        job.exit_code = proc.returncode
        job.ended = time.time()
        if job._stop_requested:
            job.status = "stopped"
        elif proc.returncode == 0:
            job.status, job.progress = "done", 1.0
        else:
            job.status = "failed"
            for rx, label in FATALS:
                if rx.search("\n".join(job.lines[-200:])):
                    job.error = label
                    break
            if not job.error:
                job.error = f"exit code {proc.returncode}"
        log.close()
        self._save(job)
        self._broadcast("job", {"event": "exit", **job.summary()})
        self._run_hook(job)

    def _run_hook(self, job: Job) -> None:
        """Call ``job.on_exit`` once, after the exit event (reconstructPar & co)."""
        hook = getattr(job, "on_exit", None)
        job.on_exit = None
        if hook is None:
            return
        try:
            hook(job)
        except Exception as exc:      # a hook must never take the server down
            self._broadcast("joblog", {"jobId": job.id, "line": f"[hook failed] {exc}"})

    def _scan(self, job: Job, line: str) -> None:
        """Recognise OpenFOAM progress markers and update progress/time."""
        m = re.match(r"^\s*Time = ([-\d.eE+]+)", line)
        if m:
            try:
                job.time_now = float(m.group(1))
            except ValueError:
                return
            if job.time_end:
                job.progress = max(0.0, min(1.0, (job.time_now or 0) / job.time_end))
        elif "Courant Number" in line or line.startswith("ExecutionTime"):
            pass
        elif "FOAM FATAL" in line:
            job.error = line.strip()[:300]

    def _broadcast(self, kind: str, payload: dict) -> None:
        try:
            self.bus.broadcast(kind, payload)
        except Exception:
            pass

    def stop(self, job_id: str, timeout: float = 10.0) -> bool:
        job = self.jobs.get(job_id)
        if not job or not job.process or job.process.poll() is not None:
            return False
        job._stop_requested = True
        job.status = "stopping"
        self._save(job)
        self._broadcast("job", {"event": "stopping", **job.summary()})
        _signal_group(job.process, "TERM")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if job.process.poll() is not None:
                return True
            time.sleep(0.2)
        _signal_group(job.process, "KILL")
        return True

    # -- queries ------------------------------------------------------------
    def get(self, job_id: str) -> Optional[Job]:
        return self.jobs.get(job_id)

    def list(self, limit: int = 50, kind: str | None = None) -> list[dict]:
        jobs = sorted(self.jobs.values(), key=lambda j: j.created, reverse=True)
        if kind:
            jobs = [j for j in jobs if j.kind == kind]
        return [j.summary() for j in jobs[:limit]]

    def lines(self, job_id: str, tail: int = 500) -> list[str]:
        job = self.jobs.get(job_id)
        return job.lines[-tail:] if job else []

    def active(self) -> list[dict]:
        return [j.summary() for j in self.jobs.values()
                if j.status in ("running", "starting", "stopping")]

    def shutdown(self) -> None:
        for job in list(self.jobs.values()):
            if job.process and job.process.poll() is None:
                self.stop(job.id, timeout=3)


# --------------------------------------------------------------------------
# helpers used by the API layer
# --------------------------------------------------------------------------
def foam_command(app: str, case: Path, *args: str, env: dict | None = None) -> tuple[list[str], Path, dict]:
    """Build the argv for an OpenFOAM application inside a case directory."""
    cmd = [app, *args]
    return cmd, case, env or openfoam.runtime_env()


def has_binary(name: str) -> bool:
    return openfoam.probe().get("binaries", {}).get(name, {}).get("ok", False) or shutil.which(name) is not None
