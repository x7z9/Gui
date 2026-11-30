"""
FoamFlow Studio — live prediction while a simulation runs.

Two things happen here, both from data that already exists:

**1. Surrogate / live forecast** (``live_forecast``)
   While a run is going, its residual history is fitted every couple of seconds.
   From the fit we project:

   * iterations and *seconds* still needed to reach the target residual;
   * whether the run is going to make it at all (the slope is flat or rising);
   * the final residual the run is heading for.

   This is a projection of *this* run, not a model of someone else's — which is
   why it can be right early and still honest later: every update replaces the
   previous one and carries its own R².

**2. Anomaly watch** (``anomaly``)
   Courant number, continuity, and per-field residual *jumps* are compared with
   the run's own recent history (a robust median/MAD window, not a fixed
   threshold).  A spike is reported with the iteration, what moved, and by how
   much — the GUI subscribes to these over the websocket as ``prediction``
   messages, so a diverging run is called out before it fills the disk.

Both are pure numpy and tolerate missing/NaN values, because live solver logs are
not a tidy dataset.
"""
from __future__ import annotations

import math
import time

try:
    import numpy as np
    HAVE_NUMPY = True
except Exception:                                  # pragma: no cover
    np = None
    HAVE_NUMPY = False

WINDOW = 240                 # points kept per field in memory
MAD_K = 6.0                  # how many robust sigmas count as an anomaly


def _rows_from_metrics(rows: list[dict]) -> dict:
    """{field: [values]} plus iterations from the jsonl rows the solver writes."""
    out: dict[str, list[float]] = {}
    iters: list[float] = []
    for i, r in enumerate(rows):
        res = r.get("residuals") or {}
        if not res and "residual" in r:
            res = {"residual": r["residual"]}
        for k, v in res.items():
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            out.setdefault(k, []).append(f)
        # a *steady* run writes "step", a transient one "time": the forecast needs a
        # monotone iteration axis, and for a transient run that axis is the time step
        it = r.get("step", r.get("iteration", r.get("time", i + 1)))
        iters.append(float(it) if isinstance(it, (int, float)) else float(i + 1))
    return {"fields": out, "iterations": iters, "courant": [
        float(r["courant"]) for r in rows if isinstance(r.get("courant"), (int, float))]}


# Residuals are *not* always monotone: a transient run oscillates around a floor,
# and a steady run's early iterations often bounce before they fall.  A forecast
# therefore describes the trend (falling / flat / rising over the last window) and
# never extrapolates to a target that the run is not approaching.
FLAT_BAND = 0.02          # less than 2% change over the window = flat (in log10)
# A residual that has already reached a small value and then drifts up by a few
# percent is sitting on its discretisation floor, not diverging.  "Rising" has to be
# reserved for a run in trouble, so a small level gets a wider band.
FLOOR_LEVEL = 1e-2        # below this, a residual is "small" for forecast purposes
FLOOR_BAND = 0.12         # 0.12 decades ≈ 32 % over the window still counts as flat


def _trend(y):
    """(slope, r2, change) of log10(y) over the window, in decades."""
    x = np.arange(len(y), dtype=float)
    A = np.vstack([x, np.ones_like(x)]).T
    (slope, icept), *_ = np.linalg.lstsq(A, y, rcond=None)
    pred = A @ np.array([slope, icept])
    ss_res = float(((y - pred) ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum()) or 1e-12
    return float(slope), float(1 - ss_res / ss_tot), float(y[-1] - y[0])


def live_forecast(rows: list[dict], *, target: float = 1e-4,
                  seconds_per_iteration: float | None = None,
                  min_points: int = 12) -> dict:
    """Project this run forward from its own residual history."""
    if not HAVE_NUMPY:
        return {"available": False, "why": "numpy is required for the forecast"}
    data = _rows_from_metrics(rows)
    fields = {}
    for name, vals in data["fields"].items():
        pts = [(i + 1, v) for i, v in enumerate(vals) if v and v > 0]
        if len(pts) < min_points:
            continue
        keep = max(min_points, int(len(pts) * 0.6))
        y = np.log10(np.array([p[1] for p in pts][-keep:], float))
        slope, r2, change = _trend(y)
        last_it, last_val = float(pts[-1][0]), float(pts[-1][1])
        per_iter = float(np.mean(np.diff([p[0] for p in pts]))) or 1.0
        band = FLOOR_BAND if last_val <= FLOOR_LEVEL else FLAT_BAND
        if abs(change) < band:
            status, iters_left = "flat", None
        elif slope < 0:
            status = "falling"
            if last_val > target:
                iters_left = max(0.0, (math.log10(last_val) - math.log10(target)) / -slope)
            else:
                iters_left = 0.0
        else:
            status, iters_left = "rising", None
        seconds_left = (iters_left * per_iter * seconds_per_iteration
                        if (iters_left is not None and seconds_per_iteration) else None)
        fields[name] = {
            "slope": round(float(slope), 6), "r2": round(float(r2), 3), "status": status,
            "changeDecades": round(float(change), 4),
            "lastIteration": int(last_it), "lastResidual": last_val,
            "iterationsToTarget": (int(iters_left) if iters_left is not None else None),
            "secondsToTarget": (round(float(seconds_left), 1) if seconds_left is not None else None),
        }
    if not fields:
        return {"available": False,
                "why": f"not enough residual history yet (need {min_points}+ points per field)"}
    rising = [k for k, f in fields.items() if f["status"] == "rising"]
    falling = [k for k, f in fields.items() if f["status"] == "falling"]
    flat = [k for k, f in fields.items() if f["status"] == "flat"]
    if rising:
        verdict = "residuals are rising — stop it and reduce deltaT or the relaxation factors"
    elif falling:
        verdict = "will converge"
    else:
        verdict = "converged / steady — residuals are flat (that is the goal in a transient run)"
    total_iters = max((f["iterationsToTarget"] or 0) for f in fields.values())
    secs = [f["secondsToTarget"] for f in fields.values() if f["secondsToTarget"]]
    return {"available": True, "fields": fields, "verdict": verdict,
            "rising": rising, "falling": falling, "flat": flat,
            "iterationsRemaining": int(total_iters) if total_iters else 0,
            "etaSeconds": round(max(secs), 1) if secs else None,
            "confidence": ("high" if all(f["r2"] > 0.85 for f in fields.values())
                           else "medium" if all(f["r2"] > 0.5 for f in fields.values())
                           else "low (the history is noisy; treat as a hint)"),
            "target": target,
            "caveat": "a log-linear extrapolation of the residuals of THIS run — it "
                      "replaces itself every update, and it cannot know about a "
                      "boundary condition that changes later",
            "updated": time.time()}


def anomaly(rows: list[dict], *, window: int = 40) -> dict:
    """Flag abrupt changes relative to the run's own recent behaviour."""
    if not HAVE_NUMPY:
        return {"available": False, "why": "numpy is required"}
    data = _rows_from_metrics(rows)
    flags = []

    def check(name: str, series: list[float]):
        if len(series) < 8:
            return
        arr = np.array(series, float)
        arr = arr[np.isfinite(arr)]
        if arr.size < 8:
            return
        base = arr[-window - 1:-1] if arr.size > window else arr[:-1]
        med = float(np.median(base))
        mad = float(np.median(np.abs(base - med))) or 1e-12
        last = float(arr[-1])
        z = (last - med) / (1.4826 * mad)
        if abs(z) >= MAD_K:
            flags.append({"field": name, "value": last, "median": med,
                          "zScore": round(z, 2),
                          "kind": "jump up" if z > 0 else "jump down",
                          "hint": ("residual jumped: a boundary condition or a mesh "
                                   "cell is misbehaving" if "residual" in name.lower()
                                   else "check deltaT / Courant number")})

    for name, vals in data["fields"].items():
        check(f"residual {name}", vals)
    if len(data["courant"]) >= 8:
        check("Courant", data["courant"])
    return {"available": True, "flags": flags,
            "clean": not flags,
            "story": ("nothing unusual in the last points" if not flags else
                      f"{len(flags)} abrupt change(s) detected"),
            "method": f"median/MAD over the last {window} points, |z| ≥ {MAD_K:g}",
            "updated": time.time()}


def field_lookahead(rows: list[dict], target: float = 1e-4) -> dict:
    """A compact one-line answer for the solver page."""
    f = live_forecast(rows, target=target)
    if not f.get("available"):
        return f
    return {"available": True, "verdict": f["verdict"],
            "iterationsRemaining": f["iterationsRemaining"],
            "etaSeconds": f["etaSeconds"], "confidence": f["confidence"],
            "detail": f}


# ---------------------------------------------------------------------------
# surrogate: predict from case features with the models trained on your runs
# ---------------------------------------------------------------------------
def surrogate(case: str, model: str | None = None) -> dict:
    """Use the local ML model (Predict page) for a live "what should happen"."""
    from . import ml
    try:
        models = ml.list_models()
    except Exception as exc:
        return {"available": False, "why": f"the model index could not be read: {exc}"}
    if not models:
        return {"available": False,
                "why": "no trained model yet — Predict → Create demo training set → "
                       "Train, then come back"}
    chosen = None
    for m in models:
        if model and m.get("name") == model:
            chosen = m
            break
    chosen = chosen or models[-1]
    try:
        p = ml.predict(chosen["name"], _case_features(case))
    except Exception as exc:
        return {"available": False, "why": f"{chosen.get('name')}: {exc}"}
    return {"available": True, "model": chosen.get("name"), "prediction": p,
            "metrics": chosen.get("metrics") or {},
            "caveat": "trained on the runs in this workspace; the score is "
                      "leave-one-out and is only as good as the number of runs"}


def _case_features(case: str) -> dict:
    """The features the ML models expect, read from the case itself."""
    from . import config as C, dumps
    from .ml_data import FEATURES
    d = C.CASES_DIR / case
    feats = {k: 0.0 for k in FEATURES}
    try:
        mesh = dumps.load_mesh(d)
        feats["cells"] = float(mesh["nCells"])
        feats["patches"] = float(len(mesh["patches"]))
        lo, hi = mesh["bounds"]
        feats["extent"] = float(max(float(hi[i]) - lo[i] for i in range(3)))
    except Exception:
        pass
    try:
        text = (d / "system" / "controlDict").read_text(errors="replace")
        import re
        for key, feat in (("deltaT", "deltaT"), ("endTime", "endTime"), ("writeInterval", "writeInterval")):
            m = re.search(rf"^\s*{key}\s+([-+0-9.eE]+)\s*;", text, re.M)
            if m:
                feats[feat] = float(m.group(1))
    except OSError:
        pass
    # keep only what the model was trained on
    return {k: float(v) for k, v in feats.items()}


def history_windows(job_id: str, tail: int = 400) -> list[dict]:
    """Read the live metrics file of a job (used by the API and the watcher)."""
    from .simulate import resolve_metrics
    import json
    p = resolve_metrics(job_id)
    if not p or not p.exists():
        return []
    rows = []
    for line in p.read_text(errors="replace").splitlines()[-tail:]:
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


# ---------------------------------------------------------------------------
# watcher: push a forecast + anomaly verdict while a job runs
# ---------------------------------------------------------------------------
class LiveWatcher:
    """Follow one running job and broadcast ``prediction`` messages.

    Started by ``POST /api/predict/watch/{job_id}``; it stops by itself when the
    job leaves the running state, and its last message says so.  The browser can
    also poll ``GET /api/predict/live/{job_id}`` instead — both use the same
    functions, so they cannot disagree.
    """

    def __init__(self, bus, runner, job_id: str, interval: float = 3.0,
                 target: float = 1e-4) -> None:
        self.bus, self.runner, self.job_id = bus, runner, job_id
        self.interval, self.target = interval, target
        self._stop = False
        self.thread = None

    def start(self) -> "LiveWatcher":
        import threading
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()
        return self

    def stop(self) -> None:
        self._stop = True

    def _loop(self) -> None:
        last_sent = 0.0
        while not self._stop:
            job = self.runner.get(self.job_id)
            rows = history_windows(self.job_id)
            spi = None
            if job and job.started and rows:
                spi = max(1e-3, (time.time() - job.started) / max(1, len(rows)))
            forecast = live_forecast(rows, target=self.target,
                                     seconds_per_iteration=spi) if rows else {}
            anomaly = anomaly(rows) if rows else {"available": False}
            payload = {"jobId": self.job_id, "points": len(rows),
                       "forecast": forecast, "anomaly": anomaly}
            # only broadcast when something moved, so a quiet run stays quiet
            stamp = (len(rows), (forecast or {}).get("verdict"),
                     (anomaly or {}).get("clean"))
            if stamp != last_sent and (forecast or {}).get("available"):
                last_sent = stamp
                try:
                    self.bus.broadcast("prediction", payload)
                except Exception:
                    pass
            if job and job.status not in ("running", "starting", "stopping"):
                try:
                    self.bus.broadcast("prediction", {**payload, "final": True,
                                                     "status": job.status})
                except Exception:
                    pass
                return
            for _ in range(int(max(1, self.interval * 4))):
                if self._stop:
                    return
                time.sleep(0.25)


_WATCHERS: dict[str, LiveWatcher] = {}


def watch(bus, runner, job_id: str, **kw) -> LiveWatcher:
    """One watcher per job: pressing the button twice must not double the traffic."""
    existing = _WATCHERS.get(job_id)
    if existing and existing.thread and existing.thread.is_alive() and not existing._stop:
        return existing
    w = LiveWatcher(bus, runner, job_id, **kw).start()
    _WATCHERS[job_id] = w
    for jid in [k for k, v in _WATCHERS.items() if not (v.thread and v.thread.is_alive())]:
        _WATCHERS.pop(jid, None)
    return w
