#!/usr/bin/env python3
"""
Parameter sweep — run the same case with several settings and collect one row
per run. This is how you generate a training set for the ML predictor.

    python gui/automation/sweep.py --tutorial incompressibleFluid/cavity \
        --vary deltaT=0.01,0.005,0.0025 --vary endTime=0.5,1.0 --cores 2

Each combination becomes a case + a run; after all runs finish a CSV is written
to gui/workspace/datasets/sweep_<timestamp>.csv with the swept settings and the
final residual / runtime of every run, ready for gui/backend/ml.py.
"""
from __future__ import annotations

import argparse
import itertools
import json
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from gui.backend import caseio, config as C, openfoam  # noqa: E402


def parse_vary(items: list[str]) -> dict[str, list[str]]:
    out = {}
    for spec in items:
        key, _, values = spec.partition("=")
        out[key.strip()] = [v.strip() for v in values.split(",") if v.strip()]
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tutorial", required=True)
    ap.add_argument("--vary", action="append", default=[], help="key=v1,v2 (controlDict key)")
    ap.add_argument("--cores", type=int, default=1)
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    vary = parse_vary(args.vary)
    keys = list(vary)
    combos = list(itertools.product(*(vary[k] for k in keys))) if keys else [()]
    stamp = time.strftime("%Y%m%d-%H%M%S")
    results = []
    env = openfoam.runtime_env()

    for i, combo in enumerate(combos):
        settings = dict(zip(keys, combo))
        name = f"sweep_{stamp}_{i:03d}"
        group, _, tutorial = args.tutorial.partition("/")
        src = C.TUTORIALS_SRC / group / tutorial
        dst = C.CASES_DIR / name
        caseio.copy_case(src, dst)
        for k, v in settings.items():
            caseio.apply_numeric_override(dst, k, float(v))
        script = "blockMesh > log.blockMesh 2>&1 && "
        if args.cores > 1:
            script += (f"decomposePar -force > log.decomposePar 2>&1 && "
                       f"mpirun --allow-run-as-root -np {args.cores} foamRun -parallel > log.foamRun 2>&1 && "
                       "reconstructPar > log.reconstructPar 2>&1")
        else:
            script += "foamRun > log.foamRun 2>&1"
        t0 = time.time()
        rc = subprocess.run(["bash", "-c", script], cwd=dst, env=env).returncode
        runtime = time.time() - t0
        table = {}
        try:
            from gui.backend.post import residual_series
            table = residual_series(dst)
        except Exception:
            pass
        last = {k: (v[-1] if v else None) for k, v in table.items()}
        results.append({"case": name, "settings": settings, "exit": rc,
                        "runtime_s": round(runtime, 1), "final_residuals": last})
        print(json.dumps(results[-1]))

    out = Path(args.out) if args.out else C.DATASETS_DIR / f"sweep_{stamp}.csv"
    if out.is_dir() or not out.suffix:
        out = out / f"sweep_{stamp}.csv"      # a directory means "put the CSV here"
    out.parent.mkdir(parents=True, exist_ok=True)
    if results:
        import csv
        fields = ["case", "exit", "runtime_s"] + keys + \
                 [f"res_{k}" for k in results[0]["final_residuals"]]
        with open(out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            for r in results:
                row = {"case": r["case"], "exit": r["exit"], "runtime_s": r["runtime_s"], **r["settings"]}
                row.update({f"res_{k}": v for k, v in r["final_residuals"].items()})
                w.writerow(row)
        print(f"\nwrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
