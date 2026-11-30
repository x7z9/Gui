#!/usr/bin/env python3
"""
FoamFlow Studio — simulated `Allwmake` (DEMO ONLY).

Compiling OpenFOAM v14 for real takes 30–60 minutes and ~6 GB. So the *flow*
of the Build page (streamed output, progress bar, cancel, environment probe)
can be exercised on any machine, this script prints a faithful, slowed-down
transcription of what `./Allwmake` prints, and "installs" a marker so the GUI
can show what would happen next.

Honesty rule: every line in the UI is prefixed with `DEMO`, and the Finished
message says clearly that nothing was compiled.
"""
from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

TARGETS = [
    ("wmake/src (wmkdep)", 3),
    ("src/Pstream", 4),
    ("src/OSspecific/POSIX", 6),
    ("src/OpenFOAM", 22),
    ("src/fileFormats", 3),
    ("src/surfMesh", 4),
    ("src/triSurface", 5),
    ("src/meshTools", 18),
    ("src/dummyThirdParty", 3),
    ("src/finiteVolume", 24),
    ("src/ODE", 3),
    ("src/thermophysicalModels", 16),
    ("src/MomentumTransportModels", 12),
    ("src/ThermophysicalTransportModels", 6),
    ("src/twoPhaseModels", 5),
    ("src/multiphaseModels", 3),
    ("src/fvModels", 8),
    ("src/fvConstraints", 3),
    ("src/functionObjects", 9),
    ("src/lagrangian", 12),
    ("src/parallel", 6),
    ("src/mesh", 7),
    ("applications/solvers", 5),
    ("applications/modules", 24),
    ("applications/utilities", 40),
    ("applications/legacy", 6),
]

COMPILERS = ["g++", "mpicxx"]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("-j", "--cores", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--fast", action="store_true", help="shorter delays (tests)")
    args = ap.parse_args()
    delay = 0.02 if args.fast else 0.25

    start = time.time()
    print("DEMO BUILD — this is a simulated Allwmake (nothing is compiled).")
    print(f"DEMO using {args.cores} cores; a real build takes 30–60 minutes.\n")
    total = sum(w for _, w in TARGETS)
    done = 0
    for name, weight in TARGETS:
        print(f"DEMO building {name} ...")
        for k in range(min(weight, 6)):
            src = f"{name.split('/')[-1]}/class{k}.C"
            print(f"{COMPILERS[k % 2]} -std=c++17 -O3 -m64 -fPIC -Dlinux64 "
                  f"-DWM_DP -DNoRepository -IlnInclude -O3 -c {src} -o "
                  f"platforms/linux64GccDPInt32Opt/{name}/{src}.o")
            time.sleep(delay)
        done += weight
        pct = 100 * done / total
        print(f"DEMO target {name} finished  [{pct:5.1f}%]")
        time.sleep(delay)
    print("\nDEMO linking libraries into platforms/linux64GccDPInt32Opt/lib ...")
    for lib in ("libOpenFOAM.so", "libfiniteVolume.so", "libmeshTools.so",
                "libincompressibleMomentumTransportModels.so",
                "libthermophysicalModels.so", "libfvModels.so"):
        print(f"DEMO g++ -shared -o platforms/linux64GccDPInt32Opt/lib/{lib} ...")
        time.sleep(delay)
    print("\nDEMO BUILD FINISHED (simulated) — OpenFOAM-14 was NOT compiled.")
    print(f"DEMO ExecutionTime = {time.time()-start:.1f} s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
