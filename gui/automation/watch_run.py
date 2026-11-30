#!/usr/bin/env python3
"""
Watch a running OpenFOAM job from any terminal (no GUI needed).

    python gui/automation/watch_run.py --log case/log.foamRun

Prints one line per time step: time, current Courant max and the last initial
residual of every solved field, plus a compact ASCII convergence bar.
"""
from __future__ import annotations

import argparse
import re
import sys
import time
from pathlib import Path

TIME_RX = re.compile(r"^\s*Time = ([-+\d.eE]+)")
RES_RX = re.compile(r"Solving for (\w+), Initial residual = ([-+\d.eE]+)")
CO_RX = re.compile(r"Courant Number mean: ([-+\d.eE]+) max: ([-+\d.eE]+)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--log", required=True)
    ap.add_argument("--interval", type=float, default=0.5)
    args = ap.parse_args()

    path = Path(args.log)
    print(f"watching {path} — Ctrl-C to stop\n")
    pos = 0
    state = {"time": None, "res": {}, "co": None}
    while True:
        if path.exists():
            with open(path, errors="replace") as fh:
                fh.seek(pos)
                for line in fh:
                    m = TIME_RX.match(line)
                    if m:
                        if state["res"]:
                            bar = " ".join(f"{k}:{v:.1e}" for k, v in state["res"].items())
                            print(f"t={state['time']:<10} Co={state['co']!s:<8} {bar}")
                        state = {"time": float(m.group(1)), "res": {}, "co": None}
                        continue
                    m = RES_RX.search(line)
                    if m:
                        state["res"][m.group(1)] = float(m.group(2))
                        continue
                    m = CO_RX.search(line)
                    if m:
                        state["co"] = m.group(2)
                pos = fh.tell()
        time.sleep(args.interval)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\nstopped")
