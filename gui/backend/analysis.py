"""
FoamFlow Studio — post-processing analyses.

The Post-process page used to stop at "here is a picture".  This module answers
the questions an engineer actually asks of a finished run, using the numbers in
the case (not the pixels):

* ``residual_story``   — is it converging?  fitted slope, projected iterations to
                        1e-4, an early-stop verdict and an ETA.
* ``field_story``      — min/max/mean, where the extremes are, how much of the
                        domain is in the boundary layer, vortical activity.
* ``force_story``      — coefficient history, mean over the last window, a drag
                        prior to compare against, and a convergence check.
* ``yplus_story``      — first-cell y⁺ per wall patch from the mesh and the physics.
* ``mesh_story``       — checkMesh-style numbers with a plain-language verdict.
* ``sweep_story``      — a case sweep (several runs of one family) summarised.

Every analysis returns ``{"available": bool, "why": str, ...}`` so the UI can
show a reason instead of an empty box, and ``"confidence"``/``"caveat"`` so a
model's answer is never presented as more than it is.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

from . import config as C

try:
    import numpy as np
    HAVE_NUMPY = True
except Exception:                                  # pragma: no cover
    np = None
    HAVE_NUMPY = False


def _case(name: str) -> Path:
    d = C.CASES_DIR / name
    if not d.is_dir():
        raise FileNotFoundError(f"no such case: {name}")
    return d


# ---------------------------------------------------------------------------
# convergence
# ---------------------------------------------------------------------------
def residual_story(case: str, field: str = "U") -> dict:
    """Fit log(residual) vs iteration and say what it means."""
    from . import post
    table = {}
    try:
        table = post.residual_series(_case(case)) or {}
    except Exception:
        table = {}
    rows = _residuals_from_logs(_case(case))
    if not table and not rows:
        return {"available": False, "why": "no residual history for this case yet — run "
                                           "a solver first (the demo solver writes one too)"}
    if not rows:
        # turn the {field: [values]} table into rows so both sources share one path
        n = max((len(v) for v in table.values()), default=0)
        rows = [{"iteration": i + 1, **{k: (v[i] if i < len(v) else None)
                                        for k, v in table.items()}} for i in range(n)]
    keys = [k for k in rows[0] if k not in ("iteration", "time") and rows[0][k] is not None]
    if not keys:
        return {"available": False, "why": "residual rows exist but carry no field values"}
    series = {}
    for k in keys:
        pts = [(r.get("iteration"), r[k]) for r in rows
               if r.get(k) is not None and r[k] and r[k] > 0]
        if len(pts) >= 5:
            series[k] = pts
    if not series:
        return {"available": False, "why": "fewer than five usable residual points"}

    def fit(pts):
        x = np.array([float(p[0]) for p in pts])
        y = np.log10(np.array([float(p[1]) for p in pts]))
        A = np.vstack([x, np.ones_like(x)]).T
        (slope, intercept), *_ = np.linalg.lstsq(A, y, rcond=None)
        pred = A @ np.array([slope, intercept])
        ss_res = float(((y - pred) ** 2).sum())
        ss_tot = float(((y - y.mean()) ** 2).sum()) or 1e-12
        return float(slope), float(1 - ss_res / ss_tot), float(intercept)

    # The built-in demo solver imposes the exact pressure field and reports the
    # divergence/energy scalars as monitors.  Those numbers therefore never iterate:
    # calling them "stalled" tells the user to fix a case that has nothing wrong.
    demo = (_case(case) / "postProcessing" / "demo").exists()
    non_iterated = {"p", "continuity", "ke"} if demo else set()

    out, slopes = {}, []
    for k, pts in series.items():
        last_it, last_val = pts[-1]
        first_val = pts[0][1]
        drop_total = math.log10(first_val) - math.log10(last_val)
        # Two questions, two windows.  "Did it come down at all?" is the whole
        # history; "is it still coming down?" is the recent part.  Fitting one line
        # through both is how a run that fell four decades and then levelled off gets
        # reported as "stalled" — the level-off is the *success*.
        tail = pts[max(0, int(len(pts) * 0.6)):] if len(pts) >= 10 else pts
        slope, r2, _icept = fit(tail)
        span = max(p[0] for p in tail) - min(p[0] for p in tail)
        if not (r2 >= 0.5 and span > 0):
            slope = 0.0
        # A trend has to be worth naming: 0.05 decades (a 12 % change) across the
        # fitted window.  Anything smaller is the residual floor breathing, and
        # calling that "diverging" sends people to fix a run that is fine.
        # A residual already at a small value gets a wider band: drifting up 30 %
        # from 5e-5 is the floor breathing, not a diverging run.
        band = (0.12 if last_val <= 1e-2 else 0.05) / max(span, 1.0)
        if slope < -band:
            eta = (math.log10(last_val) - math.log10(1e-4)) / slope
            eta = int(max(0, min(50000, eta)))
            verdict = "converging"
        elif slope > band:
            eta, verdict = None, "diverging"
        elif drop_total >= 0.5:
            eta, verdict = 0, "settled"
        elif drop_total > -0.1:                     # never came down at all
            eta, verdict = None, "at floor" if last_val <= 1e-3 else "stalled"
        elif abs(drop_total) < 0.1:
            # Flat from the very first sample *and steady*: this quantity is sitting
            # on its floor (a discretisation inconsistency, a monitored scalar), not
            # failing to converge.  Flat because it is jumping around is the other
            # thing entirely, and that stays "stalled".
            y = np.log10(np.array([p[1] for p in tail], float))
            scatter = float(np.std(y - (slope * np.array([p[0] for p in tail]) + y.mean())))
            eta, verdict = ((None, "at floor") if (scatter < 0.05 and last_val <= 1e-3)
                            else (None, "stalled"))
        else:
            # a trend that is too weak to name, with history that did move: this is
            # the residual floor breathing, not a run in trouble
            eta, verdict = None, ("at floor" if drop_total >= 1.0 else "stalled")
        if k in non_iterated:
            eta, verdict = None, "at floor"
        slopes.append(slope)
        out[k] = {"slope": round(slope, 6), "r2": round(r2, 3),
                  "lastIteration": last_it, "lastResidual": last_val,
                  "decadesDown": round(drop_total, 2),
                  "iterationsTo1e4": eta, "verdict": verdict,
                  "decadesPer100": round(-slope * 100, 3)}
    any_settled = any(v["verdict"] == "settled" for v in out.values())
    any_floor = any(v["verdict"] == "at floor" for v in out.values())
    any_stalled = any(v["verdict"] == "stalled" for v in out.values())
    any_conv = any(v["verdict"] == "converging" for v in out.values())
    small = len(rows) < 20
    if any(v["verdict"] == "diverging" for v in out.values()):
        overall = ("residuals are rising — stop the run and lower deltaT or the "
                   "relaxation factors")
    elif any_conv:
        left = max((v["iterationsTo1e4"] or 0) for v in out.values()
                   if v["verdict"] == "converging")
        if left:
            overall = f"converging — about {left} more iterations to 1e-4"
        else:
            floor = [k for k, v in out.items() if v["verdict"] == "at floor"]
            overall = "converged to 1e-4 — the iterated residuals are at the target"
            if floor:
                overall += (f" ({', '.join(floor)} are flat from the first sample: "
                            "they are monitored, not iterated)")
    elif any_stalled:
        floorish = {"p", "continuity", "ke", "k", "epsilon", "omega", "Courant"}
        big = [k for k, v in out.items()
               if v["verdict"] == "stalled" and v["lastResidual"] > 1e-3
               and k not in floorish]
        overall = (("residuals are flat at a high level — the run has stopped "
                    "converging: " + ", ".join(big)) if big else
                   "residuals are noisy but small — treat the run as converged and "
                   "judge it by the quantities you care about")
    elif any_floor and not any_settled:
        overall = ("steady — the residuals have been at their floor from the first "
                   "sample, which is what a quantity that is not being iterated looks "
                   "like; judge the run by the quantities you care about")
    elif any_settled:
        overall = (f"settled — the residuals fell up to "
                   f"{max(v['decadesDown'] for v in out.values()):.1f} decades and then "
                   "levelled off; that is what success looks like at steady state, and "
                   "it is normal inside a transient run")
    else:
        overall = ("no clear trend yet — check the mesh, the boundary conditions and the "
                   "relaxation factors before reading anything into these numbers")
    if small:
        overall = f"early: {len(rows)} iterations is not enough for a verdict ({overall})"
    if non_iterated:
        filled = [k for k in non_iterated if k in out]
        overall = overall.replace("they are monitored, not iterated",
                                  "demo monitors, not iterated") if filled else overall
    return {"available": True, "fields": out, "verdict": overall,
            "confidence": "high" if len(rows) >= 30 else "low (few iterations)",
            "story": overall,
            "iterations": len(rows),
            "caveat": "a straight line in log-scale residuals is a promising sign, "
                      "not proof: also check the quantities of interest are flat",
            "recommendation": _residual_recommendation(out)}


def _residual_recommendation(fields: dict) -> str:
    """What to do next — where "nothing" is an allowed, and common, answer."""
    rising = [k for k, v in fields.items() if v["verdict"] == "diverging"]
    if rising:
        return ("stop the run: " + ", ".join(rising) + " is rising — lower deltaT or the "
                "relaxation factors, and check the outlet for a reflection")
    # flat is only a problem when the field is still *large*: a residual parked at
    # 1e-5 has converged, a residual parked at 1e-1 has not.
    stalled = [k for k, v in fields.items() if v["verdict"] == "stalled"]
    floors_here = [k for k, v in fields.items() if v["verdict"] == "at floor"]
    # only the residuals that are still large are a problem; p/continuity/ke flat
    # from the first sample are the solver's discretisation floor, not a defect
    floorish = {"p", "continuity", "ke", "k", "epsilon", "omega", "Courant"}
    big = [k for k in stalled if fields[k]["lastResidual"] > 1e-3 and k not in floorish]
    if big:
        return ("these fields are flat but still large: " + ", ".join(big) +
                " — usual causes are an inconsistent outlet, too-large deltaT, or a mesh "
                "with high non-orthogonality")
    if "p" in fields:
        return ("nothing to fix here: the momentum residuals came down and p is the "
                "pressure equation's floor (the demo solver imposes the exact pressure, "
                "so it never iterates). Judge the run by the quantities you measure.")
    falling = [k for k, v in fields.items() if v["verdict"] == "converging"]
    floors = floors_here
    note = (f"; {', '.join(floors)} have been at their floor from the first sample "
            "(not iterated — nothing to do there)" if floors else "")
    if falling:
        slow = max((k for k in falling), key=lambda k: fields[k]["iterationsTo1e4"] or 0)
        left = fields[slow]["iterationsTo1e4"] or 0
        if not left:
            return f"{slow} and the other falling fields have reached 1e-4{note}"
        return (f"{slow} is the slowest of the falling fields and needs about {left} more "
                f"iterations to reach 1e-4{note}")
    return ("nothing to fix: every field fell and then held steady — judge the run by the "
            "quantities you care about being flat, not by the residual tail")


def _residuals_from_logs(case: Path) -> list[dict]:
    """Fallback: parse log.foamRun / log.* for 'Solving for Ux, Initial residual'."""
    rows: dict[int, dict] = {}
    seen = 0
    for log in sorted(case.glob("log.*")) + sorted(case.glob("*.log")):
        try:
            text = log.read_text(errors="replace")
        except OSError:
            continue
        for line in text.splitlines():
            mt = re.match(r"^Time = ([-+0-9.eE]+)", line.strip())
            if mt:
                seen += 1
                rows.setdefault(seen, {"iteration": seen, "time": float(mt.group(1))})
                continue
            m = re.search(r"Solving for (\w+), Initial residual = ([-+0-9.eE]+)", line)
            if m and seen:
                rows[seen][m.group(1)] = float(m.group(2))
            mu = re.search(r"local time step|Courant Number mean: ([-+0-9.eE]+) max: ([-+0-9.eE]+)", line)
            if mu and seen:
                rows[seen]["Courant"] = float(mu.group(2))
    return [rows[k] for k in sorted(rows)]


# ---------------------------------------------------------------------------
# field
# ---------------------------------------------------------------------------
def field_story(case: str, field: str = "U", component: str = "mag",
                time: float | None = None) -> dict:
    """Statistics, hot spots and structure of one field."""
    from . import dumps
    try:
        s = dumps.sample_field(_case(case), field, time, component=component)
    except Exception as exc:
        return {"available": False, "why": str(exc)}
    v = np.asarray(s["values"], dtype=float)
    if v.ndim < 2 or v.size == 0:
        return {"available": False,
                "why": f"the sampled {field} field came back empty — check that the "
                       f"case has been run and that {field} exists at the chosen time"}
    # a component of a vector field can legitimately be uniform (Uz in 2-D), and
    # argmin/argmax of a constant array raises "index out of bounds"; guard it.
    if not np.isfinite(v).any():
        return {"available": False, "why": f"{field} contains no finite values"}
    lo, hi = float(np.nanmin(v)), float(np.nanmax(v))
    imin = np.unravel_index(np.nanargmin(v), v.shape)
    imax = np.unravel_index(np.nanargmax(v), v.shape)
    # vorticity from the sampled field: curl_z = dv/dx - du/dy
    gy, gx = np.gradient(v)
    vort = float(np.abs(gx - gy).mean())
    # how much of the domain is "slow" — inside a boundary layer or a wake
    thresh = lo + 0.2 * (hi - lo)
    slow_fraction = float((v < thresh).mean())
    flat = (hi - lo) <= 1e-12 * max(1.0, abs(hi))
    return {"available": True, "field": field, "component": component,
            "min": round(lo, 6), "max": round(hi, 6),
            "mean": round(float(np.nanmean(v)), 6),
            "std": round(float(np.nanstd(v)), 6),
            "axes": s["axes"], "cells": s["cells"], "grid": [s["width"], s["height"]],
            "minAt": [int(imin[0]), int(imin[1])], "maxAt": [int(imax[0]), int(imax[1])],
            "vorticity": round(vort, 4),
            "slowFraction": round(slow_fraction, 3),
            "contrast": round((hi - lo) / max(1e-12, abs(hi), abs(lo)), 3),
            "uniform": bool(flat),
            "story": _field_sentence(field, component, lo, hi, slow_fraction, vort),
            "caveat": "statistics come from a nearest-cell sample on a 220 × 160 grid, "
                      "not from the volume integrals — use the forces for lift/drag"}


def _field_sentence(field, comp, lo, hi, slow, vort) -> str:
    parts = []
    if hi - lo < 1e-9:
        parts.append("the field is uniform — suspicious unless the flow is at rest")
    else:
        parts.append(f"the field spans {lo:.4g} to {hi:.4g}")
    if slow > 0.5:
        parts.append(f"{slow * 100:.0f}% of the domain is in the slow region, which is a "
                     "large wake or boundary layer")
    if vort > 0.5:
        parts.append("strong gradients everywhere: look for recirculation")
    return "; ".join(parts)


# ---------------------------------------------------------------------------
# forces
# ---------------------------------------------------------------------------
def force_story(case: str, patch: str | None = None) -> dict:
    """Mean coefficients over the last window, plus a prior to compare against."""
    from . import post as post_mod
    try:
        data = post_mod.forces(case) or {}
    except Exception as exc:
        return {"available": False, "why": str(exc)}
    if not data.get("available"):
        return {"available": False,
                "why": "no forces found — add the 'forces' function object on the "
                       "Pre-process page, then run the solver"}
    ser = data.get("series") or {}
    Fx, Fy = ser.get("Fx") or [], ser.get("Fy") or []
    if len(Fx) < 3:
        return {"available": False, "why": "the forces file exists but has fewer than "
                                           "three rows — let the run go longer"}
    # forceCoeffs-style files carry coefficients directly; forces.dat carries N, so
    # derive dimensionless numbers only when a reference velocity is known.
    from . import model_zoo
    Lo = _case_value(_case(case), "L", 1.0)
    nu_ = _case_value(_case(case), "nu", 1e-5)
    U = _case_value(_case(case), "U", 1.0)
    Re = U * Lo / max(nu_, 1e-12)
    area = float(np.pi * (Lo / 2) ** 2)
    prior = model_zoo.drag_prior(Re, area, area)
    rho = _case_value(_case(case), "rho", 1.0)
    q = 0.5 * rho * U * U * area
    cd = [f / q for f in Fx] if q else []
    cl = [f / q for f in Fy] if q else []
    force_like = abs(float(np.mean(Fx))) > 1e-9 if Fx else False
    if not force_like:
        return {"available": False,
                "why": "the forces file has no net force in x yet (the run may have "
                       "just started, or the patch name does not match a wall)"}
    tail = cd[-max(3, len(cd) // 5):]
    mean_cd = float(np.mean(tail))
    spread = float(np.std(tail))
    return {"available": True, "rows": len(Fx),
            "CdMean": round(mean_cd, 4), "CdSpread": round(spread, 4),
            "priorCd": prior["Cd"], "reynolds": round(Re, 1),
            "priorAgreement": (round(mean_cd / prior["Cd"], 2) if prior["Cd"] else None),
            "ClMean": round(float(np.mean(cl[-len(tail):])), 4) if cl else None,
            "converged": bool(spread < 0.02 * max(abs(mean_cd), 1e-9)),
            "story": (f"mean Cd over the last {len(tail)} rows is {mean_cd:.4f} "
                      f"(±{spread:.4f}); " +
                      ("the history is flat, so the mean is meaningful." if spread < 0.02 * max(abs(mean_cd), 1e-9)
                       else "the history still moves, so average over more time or run longer.")),
            "caveat": (f"Cd uses rho={rho:g}, U={U:g} m/s and area={area:.4g} m² from "
                       "constant/; if your reference values differ, the number scales "
                       "linearly — the raw forces are in the plot")}


# ---------------------------------------------------------------------------
# y+ and mesh
# ---------------------------------------------------------------------------
def yplus_story(case: str, speed: float | None = None, nu: float | None = None) -> dict:
    from . import dumps
    from . import model_zoo
    d = _case(case)
    try:
        mesh = dumps.load_mesh(d)
    except Exception as exc:
        return {"available": False, "why": str(exc)}
    walls = [p for p in mesh["patches"] if p.get("type") == "wall"]
    if not walls:
        return {"available": False, "why": "this mesh has no wall patches"}
    U = float(speed if speed is not None else _case_value(d, "U", 1.0))
    nu_ = float(nu if nu is not None else _case_value(d, "nu", 1e-5))
    lo, hi = mesh["bounds"]
    L = float(max(hi[i] - lo[i] for i in range(3)))
    vols = mesh["cellVolumes"]
    h1 = float(np.cbrt(np.median(vols[vols > 0]))) if vols.size else L / 100
    y = model_zoo.first_cell_yplus(h1, U, nu_, L, target=1.0)
    return {"available": True, "firstCell": round(h1, 8), "U": U, "nu": nu_,
            "wallPatches": [w["name"] for w in walls], **{
                k: (round(v, 6) if isinstance(v, float) else v) for k, v in y.items()},
            "story": (f"first cell {h1:.4g} m at U={U:g} m/s gives y⁺ ≈ {y['yPlus']:.2f}: "
                      f"{y['treatment'].split(':')[0]}"),
            "caveat": "estimated from the median cell size; the solver's own yPlus "
                      "function object is exact and appears under Post-process → "
                      "function objects when it is enabled"}


def _case_value(case: Path, key: str, default: float) -> float:
    for p in (case / "constant" / "physicalProperties",
              case / "constant" / "transportProperties",
              case / "constant" / "momentumTransport"):
        if not p.exists():
            continue
        m = re.search(rf"^\s*{key}\s+\[[^\]]*\]\s+([-+0-9.eE]+)", p.read_text(errors="replace"), re.M)
        if m:
            try:
                return float(m.group(1))
            except ValueError:
                pass
    return default


def mesh_story(case: str) -> dict:
    from . import meshing
    try:
        q = meshing.mesh_quality(case)
    except Exception as exc:
        return {"available": False, "why": str(exc)}
    ideal = (q.get("cellsAcross") or 0) >= 60
    return {"available": True, **q,
            "story": ("cell count and spacing look reasonable for a 2-D case"
                      if ideal else "the mesh is coarse across the domain — refine "
                                    "before trusting a field map"),
            "caveat": "checkMesh itself is authoritative; this mirrors its main "
                      "criteria from the polyMesh"}


# ---------------------------------------------------------------------------
# sweeps
# ---------------------------------------------------------------------------
def sweep_story(case: str) -> dict:
    """Summarise a parameter sweep: which runs exist and what the spread is."""
    from . import server
    runs = [r for r in server.get_runner().list(limit=200) if r.get("case") == case]
    if len(runs) < 2:
        return {"available": False,
                "why": f"{len(runs)} run(s) for this case — a sweep needs at least two "
                       "(Automation → sweep.py creates a family)"}
    times = [r.get("duration") for r in runs if r.get("duration")]
    return {"available": True, "runs": len(runs),
            "durationMin": round(min(times), 1) if times else None,
            "durationMax": round(max(times), 1) if times else None,
            "story": f"{len(runs)} runs of {case}; runtime spans "
                     f"{min(times):.0f}–{max(times):.0f} s" if times else
                     f"{len(runs)} runs for {case}"}


def analyse(case: str, what: str = "all", **kw) -> dict:
    """One call for the UI: run the requested analyses and collect the failures."""
    picks = {
        "residuals": lambda: residual_story(case),
        "field": lambda: field_story(case, kw.get("field", "U"), kw.get("component", "mag"),
                                     kw.get("time")),
        "forces": lambda: force_story(case),
        "yplus": lambda: yplus_story(case, kw.get("speed"), kw.get("nu")),
        "mesh": lambda: mesh_story(case),
        "sweep": lambda: sweep_story(case),
    }
    names = list(picks) if what in ("all", None, "") else [what]
    out, orders = {}, ["residuals", "mesh", "field", "forces", "yplus", "sweep"]
    for n in names:
        if n not in picks:
            continue
        try:
            out[n] = picks[n]()
        except Exception as exc:                    # a broken analysis must not 500
            out[n] = {"available": False, "why": f"{type(exc).__name__}: {exc}"}
    return {"case": case, "analyses": out,
            "order": [n for n in orders if n in out],
            "summary": [f"{n}: {(out[n].get('story') or out[n].get('verdict') or out[n].get('why'))}"
                        for n in orders if n in out]}
