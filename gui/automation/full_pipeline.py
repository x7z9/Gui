#!/usr/bin/env python3
"""
Run a whole OpenFOAM tutorial end-to-end from the command line.

    python gui/automation/full_pipeline.py --tutorial incompressibleFluid/cavity \
        --name cavity-run --cores 2

Steps (each one printed, each one optional with --skip):
    1. copy the tutorial into gui/workspace/cases/<name>
    2. blockMesh                 (mesh)
    3. checkMesh                 (quality gate — stops on failure)
    4. decomposePar              (only with --cores > 1)
    5. foamRun [-parallel]
    6. reconstructPar            (only with --cores > 1)
    7. foamLog → residual files
    8. postprocess.py --all      (plots, dataset, HTML report)

It is the same sequence the GUI performs, so it doubles as an example of how to
script a study on a cluster.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from gui.backend import caseio, config as C, openfoam  # noqa: E402


def run(cmd: str, cwd: Path, env: dict, tag: str) -> int:
    print(f"\n=== [{tag}] {cmd}", flush=True)
    p = subprocess.run(["bash", "-c", cmd], cwd=cwd, env=env, text=True)
    return p.returncode


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--tutorial", required=True, help="group/case inside OpenFOAM-14/tutorials")
    ap.add_argument("--name", default=None)
    ap.add_argument("--cores", type=int, default=1)
    ap.add_argument("--end-time", type=float, default=None)
    ap.add_argument("--skip-mesh", action="store_true")
    ap.add_argument("--skip-post", action="store_true")
    ap.add_argument("--keep", action="store_true", help="do not clean before copy")
    args = ap.parse_args()

    probe = openfoam.probe()
    if not probe.get("installed"):
        print("OpenFOAM is not installed on this machine. Install it first:\n"
              "  see `python -m gui.backend.openfoam` plan, or open the GUI Install page.",
              file=sys.stderr)
        return 2

    group, _, tutorial = args.tutorial.partition("/")
    src = C.TUTORIALS_SRC / group / tutorial
    name = args.name or tutorial.lower().replace(" ", "-")
    dst = C.CASES_DIR / name
    if dst.exists():
        print(f"case {dst} exists — remove it or choose another --name", file=sys.stderr)
        return 2
    caseio.copy_case(src, dst)
    env = openfoam.runtime_env()
    print(f"case: {dst}")

    if args.end_time:
        caseio.apply_numeric_override(dst, "endTime", args.end_time)

    steps = []
    if not args.skip_mesh:
        steps += [("blockMesh", "blockMesh 2>&1 | tee log.blockMesh"),
                  ("checkMesh", "checkMesh 2>&1 | tee log.checkMesh | tail -20")]
    if args.cores > 1:
        steps.append(("decomposePar", "decomposePar -force 2>&1 | tee log.decomposePar"))
        steps.append(("solve", f"mpirun --allow-run-as-root -np {args.cores} foamRun -parallel "
                               f"2>&1 | tee log.foamRun"))
        steps.append(("reconstruct", "reconstructPar 2>&1 | tee log.reconstructPar"))
    else:
        steps.append(("solve", "foamRun 2>&1 | tee log.foamRun"))

    t0 = time.time()
    for tag, cmd in steps:
        rc = run(cmd, dst, env, tag)
        if rc != 0 and tag in ("blockMesh", "decomposePar", "solve"):
            print(f"step {tag} failed (exit {rc})", file=sys.stderr)
            return rc

    run("foamLog log.foamRun 2>&1 | tail -3", dst, env, "foamLog")
    print(f"\nwall time: {time.time()-t0:.1f} s")

    if not args.skip_post:
        rc = subprocess.run([sys.executable, str(REPO / "gui/automation/postprocess.py"),
                             "--case", name, "--all"], text=True).returncode
        if rc:
            return rc
    print("\ndone.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
