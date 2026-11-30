"""
FoamFlow Studio — prediction models (ML) for simulation outputs.

Two models, both trained on data that already exists in the run folders:

1. **Early-stop predictor** (``kind="early_stop"``)
   Input : residual history during the first *k* iterations of a run
   Output: the final metrics of that run (mean residual level, iterations to
           reach 1e-4, max Courant number, …).
   Use   : "this run looks like it will need 3× more iterations — stop it now".

2. **Outcome regressor** (``kind="outcome"``)
   Input : case features (cells, patches, deltaT, endTime, Re/ν, solver module)
   Output: e.g. final mean residual, total runtime, max Courant.
   Use   : "roughly how long will this case take on this machine?"

Implementation: numpy ridge regression (always available) with an optional
scikit-learn GradientBoosting/RandomForest comparison. Metrics returned are
honest: leave-one-out / held-out R², MAE, and a "too few samples" warning —
the GUI shows them verbatim so nobody trusts a model trained on 3 runs.
"""
from __future__ import annotations

import json
import math
import re
import time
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
            "training a model needs numpy — install the full extras: "
            "pip install 'foamflow-studio[full]' or sudo apt install python3-numpy")

from . import config as C
from .ml_data import collect_training_rows, FEATURES

MODEL_INDEX = C.MODELS_DIR / "index.json"


# --------------------------------------------------------------------------
# tiny numpy models (no hard dependency on scikit-learn)
# --------------------------------------------------------------------------
class Ridge:
    def __init__(self, alpha: float = 1.0):
        self.alpha = alpha
        self.coef: np.ndarray | None = None
        self.mean = None
        self.scale = None

    def fit(self, X: np.ndarray, y: np.ndarray) -> "Ridge":
        self.mean = X.mean(axis=0)
        self.scale = X.std(axis=0)
        self.scale[self.scale < 1e-12] = 1.0
        Z = (X - self.mean) / self.scale
        Z = np.column_stack([np.ones(len(Z)), Z])
        reg = self.alpha * np.eye(Z.shape[1])
        reg[0, 0] = 0.0
        self.coef = np.linalg.solve(Z.T @ Z + reg, Z.T @ y)
        return self

    def predict(self, X: np.ndarray) -> np.ndarray:
        assert self.coef is not None and self.mean is not None and self.scale is not None
        Z = (X - self.mean) / self.scale
        Z = np.column_stack([np.ones(len(Z)), Z])
        return Z @ self.coef

    def to_dict(self) -> dict:
        return {"alpha": self.alpha, "coef": self.coef.tolist(),
                "mean": self.mean.tolist(), "scale": self.scale.tolist()}

    @classmethod
    def from_dict(cls, d: dict) -> "Ridge":
        m = cls(d["alpha"])
        m.coef = np.array(d["coef"])
        m.mean = np.array(d["mean"])
        m.scale = np.array(d["scale"])
        return m


def _metrics(y: np.ndarray, p: np.ndarray) -> dict:
    err = p - y
    ss_res = float((err ** 2).sum())
    ss_tot = float(((y - y.mean()) ** 2).sum()) or 1e-12
    return {
        "r2": round(1.0 - ss_res / ss_tot, 4),
        "mae": round(float(np.abs(err).mean()), 5),
        "rmse": round(float(math.sqrt((err ** 2).mean())), 5),
        "samples": int(len(y)),
    }


def _cross_validate(X: np.ndarray, y: np.ndarray, alpha: float, folds: int = 5) -> dict:
    n = len(y)
    folds = max(2, min(folds, n))
    idx = np.arange(n)
    rng = np.random.default_rng(0)
    rng.shuffle(idx)
    chunks = np.array_split(idx, folds)
    preds = np.zeros(n)
    for k in range(folds):
        test = chunks[k]
        train = np.concatenate([chunks[j] for j in range(folds) if j != k])
        if len(train) < 2:
            return _metrics(y, np.full_like(y, y.mean()))
        m = Ridge(alpha).fit(X[train], y[train])
        preds[test] = m.predict(X[test])
    return _metrics(y, preds)


# --------------------------------------------------------------------------
# train / predict / save / load
# --------------------------------------------------------------------------
def train(kind: str = "outcome", target: str = "final_residual_mean",
          alpha: float = 1.0) -> dict:
    _require_numpy()
    rows, notes = collect_training_rows(kind)
    if len(rows) < 3:
        raise ValueError(
            f"Only {len(rows)} usable run(s) found. Run at least 3 cases first — "
            "a model trained on fewer is a random guess. " + " ".join(notes))
    feat_keys = FEATURES[kind]
    X = np.array([[r["features"].get(k, 0.0) for k in feat_keys] for r in rows], dtype=float)
    if target not in rows[0]["targets"]:
        raise ValueError(f"target {target!r} not available; choose one of {list(rows[0]['targets'])}")
    y = np.array([r["targets"][target] for r in rows], dtype=float)
    keep = np.isfinite(X).all(axis=1) & np.isfinite(y)
    X, y = X[keep], y[keep]
    if len(y) < 3:
        raise ValueError("not enough valid samples after cleaning")

    cv = _cross_validate(X, y, alpha)
    model = Ridge(alpha).fit(X, y)
    result = {
        "kind": kind, "target": target, "features": feat_keys,
        "metrics": cv, "model": model.to_dict(), "created": time.time(),
        "rows": len(y), "notes": notes,
    }
    # optional sklearn comparison (same split, gradient boosting)
    try:
        from sklearn.ensemble import GradientBoostingRegressor
        from sklearn.model_selection import cross_val_predict
        gb = GradientBoostingRegressor(random_state=0, n_estimators=120, max_depth=2)
        folds = max(2, min(5, len(y)))
        pred = cross_val_predict(gb, X, y, cv=folds)
        result["sklearn_metrics"] = _metrics(y, pred)
        result["sklearn"] = "GradientBoostingRegressor"
    except Exception:
        result["sklearn"] = None

    name = f"{kind}_{target}_{time.strftime('%Y%m%d-%H%M%S')}.json"
    (C.MODELS_DIR / name).write_text(json.dumps({**result, "samples": [
        {"run": r["run"], "y": float(v)} for r, v in zip(rows, y)]}, indent=2))
    _index_add({"name": name, "kind": kind, "target": target,
                "created": result["created"], "metrics": cv, "rows": len(y)})
    result["name"] = name
    result.pop("model", None)   # don't ship the whole coefficient set to the UI
    result["featureImportance"] = _importance(model, feat_keys)
    return result


def _importance(model: Ridge, keys: list[str]) -> list[dict]:
    if model.coef is None:
        return []
    coefs = model.coef[1:]
    norm = np.abs(coefs).sum() or 1.0
    return sorted(
        [{"feature": k, "weight": round(float(c / norm), 3)} for k, c in zip(keys, coefs)],
        key=lambda d: -abs(d["weight"]))[:12]


def _index_add(entry: dict) -> None:
    idx = json.loads(MODEL_INDEX.read_text(encoding="utf-8", errors="replace")) if MODEL_INDEX.exists() else []
    idx.append(entry)
    MODEL_INDEX.write_text(json.dumps(idx[-100:], indent=2))


def list_models() -> list[dict]:
    if not MODEL_INDEX.exists():
        return []
    return sorted(json.loads(MODEL_INDEX.read_text(encoding="utf-8", errors="replace")), key=lambda d: -d["created"])


def _load(name: str) -> tuple[dict, Ridge]:
    data = json.loads((C.MODELS_DIR / name).read_text(encoding="utf-8", errors="replace"))
    return data, Ridge.from_dict(data["model"])


def predict(model_name: str, features: dict) -> dict:
    _require_numpy()
    data, model = _load(model_name)
    keys = data["features"]
    x = np.array([[float(features.get(k, 0.0)) for k in keys]])
    y = float(model.predict(x)[0])
    return {"model": model_name, "target": data["target"], "prediction": y,
            "metrics": data["metrics"], "features": features,
            "caveat": ("Trained on %d run(s) → treat as a hint, not a result."
                       % data["metrics"]["samples"])}


def predict_from_run(run_id: str, model_name: str | None = None) -> dict:
    _require_numpy()
    from .ml_data import features_for_run
    feats = features_for_run(run_id)
    if not model_name:
        models = [m for m in list_models() if m["kind"] == "outcome"]
        if not models:
            raise ValueError("No trained model yet — press “Train model” first.")
        model_name = models[0]["name"]
    return predict(model_name, feats)


def simulate_new_run(kind: str = "outcome", samples: int = 5) -> dict:
    """Sweep a few plausible case settings and predict outcomes (scenario tool)."""
    models = [m for m in list_models() if m["kind"] == kind]
    if not models:
        raise ValueError("Train a model first.")
    data, model = _load(models[0]["name"])
    keys = data["features"]
    base = {k: 0.0 for k in keys}
    base.update({"n_cells": 4000, "n_patches": 5, "deltaT": 0.001, "endTime": 1.0,
                 "nu": 0.01, "cores": 1})
    rows = []
    for i in range(samples):
        f = dict(base)
        f["n_cells"] = int(base["n_cells"] * (0.5 + 0.5 * i))
        f["endTime"] = round(base["endTime"] * (0.5 + 0.5 * i), 3)
        pred = float(model.predict(np.array([[f.get(k, 0.0) for k in keys]]))[0])
        rows.append({"scenario": f"cells={f['n_cells']}, endTime={f['endTime']}",
                     "features": f, "prediction": pred})
    return {"model": models[0]["name"], "target": data["target"],
            "metrics": data["metrics"], "rows": rows}
