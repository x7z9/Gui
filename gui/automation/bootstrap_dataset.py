#!/usr/bin/env python3
"""
Generate a small, honest training set for the prediction page.

    python gui/automation/bootstrap_dataset.py --runs 6

Creates ``--runs`` copies of the preview case (channel/Taylor–Green layout) with
different viscosities, time steps and end times, runs the **demo solver** on
each, and leaves the runs in ``gui/workspace/runs`` so that:

* the ML page has real data to train on,
* the run history shows what a sweep looks like,
* nothing is disguised as OpenFOAM — every run's title starts with ``DEMO``.

Why this is legitimate: the models learn the relationship "early residuals /
case settings → final outcome" from *runs*, not from synthetic numbers. The
demo solver is a real numerical solver with a known exact solution, so the
targets it produces are meaningful numbers for demonstration purposes.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from gui.backend import caseio, config as C  # noqa: E402

VARIANTS = [
    # (name, nu, deltaT, endTime)
    ("demoFastRe200", 0.005, 0.004, 0.6),
    ("demoRe100Short", 0.010, 0.006, 0.4),
    ("demoRe50Long", 0.020, 0.010, 0.8),
    ("demoRe100Fine", 0.010, 0.002, 0.3),
    ("demoRe25Steady", 0.040, 0.020, 0.5),
    ("demoRe200Long", 0.005, 0.0025, 1.0),
]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--base", default="demoTG")
    ap.add_argument("--grid", type=int, default=40)
    args = ap.parse_args()

    base = C.CASES_DIR / args.base
    if not (base / "system" / "controlDict").exists():
        print(f"base case {base} not found — creating a preview case first")
        (base / "0").mkdir(parents=True, exist_ok=True)
        (base / "constant").mkdir(parents=True, exist_ok=True)
        (base / "system").mkdir(parents=True, exist_ok=True)
        print("please create the case 'demoTG' from the Pre-processing page first", file=sys.stderr)
        return 2

    solver = C.DEMO_DIR / "demo_solver.py"
    made = []
    for i, (name, nu, dt, tend) in enumerate(VARIANTS[: args.runs]):
        case = C.CASES_DIR / name
        if case.exists():
            shutil.rmtree(case)
        shutil.copytree(base, case)
        caseio.clean_case(case)
        (case / "constant" / "physicalProperties").write_text(
            caseio.foam_file_header("dictionary", "constant", "physicalProperties")
            + f"\nviscosityModel  constant;\nnu              {nu:g};\n\n"
              "// ************************************************************************* //\n")
        ctrl = case / "system" / "controlDict"
        text = ctrl.read_text()
        text = caseio.set_entry(text, "deltaT", f"{dt:g}")
        text = caseio.set_entry(text, "endTime", f"{tend:g}")
        text = caseio.set_entry(text, "writeInterval", f"{max(dt, tend / 8):g}")
        ctrl.write_text(text)

        run_id = time.strftime("%Y%m%d-%H%M%S-") + f"boot{i}"
        run_dir = C.RUNS_DIR / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        log = open(run_dir / "log.txt", "w")
        started = time.time()
        proc = subprocess.Popen([sys.executable, str(solver), "--case", str(case),
                                 "--emit", str(run_dir / "metrics.jsonl")],
                                stdout=log, stderr=subprocess.STDOUT, text=True,
                                env={"PATH": "/usr/bin:/bin", "FOAMGUI_DEMO_STEP_DELAY": "0"})
        print(f"[{i + 1}/{args.runs}] {name}: Re={1 / nu:.0f} deltaT={dt:g} endTime={tend:g} …",
              flush=True)
        code = proc.wait()
        log.close()
        (run_dir / "job.json").write_text(json.dumps({
            "id": run_id, "kind": "solve", "title": f"DEMO sweep · {name}",
            "status": "done" if code == 0 else "failed", "exitCode": code,
            "cwd": str(case), "case": str(case), "created": started,
            "started": started, "ended": time.time(), "duration": round(time.time() - started, 1),
            "progress": 1.0 if code == 0 else 0.0,
            "meta": {"mode": "demo", "case": name, "cores": 1, "bootstrap": True},
            "cmd": ["python3", str(solver)], "error": None,
        }, indent=2))
        made.append({"run": run_id, "case": name, "exit": code})
        print(f"    → {'ok' if code == 0 else 'failed'}  ({time.time() - started:.1f} s)")

    print("\nDone. Runs created:")
    for m in made:
        print(f"  {m['run']}  {m['case']}  exit={m['exit']}")
    print("\nNext: Predict page → Train model.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
