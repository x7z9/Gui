"""
FoamFlow Studio — feature extraction for the ML models.

Runs are the source of truth: each finished job's log + case give numeric
features, each run's residual history gives targets. Nothing is simulated here.
"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

try:                       # numpy is optional: the rest of the GUI runs without it
    import numpy as np
    HAVE_NUMPY = True
except Exception:          # pragma: no cover
    np = None
    HAVE_NUMPY = False


class MissingDependency(RuntimeError):
    """Raised when an optional scientific package is missing."""


def _require_numpy() -> None:
    if not HAVE_NUMPY:
        raise MissingDependency(
            "building a dataset needs numpy — install the full extras: "
            "pip install 'foamflow-studio[full]' or sudo apt install python3-numpy")

from . import caseio, config as C

FEATURES = {
    "outcome": ["n_cells", "n_patches", "deltaT", "endTime", "nu", "cores",
                "n_fields", "log_endTime", "log_deltaT", "is_parallel"],
    "early_stop": ["early_mean", "early_min", "early_max", "early_slope",
                   "early_n", "n_fields"],
}


def _run_meta(run_dir: Path) -> dict:
    p = run_dir / "job.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8", errors="replace"))
    except Exception:
        return {}


def _residuals_from_setup(setup: Path) -> dict[str, list[float]]:
    """Residual table for one run directory (metrics.jsonl or the case on disk)."""
    table: dict[str, list[float]] = {}
    metrics = setup / "metrics.jsonl"
    if metrics.exists():
        for line in metrics.read_text(errors="replace").splitlines():
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            for k, v in obj.get("residuals", {}).items():
                table.setdefault(k, []).append(float(v))
        if table:
            return table
    case = setup / "case"
    if case.is_dir():
        from .post import residual_series
        return residual_series(case)
    return {}


def _case_features(case: Path | None, meta: dict) -> dict:
    f = {"n_cells": 0.0, "n_patches": 0.0, "deltaT": 0.0, "endTime": 0.0,
         "nu": 0.0, "cores": float(meta.get("cores", 1)), "n_fields": 0.0,
         "log_endTime": 0.0, "log_deltaT": 0.0,
         "is_parallel": 1.0 if meta.get("mode") == "parallel" else 0.0}
    if not case or not case.exists():
        return f
    try:
        from .dumps import load_mesh
        mesh = load_mesh(case)
        f["n_cells"] = float(mesh["nCells"])
        f["n_patches"] = float(len(mesh["patches"]))
    except Exception:
        pass
    ctrl = caseio.strip_comments(caseio.read_text(case / "system" / "controlDict"))
    for key, feat in (("endTime", "log_endTime"), ("deltaT", "log_deltaT")):
        m = re.search(rf"{key}\s+([-\d.eE+]+)\s*;", ctrl)
        if m:
            try:
                f[feat] = math.log10(abs(float(m.group(1))) + 1e-30)
            except ValueError:
                pass
    pp = case / "constant" / "physicalProperties"
    if pp.exists():
        m = re.search(r"\bnu\s+([-\d.eE+]+)\s*;", pp.read_text(errors="replace"))
        if m:
            f["nu"] = float(m.group(1))
    # linear (not log) deltas for the regressor
    m = re.search(r"endTime\s+([-\d.eE+]+)\s*;", ctrl)
    f["endTime"] = float(m.group(1)) if m else 0.0
    m = re.search(r"deltaT\s+([-\d.eE+]+)\s*;", ctrl)
    f["deltaT"] = float(m.group(1)) if m else 0.0
    f["n_fields"] = float(len(caseio.field_files(case)))
    return f


def collect_training_rows(kind: str) -> tuple[list[dict], list[str]]:
    _require_numpy()
    """Walk every run directory → (features, targets) rows."""
    rows, notes = [], []
    for run_dir in sorted(C.RUNS_DIR.iterdir()) if C.RUNS_DIR.exists() else []:
        if not run_dir.is_dir():
            continue
        setup = run_dir
        meta = _run_meta(run_dir)
        if meta.get("kind") not in (None, "solve"):
            continue
        table = _residuals_from_setup(setup)
        if not table:
            continue
        merged = np.concatenate([np.array(v, dtype=float)
                                 for k, v in table.items() if k.lower() != "time"])
        merged = merged[np.isfinite(merged)]
        merged = merged[merged > 0]
        if merged.size < 4:
            notes.append(f"{run_dir.name}: too few residual samples")
            continue
        case = Path(meta.get("case", "")) if meta.get("case") else None
        feats = _case_features(case, meta)
        feats["n_fields"] = max(feats["n_fields"], float(len(table)))

        early = merged[: max(3, merged.size // 5)]
        early_x = np.arange(len(early), dtype=float)
        slope = float(np.polyfit(early_x, np.log10(early + 1e-30), 1)[0]) if len(early) > 2 else 0.0
        targets = {
            "final_residual_mean": float(np.log10(merged[-max(3, merged.size // 10):].mean() + 1e-30)),
            "n_samples": float(merged.size),
            "iterations_to_1e-4": float(np.argmax(merged < 1e-4)) if (merged < 1e-4).any() else float(merged.size),
            "erratic": float(np.std(np.diff(np.log10(merged + 1e-30))) if merged.size > 3 else 0.0),
        }
        if kind == "early_stop":
            feats = {
                "early_mean": float(np.log10(early.mean() + 1e-30)),
                "early_min": float(np.log10(early.min() + 1e-30)),
                "early_max": float(np.log10(early.max() + 1e-30)),
                "early_slope": slope,
                "early_n": float(len(early)),
                "n_fields": feats["n_fields"],
            }
        rows.append({"run": run_dir.name, "features": feats, "targets": targets,
                     "case": str(case) if case else None})
    return rows, notes


def features_for_run(run_id: str) -> dict:
    run_dir = C.RUNS_DIR / run_id
    meta = _run_meta(run_dir)
    case = Path(meta.get("case", "")) if meta.get("case") else None
    return _case_features(case, meta)


def dataset_overview() -> dict:
    rows, notes = collect_training_rows("outcome")
    return {
        "runs": [{"run": r["run"], "case": r["case"], **{k: round(v, 4) for k, v in r["targets"].items()}}
                 for r in rows],
        "count": len(rows), "notes": notes,
        "features": FEATURES,
        "targets": list(rows[0]["targets"]) if rows else [],
    }
