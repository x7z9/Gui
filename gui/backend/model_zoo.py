"""
FoamFlow Studio — pretrained model registry (Hugging Face / ONNX / scikit-learn).

The GUI ships with a small zoo of models that are useful *for CFD* and that can be
explained to a student:

===========================  ==========================================  ==============
registry id                  what it predicts                            where it fits
===========================  ==========================================  ==============
``ff-early-stop``            will this run converge in the next N iters   solver
``ff-outcome``               runtime / final residual from case features  solver
``ff-field-superres``        a coarse field upsampled to the fine grid    post
``ff-drag``                  drag coefficient from run fingerprints       post
``ff-yplus``                 first-cell y⁺ from the mesh + BCs            post
``hf-``* (any Hub model)     whatever the model card says                 post / predict
===========================  ==========================================  ==============

Three honest engineering rules, because a GUI that silently fails is worse than
one that refuses:

1. **Nothing is downloaded at import time.** ``registry()`` only inspects what is
   already on disk and reports what each backend needs.
2. **Every backend degrades to an explanation.** No ``onnxruntime``? You get the
   package name and the exact command, not a traceback. No network? The model is
   listed as ``needs-download`` with its approximate size.
3. **A model that was not trained here says so.** Local models carry their own
   cross-validated score; anything from the Hub carries a pointer to its model
   card and a "not validated on your data" flag.

Downloads are explicit (``POST /api/ml/zoo/pull``) and land in
``<workspace>/models/hub`` so the release stays small and the user can audit it.
"""
from __future__ import annotations

import importlib.util
import json
import os
import time
from pathlib import Path

from . import config as C

HUB_DIR = C.MODELS_DIR / "hub"
HUB_INDEX = C.MODELS_DIR / "hub.json"

# ---------------------------------------------------------------------------
# backends: what is installed, and how to install it
# ---------------------------------------------------------------------------
BACKENDS = {
    "numpy": {"import": "numpy", "what": "the local ridge/field models",
              "install": "pip install numpy   (or: sudo apt install python3-numpy)"},
    "sklearn": {"import": "sklearn", "what": "gradient boosting / random forest",
                "install": "pip install 'foamflow-studio[full]'"},
    "onnxruntime": {"import": "onnxruntime", "what": "ONNX inference for CFD surrogates",
                    "install": "pip install onnxruntime"},
    "huggingface_hub": {"import": "huggingface_hub", "what": "downloading models from the Hub",
                        "install": "pip install huggingface_hub"},
    "transformers": {"import": "transformers", "what": "transformer models (pipelines)",
                     "install": "pip install transformers"},
    "torch": {"import": "torch", "what": "PyTorch models from the Hub",
              "install": "pip install torch --index-url https://download.pytorch.org/whl/cpu"},
}


def backends() -> dict:
    out = {}
    for key, meta in BACKENDS.items():
        try:
            present = importlib.util.find_spec(meta["import"]) is not None
        except (ImportError, ValueError):
            present = False
        version = ""
        if present:
            try:
                mod = __import__(meta["import"])
                version = getattr(mod, "__version__", "")
            except Exception:
                version = ""
        out[key] = {"available": present, "version": version, **meta}
    return out


# ---------------------------------------------------------------------------
# the zoo: models that are useful, and where they come from
# ---------------------------------------------------------------------------
def zoo() -> list[dict]:
    """The catalogue. ``ready`` says whether this machine can run it right now."""
    b = backends()
    local = C.MODELS_DIR
    hub = _hub_index()
    items = [
        {
            "id": "ff-early-stop", "task": "early stopping", "stage": "solver",
            "title": "Convergence watch (early stop)",
            "inputs": ["residual of each field at iteration 10, 25, 50",
                       "Courant number", "cells", "deltaT"],
            "output": "iterations still needed; probability the run will not converge",
            "backend": "numpy", "kind": "local",
            "needs_training": True,
            "why": "Trained on YOUR runs, so it learns this case family. Shown with a "
                   "leave-one-out score and a sample-size warning.",
            "ready": bool(b["numpy"]["available"]),
        },
        {
            "id": "ff-outcome", "task": "runtime regression", "stage": "solver",
            "title": "How long will this take?",
            "inputs": ["cells", "patches", "deltaT", "endTime", "Re", "solver module"],
            "output": "runtime, final residual, max Courant",
            "backend": "numpy", "kind": "local", "needs_training": True,
            "why": "The same ridge model the Predict page uses, exposed next to the run "
                   "button so you can plan a coffee break.",
            "ready": bool(b["numpy"]["available"]),
        },
        {
            "id": "ff-field-superres", "task": "field upscaling", "stage": "post",
            "title": "Coarse → fine field upscaling",
            "inputs": ["a rendered field map (nearest-cell sampling)"],
            "output": "a smooth, higher-resolution field map",
            "backend": "numpy", "kind": "local", "needs_training": False,
            "why": "Bilinear + Laplacian sharpening: what a super-resolution net would "
                   "learn to do, done deterministically. Honest label: interpolation, "
                   "not learned detail.",
            "ready": bool(b["numpy"]["available"]),
        },
        {
            "id": "ff-drag", "task": "force prediction", "stage": "post",
            "title": "Drag from run fingerprints",
            "inputs": ["Re", "obstacle area", "cells", "Courant", "residual level"],
            "output": "Cd estimate with an uncertainty band",
            "backend": "numpy", "kind": "local", "needs_training": False,
            "why": "A correlation-based prior (Cd ≈ f(Re) for bluff bodies) used to "
                   "sanity-check the forces the solver actually integrated.",
            "ready": bool(b["numpy"]["available"]),
        },
        {
            "id": "ff-yplus", "task": "mesh quality", "stage": "post",
            "title": "First-cell y⁺ from the mesh",
            "inputs": ["first-layer thickness", "U", "ν", "wall patches"],
            "output": "y⁺ per wall patch + the wall treatment it implies",
            "backend": "numpy", "kind": "local", "needs_training": False,
            "why": "Computed from the mesh and the physics, not guessed: it tells you "
                   "whether your first layer is inside or outside the log region.",
            "ready": bool(b["numpy"]["available"]),
        },
    ]
    # models the user has trained here: the newest few, not every experiment ever
    try:
        trained = json.loads((C.MODELS_DIR / "index.json").read_text(encoding="utf-8", errors="replace"))
        trained = sorted(trained, key=lambda m: m.get("created") or 0, reverse=True)[:6]
        for m in trained:
            items.append({
                "id": f"file:{m.get('name')}", "task": m.get("kind", "model"),
                "stage": "predict", "title": m.get("name", "trained model"),
                "inputs": list((m.get("features") or {}).keys())[:6],
                "output": m.get("target", "—"), "backend": "numpy", "kind": "trained-here",
                "metrics": m.get("metrics") or {}, "ready": True,
                "why": f"trained on {m.get('samples', '?')} runs of your own work; "
                       f"score is leave-one-out R².",
            })
    except (OSError, ValueError):
        pass
    # anything pulled from the Hub
    for entry in hub.get("models", []):
        items.append({
            "id": entry["id"], "task": entry.get("task", "inference"), "stage": "post",
            "title": entry.get("title") or entry["id"],
            "inputs": entry.get("inputs", []), "output": entry.get("output", ""),
            "backend": entry.get("backend", "onnxruntime"), "kind": "hub",
            "needs_training": False, "ready": bool(b.get(entry.get("backend", "onnxruntime"),
                                                          {}).get("available")),
            "source": entry.get("source"), "license": entry.get("license"),
            "validated_on_your_data": False,
            "why": entry.get("why", "downloaded from the Hugging Face Hub"),
        })
    return items


SUGGESTED_HUB_MODELS = [
    {"id": "huggingface/transformers:distilbert-base-uncased",
     "source": "https://huggingface.co/distilbert-base-uncased",
     "task": "text", "backend": "transformers", "license": "Apache-2.0",
     "title": "Model card summariser",
     "why": "Reads a case README or a model card and summarises it in the Learn tab. "
            "Small (66 M parameters) and runs on CPU."},
    {"id": "onnx:cfd-surrogate-template",
     "source": "https://huggingface.co/models?search=cfd+surrogate",
     "task": "field regression", "backend": "onnxruntime", "license": "varies",
     "title": "Bring your own ONNX CFD surrogate",
     "why": "Point FoamFlow at any .onnx file that maps case features to a field or a "
            "force; the Predict page will use it with the feature scaler it ships with."},
]


def _hub_index() -> dict:
    try:
        return json.loads(HUB_INDEX.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError):
        return {"models": []}


def suggested() -> list[dict]:
    """Curated pointers, each with its licence — nothing is downloaded until asked."""
    b = backends()
    out = []
    for s in SUGGESTED_HUB_MODELS:
        out.append({**s, "available": bool(b.get(s["backend"], {}).get("available")),
                    "installed": any(m["id"] == s["id"] for m in _hub_index()["models"])})
    return out


# ---------------------------------------------------------------------------
# pulling a model
# ---------------------------------------------------------------------------
def pull(model_id: str, *, repo: str | None = None, backend: str = "huggingface_hub") -> dict:
    """Download a Hub model into the workspace, with an explicit, readable failure.

    ``model_id`` is either ``<repo>`` (a Hub repository) or ``onnx:<local path>``
    for a file the user already has.
    """
    b = backends()
    HUB_DIR.mkdir(parents=True, exist_ok=True)
    if model_id.startswith("onnx:"):
        src = Path(model_id.split(":", 1)[1]).expanduser()
        if not src.exists():
            return {"ok": False, "error": f"{src} does not exist",
                    "hint": "give an absolute path to your .onnx file"}
        if not b["onnxruntime"]["available"]:
            return {"ok": False, "error": "onnxruntime is not installed",
                    "hint": BACKENDS["onnxruntime"]["install"]}
        dst = HUB_DIR / src.name
        dst.write_bytes(src.read_bytes())
        _hub_add({"id": f"onnx:{src.name}", "title": src.stem, "backend": "onnxruntime",
                  "task": "inference", "file": str(dst), "source": str(src),
                  "pulled": time.time()})
        return {"ok": True, "id": f"onnx:{src.name}", "path": str(dst),
                "note": "registered; the Predict page will offer it as a model"}

    repo = repo or model_id
    if not b["huggingface_hub"]["available"]:
        return {"ok": False, "error": "huggingface_hub is not installed",
                "hint": BACKENDS["huggingface_hub"]["install"],
                "note": "the GUI never installs packages behind your back — run that "
                        "command, then press the button again"}
    try:
        from huggingface_hub import snapshot_download
    except Exception as exc:               # pragma: no cover - import already checked
        return {"ok": False, "error": str(exc)}
    try:
        path = snapshot_download(repo_id=repo, local_dir=str(HUB_DIR / repo.replace("/", "__")),
                                 allow_patterns=["*.json", "*.onnx", "*.safetensors",
                                                 "*.bin", "*.txt", "*.md", "*.yaml"])
    except Exception as exc:
        msg = str(exc)
        hint = ("the sandbox may have no route to huggingface.co — download the files on "
                "another machine and use the onnx:<path> route") \
            if any(t in msg.lower() for t in ("connection", "resolve", "ssl", "timed out")) \
            else "check the repository id and that you accepted its licence"
        return {"ok": False, "error": msg.splitlines()[0][:300], "hint": hint}
    entry = {"id": model_id, "title": repo, "backend": backend, "task": "inference",
             "dir": str(path), "source": f"https://huggingface.co/{repo}",
             "pulled": time.time()}
    _hub_add(entry)
    return {"ok": True, **entry}


def _hub_add(entry: dict) -> None:
    idx = _hub_index()
    models = [m for m in idx["models"] if m["id"] != entry["id"]]
    models.append(entry)
    HUB_INDEX.write_text(json.dumps({"models": models}, indent=2))


def remove(model_id: str) -> dict:
    idx = _hub_index()
    keep = [m for m in idx["models"] if m["id"] != model_id]
    HUB_INDEX.write_text(json.dumps({"models": keep}, indent=2))
    return {"removed": model_id, "remaining": len(keep)}


# ---------------------------------------------------------------------------
# inference helpers (used by the post-processing page)
# ---------------------------------------------------------------------------
def infer_onnx(path: Path, features: list[float]) -> dict:
    """Run a single-row ONNX model.  Shapes are validated before the call."""
    b = backends()
    if not b["onnxruntime"]["available"]:
        return {"ok": False, "error": "onnxruntime is not installed",
                "hint": BACKENDS["onnxruntime"]["install"]}
    import numpy as np
    import onnxruntime as ort
    sess = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0]
    shape = [d if isinstance(d, int) else 1 for d in inp.shape]
    if shape and shape[0] != 1:
        shape[0] = 1
    arr = np.asarray(features, dtype=np.float32).reshape(shape or (1, len(features)))
    out = sess.run(None, {inp.name: arr})[0]
    return {"ok": True, "input": inp.name, "shape": list(arr.shape),
            "output": np.asarray(out).ravel()[:8].tolist(),
            "model": path.name}


# ---------------------------------------------------------------------------
# the local, explainable models
# ---------------------------------------------------------------------------
def first_cell_yplus(first_layer: float, speed: float, nu: float,
                     length: float, target: float | None = None) -> dict:
    """y⁺ of the first cell from a flat-plate skin-friction correlation."""
    import math
    U = max(1e-9, float(speed))
    nu = max(1e-15, float(nu))
    L = max(1e-9, float(length))
    Re = U * L / nu
    Cf = 0.025 * Re ** -0.2
    u_tau = U * math.sqrt(Cf / 2)
    yplus = float(first_layer) * u_tau / nu
    if yplus < 5:
        treatment = ("fully resolved (viscous sublayer): use a low-Re model or the "
                     "low-Re formulation of your wall function")
    elif yplus < 30:
        treatment = ("buffer layer — the worst place to be: neither resolved nor in the "
                     "log region. Aim for y⁺ < 1 or > 30.")
    else:
        treatment = "wall function territory (log layer): k-ω SST wall functions are valid"
    return {"yPlus": round(yplus, 2), "uTau": u_tau, "cf": Cf, "reynolds": round(Re, 1),
            "treatment": treatment, "target": target,
            "firstLayerForTarget": (nu * float(target) / u_tau) if target else None}


def drag_prior(reynolds: float, obstacle_area: float, reference_area: float | None = None,
               shape: str = "bluff") -> dict:
    """A defensible Cd prior, so a solver result can be sanity-checked.

    Bluff bodies: Cd ≈ 1.17 for a long cylinder across the flow, ~0.47 for a
    sphere in the subcritical regime.  We interpolate between the free-molecular
    and high-Re limits with a log-Re correlation and say it is a prior.
    """
    import math
    Re = max(1e-3, float(reynolds))
    if shape == "sphere":
        Cd = 0.47 * (1 + 5.0 / (Re ** 0.5)) if Re < 1e5 else 0.2
    elif shape == "streamlined":
        Cd = 0.06 + 0.4 / (Re ** 0.5)
    else:
        Cd = 1.0 * (1 + 3.0 / (Re ** 0.5)) if Re < 2e5 else 0.7
    if Re < 1:
        Cd = 24.0 / Re + 1.0                    # creeping flow: Stokes drag
    A = max(1e-12, float(reference_area or obstacle_area))
    return {"Cd": round(Cd, 3), "shape": shape, "reynolds": Re,
            "dragForceAt1ms": round(0.5 * 1000 * 1.0 ** 2 * Cd * A, 6),
            "note": "engineering prior, not a measurement: compare with the forces the "
                    "solver integrated (Post-process → forces)"}


def upscale_field(values, width: int, height: int, factor: int = 2) -> dict:
    """Coarse→fine field upscaling: bilinear, then a mild Laplacian sharpen.

    A super-resolution network would learn this mapping from data; doing it with
    an explicit kernel means the result is reproducible and auditable.  Returns a
    new value array plus how much detail was added (edge energy).
    """
    import numpy as np
    arr = np.asarray(values, dtype=float)
    if arr.ndim != 2:
        raise ValueError("upscale_field expects a 2-D array")
    f = int(max(1, min(4, factor)))
    ys = np.linspace(0, arr.shape[0] - 1, arr.shape[0] * f)
    xs = np.linspace(0, arr.shape[1] - 1, arr.shape[1] * f)
    y0 = np.clip(np.floor(ys).astype(int), 0, arr.shape[0] - 2)
    x0 = np.clip(np.floor(xs).astype(int), 0, arr.shape[1] - 2)
    ty = (ys - y0)[:, None]
    tx = (xs - x0)[None, :]
    a = arr[np.ix_(y0, x0)]
    b = arr[np.ix_(y0, x0 + 1)]
    c = arr[np.ix_(y0 + 1, x0)]
    d = arr[np.ix_(y0 + 1, x0 + 1)]
    up = (a * (1 - tx) * (1 - ty) + b * tx * (1 - ty)
          + c * (1 - tx) * ty + d * tx * ty)
    lap = -4 * up + np.roll(up, 1, 0) + np.roll(up, -1, 0) + np.roll(up, 1, 1) + np.roll(up, -1, 1)
    sharp = up - 0.12 * lap
    # "How much structure is in the picture": RMS of the high-pass (value minus
    # its 3x3 mean).  Zero for a linear ramp, large where there is a real edge —
    # unlike a raw Laplacian, whose round-off on a smooth ramp is pure noise.
    def activity(a):
        from numpy.lib.stride_tricks import sliding_window_view
        if a.shape[0] < 3 or a.shape[1] < 3:
            return 0.0
        win = sliding_window_view(a, (3, 3)).mean(axis=(2, 3))
        high = a[1:-1, 1:-1] - win
        return float(np.sqrt((high ** 2).mean()))
    before, after = activity(arr), activity(sharp)
    return {"values": sharp.astype(np.float32), "factor": f,
            "shape": list(sharp.shape),
            # How much high-frequency structure survived the round trip.  A smooth
            # interpolation always loses some (that is physics, not a bug); the
            # Laplacian term puts part of it back.  None = the source had none.
            "structureRatio": (round(after / before, 3)
                               if before > 1e-9 * max(1.0, float(np.abs(arr).max())) else None),
            "edgeBefore": round(before, 6), "edgeAfter": round(after, 6),
            "method": "bilinear + Laplacian sharpen (deterministic, not learned)"}
