#!/usr/bin/env python3
"""
Post-process one OpenFOAM run from the command line.

    python gui/automation/postprocess.py --case cavity --job <run-id> --all
    python gui/automation/postprocess.py --case cavity residuals
    python gui/automation/postprocess.py --case damBreak field --field U --component mag --time 2
    python gui/automation/postprocess.py --case cavity dataset
    python gui/automation/postprocess.py --case cavity report

Writes PNGs / CSVs / an HTML report into gui/workspace/reports and prints the
paths. Works without the server running — it is just Python over the case on
disk, which is exactly what the GUI calls.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from gui.backend import post, config as C  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--case", required=True)
    ap.add_argument("--job", default=None, help="run id (for the live/metrics residuals)")
    # the sub-command is optional so that `--all` can drive everything
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("residuals")
    p = sub.add_parser("field")
    p.add_argument("--field", default="U")
    p.add_argument("--component", default="mag", choices=["x", "y", "z", "mag", "scalar"])
    p.add_argument("--time", type=float, default=None)
    sub.add_parser("forces")
    sub.add_parser("dataset")
    sub.add_parser("report")
    p = sub.add_parser("timeline")
    p.add_argument("--field", default="U")
    p.add_argument("--component", default="mag")
    ap.add_argument("--all", action="store_true")
    args = ap.parse_args()
    if not args.cmd and not args.all:
        ap.error("choose a step (residuals, field, forces, dataset, report, timeline) or --all")
    # defaults for the flags that only exist under a sub-command
    for attr, default in (("field", "U"), ("component", "mag"), ("time", None)):
        if not hasattr(args, attr):
            setattr(args, attr, default)

    out = {}
    try:
        if args.cmd == "residuals" or args.all:
            out["residuals"] = {"image": post.plot_residuals(args.job)["image"]} if args.job else \
                {"series": {k: len(v) for k, v in post.residual_series(C.CASES_DIR / args.case).items()}}
        if args.cmd == "field" or args.all:
            f = post.plot_field(args.case, args.field, args.component, args.time)
            out["field"] = f
        if args.cmd == "forces" or args.all:
            f = post.forces(args.case)
            out["forces"] = {k: v for k, v in f.items() if k != "imageBase64"}
        if args.cmd == "dataset" or args.all:
            out["dataset"] = post.build_dataset(args.case)
        if args.cmd == "report" or args.all:
            out["report"] = post.html_report(args.case, args.job)
        if args.cmd == "timeline":
            out["timeline"] = {"frames": len(post.timeline(args.case, args.field, args.component)["frames"])}
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps({k: (v if not isinstance(v, dict) else
                          {kk: vv for kk, vv in v.items() if kk != "preview"})
                      for k, v in out.items()}, indent=2, default=str))
    return 0


if __name__ == "__main__":
    sys.exit(main())
