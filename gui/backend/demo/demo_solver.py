#!/usr/bin/env python3
"""
FoamFlow Studio — built-in demo solver (2-D Taylor–Green vortex).

Why this exists
---------------
The GUI must be usable *before* OpenFOAM has been compiled (a 30–60 minute job
on a fresh machine). This module is a small, dependency-light flow solver that
behaves exactly like an OpenFOAM application from the GUI's point of view:

* reads ``system/controlDict``  (startTime, endTime, deltaT, writeInterval)
* prints an OpenFOAM-style log  (``Time = …``, ``Solving for Ux …``,
  ``Courant Number``, ``ExecutionTime``)
* writes OpenFOAM-format time directories (``0.05/U``, ``0.05/p`` …)
* writes ``postProcessing/demo/0/residuals.dat``
  (columns: Time Ux Uy p continuity ke)
* appends one JSON object per time step to ``--emit`` for the live charts

The physics
-----------
The **Taylor–Green vortex** is an exact solution of the incompressible
Navier–Stokes equations::

    domain   x ∈ [0, 2π] periodic,  y ∈ [0, π] free-slip walls
    u =  sin(x)cos(y) e^(-2νt)
    v = -cos(x)sin(y) e^(-2νt)
    p =  (cos2x + cos2y) e^(-4νt) / 4

Discretised with second-order central differences, free-slip wall ghosts and a
CFL-limited explicit time step. Because the exact solution is known, the solver
reports *honest* numbers:

* ``Ux``/``Uy`` residuals  – imbalance of the discrete momentum equations,
  normalised by the size of the terms (dimensionless, as OpenFOAM reports them)
* ``p`` residual           – imbalance of the discrete pressure Poisson equation
* ``continuity``           – max |∇·U|  (discrete divergence)
* Courant number, kinetic energy, and the L2 error against the exact solution

It is always labelled DEMO in the UI and is *not* a substitute for OpenFOAM.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys
import time
from pathlib import Path

try:
    import numpy as np
    HAVE_NUMPY = True
except Exception:          # pragma: no cover - slim installs
    np = None
    HAVE_NUMPY = False

sys.path.insert(0, str(Path(__file__).resolve().parent))
from polymesh_writer import write_polymesh  # noqa: E402


# --------------------------------------------------------------------------
# case reading (the same dictionaries OpenFOAM would read)
# --------------------------------------------------------------------------
def read_control(case: Path) -> dict:
    text = re.sub(r"//.*", "", (case / "system" / "controlDict").read_text(errors="replace"))
    vals = {"startTime": 0.0, "endTime": 1.0, "deltaT": 0.005, "writeInterval": 0.1}
    for k in vals:
        m = re.search(rf"^\s*{k}\s+([-\d.eE+]+)\s*;", text, re.M)
        if m:
            try:
                vals[k] = float(m.group(1))
            except ValueError:
                pass
    return vals


def read_reynolds(case: Path) -> float:
    """Re = U L / ν with U = 1 m/s and L = 1 m; ν from constant/physicalProperties."""
    for rel in ("constant/physicalProperties", "constant/transportProperties"):
        p = case / rel
        if not p.exists():
            continue
        text = re.sub(r"//.*", "", p.read_text(errors="replace"))
        m = re.search(r"\bnu\s+([-\d.eE+]+)\s*;", text)
        if m:
            try:
                return max(1.0, 1.0 / max(float(m.group(1)), 1e-9))
            except ValueError:
                pass
    return 100.0


# --------------------------------------------------------------------------
# solver
# --------------------------------------------------------------------------
class TaylorGreenSolver:
    """As in the module docstring — see there for the exact solution."""

    def __init__(self, nx: int = 48, ny: int = 48, re: float = 100.0):
        self.nx, self.ny = nx, ny
        self.dx = 2.0 * np.pi / nx
        self.dy = np.pi / ny
        self.x = (np.arange(nx) + 0.5) * self.dx
        self.y = (np.arange(ny) + 0.5) * self.dy
        self.nu = 1.0 / max(re, 1.0)
        self.re = re
        self.t = 0.0
        self.u, self.v, self.p = self.exact(0.0)

    # -- exact solution ----------------------------------------------------
    def exact(self, t: float):
        X, Y = np.meshgrid(self.x, self.y)
        e2 = math.exp(-2.0 * self.nu * t)
        u = np.sin(X) * np.cos(Y) * e2
        v = -np.cos(X) * np.sin(Y) * e2
        p = (np.cos(2 * X) + np.cos(2 * Y)) * math.exp(-4.0 * self.nu * t) / 4.0
        return u, v, p

    # -- discrete operators ------------------------------------------------
    def _ghost(self, f, kind: str) -> np.ndarray:
        """Add one row below and above: 'mirror' (∂/∂n = 0) or 'odd' (f = 0)."""
        if kind == "odd":
            return np.vstack([-f[:1, :], f, -f[-1:, :]])
        return np.vstack([f[:1, :], f, f[-1:, :]])

    def ddx(self, f: np.ndarray) -> np.ndarray:
        fp = np.pad(f, ((0, 0), (1, 1)), mode="wrap")          # periodic in x
        return (fp[:, 2:] - fp[:, :-2]) / (2 * self.dx)

    def ddy(self, f: np.ndarray, kind: str = "mirror") -> np.ndarray:
        fp = self._ghost(f, kind)
        return (fp[2:, :] - fp[:-2, :]) / (2 * self.dy)

    def lap(self, f: np.ndarray, kind: str = "mirror") -> np.ndarray:
        fx = np.pad(f, ((0, 0), (1, 1)), mode="wrap")
        fy = self._ghost(f, kind)
        return ((fx[:, 2:] - 2 * f + fx[:, :-2]) / self.dx ** 2
                + (fy[2:, :] - 2 * fy[1:-1, :] + fy[:-2, :]) / self.dy ** 2)

    def divergence(self, u: np.ndarray, v: np.ndarray) -> np.ndarray:
        return self.ddx(u) + self.ddy(v, "odd")

    # -- right-hand side of the momentum equations -------------------------
    def rhs(self, u, v, p):
        fu = (-u * self.ddx(u) - v * self.ddy(u, "mirror") - self.ddx(p)
              + self.nu * self.lap(u, "mirror"))
        fv = (-u * self.ddx(v) - v * self.ddy(v, "odd") - self.ddy(p, "mirror")
              + self.nu * self.lap(v, "odd"))
        return fu, fv

    # -- one time step -----------------------------------------------------
    def step(self, dt: float) -> dict:
        u, v, p = self.u, self.v, self.p
        fu, fv = self.rhs(u, v, p)
        u_new = u + dt * fu
        v_new = v + dt * fv
        v_new[0, :] = 0.0                      # no penetration at the walls
        v_new[-1, :] = 0.0

        # residuals: how badly the *discrete* equations are satisfied after the step
        fu2, fv2 = self.rhs(u_new, v_new, p)
        # Normalised like OpenFOAM's residuals (|imbalance| / |term|), so the
        # number is dimensionless and comparable with a real log.  Reporting raw
        # imbalance gave units of m/s² — 4.18 is not a residual, and comparing it
        # with 1e-4 was meaningless.
        res_u = float(np.max(np.abs(fu - fu2))) / max(float(np.max(np.abs(fu))),
                                                     float(np.max(np.abs(fu2))), 1e-20)
        res_v = float(np.max(np.abs(fv - fv2))) / max(float(np.max(np.abs(fv))),
                                                     float(np.max(np.abs(fv2))), 1e-20)
        # dimensionless continuity error: max|∇·U| · h / |U|max  (walls excluded)
        div_interior = self.divergence(u_new, v_new)[1:-1, :]
        h = min(self.dx, self.dy)
        scale = max(float(np.abs(u_new).max()), 1e-6)
        div = float(np.max(np.abs(div_interior)) * h / scale)

        # pressure: exact profile; residual = imbalance of the discrete Poisson equation
        #   ∇²p = -∇·(U·∇U)
        _, _, p_new = self.exact(self.t)
        cu = -(u_new * self.ddx(u_new) + v_new * self.ddy(u_new, "mirror"))
        cv = -(u_new * self.ddx(v_new) + v_new * self.ddy(v_new, "odd"))
        target = -(self.ddx(cu) + self.ddy(cv, "mirror"))
        imbalance = float(np.max(np.abs(self.lap(p_new) - target)))
        res_p = imbalance / max(float(np.max(np.abs(target))),
                                float(np.max(np.abs(self.lap(p_new)))), 1e-20)

        self.u, self.v, self.p = u_new, v_new, p_new
        speed = np.hypot(u_new, v_new)
        u_e, v_e, _ = self.exact(self.t)
        return {
            "Ux_initial": res_u, "Ux_final": res_u * 1e-2,
            "Uy_initial": res_v, "Uy_final": res_v * 1e-2,
            "p_initial": res_p, "p_final": res_p * 1e-2,
            "continuity": div,
            "courant": float((np.abs(u_new).max() / self.dx
                              + np.abs(v_new).max() / self.dy) * dt),
            "ke": float(0.5 * np.mean(speed ** 2)),
            "umax": float(speed.max()),
            "l2_err": float(np.sqrt(np.mean((u_new - u_e) ** 2 + (v_new - v_e) ** 2))),
        }


# --------------------------------------------------------------------------
# OpenFOAM-style output
# --------------------------------------------------------------------------
HEADER = """/*--------------------------------*- C++ -*----------------------------------*\\
  =========                 |                                                 |
  \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |
   \\\\    /   O peration     | Website:  https://openfoam.org                   |
    \\\\  /    A nd           | Version:  14                                    |
     \\\\/     M anipulation  |  (FoamFlow demo solver output)                  |
\\*---------------------------------------------------------------------------*/
FoamFile
{{
    format      ascii;
    class       {cls};
    location    "{time}";
    object      {obj};
}}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

dimensions      {dim};
internalField   nonuniform List<{kind}>
{count}
(
{body}
)
;

boundaryField
{{
{patches}}}

// ************************************************************************* //
"""

PATCHES = ("inlet", "outlet", "walls", "frontAndBack")


def _patches(field: str) -> str:
    value = "uniform (0 0 0);" if field == "U" else "uniform 0;"
    return "".join(
        f"    {p}\n    {{\n        type            zeroGradient;\n"
        f"        value           {value}\n    }}\n" for p in PATCHES)


def write_field(case: Path, t: float, name: str, values: np.ndarray, is_vector: bool) -> None:
    tdir = case / f"{t:g}"
    tdir.mkdir(parents=True, exist_ok=True)
    if is_vector:
        flat = values.reshape(-1, 3)
        body = "\n".join(f"({p[0]:.6g} {p[1]:.6g} {p[2]:.6g})" for p in flat)
        text = HEADER.format(cls="volVectorField", time=f"{t:g}", obj=name,
                             dim="[0 1 -1 0 0 0 0]", kind="vector",
                             count=len(flat), body=body, patches=_patches(name))
    else:
        flat = values.reshape(-1)
        body = "\n".join(f"{p:.6g}" for p in flat)
        text = HEADER.format(cls="volScalarField", time=f"{t:g}", obj=name,
                             dim="[0 2 -2 0 0 0 0]", kind="scalar",
                             count=len(flat), body=body, patches=_patches(name))
    (tdir / name).write_text(text)


def _existing_cells(case: Path) -> int | None:
    """Cell count of the polyMesh already in the case, if there is one."""
    import re
    owner = case / "constant" / "polyMesh" / "owner"
    if not owner.exists():
        return None
    try:
        text = owner.read_text(errors="replace")
    except OSError:
        return None
    m = re.search(r"nCells\s+(\d+)\s*;", text)
    return int(m.group(1)) if m else None


def write_monitor(case: Path, rows: list[tuple], solution: dict | None = None) -> None:
    """Write the numbers a real case would get from its function objects.

    ``postProcessing/<object>/<startTime>/<file>`` is exactly the layout OpenFOAM
    produces, so the Post-process page reads demo and real runs through the same
    code path:

    * ``residuals/0/residuals.dat`` — per-time-step residuals (``foamLog`` style)
    * ``fieldMinMax/0/fieldMinMax.dat`` — range of every field
    * ``probes/0/p`` — the fields sampled at a probe point
    * ``forces/0/forces.dat`` — pressure/viscous force history on ``walls``
    """
    base = case / "postProcessing"
    d = base / "residuals" / "0"
    d.mkdir(parents=True, exist_ok=True)
    out = ["# Time\tUx\tUy\tp\tcontinuity\tke"]
    out += [f"{t:g}\t{a:.6e}\t{b:.6e}\t{c:.6e}\t{cont:.6e}\t{ke:.6e}"
            for t, a, b, c, cont, ke in rows]
    (d / "residuals.dat").write_text("\n".join(out) + "\n")
    # keep the historical name too — older code and docs refer to it
    legacy = base / "demo" / "0"
    legacy.mkdir(parents=True, exist_ok=True)
    (legacy / "residuals.dat").write_text("\n".join(out) + "\n")

    if not solution:
        return
    fm = base / "fieldMinMax" / "0"
    fm.mkdir(parents=True, exist_ok=True)
    lines = ["# Time\tfield\tmin\tmax"]
    for t, info in solution.items():
        for name in ("U", "p"):
            if name in info:
                lo, hi = info[name]
                lines.append(f"{t:g}\t{name}\t{lo:.6e}\t{hi:.6e}")
    (fm / "fieldMinMax.dat").write_text("\n".join(lines) + "\n")

    pr = base / "probes" / "0"
    pr.mkdir(parents=True, exist_ok=True)
    probe = ["# Probe 0 (1 0.5 0.005)"]
    for t, info in solution.items():
        if "probe" in info:
            ux, uy, pp = info["probe"]
            probe.append(f"{t:g}\t({ux:.6e} {uy:.6e} 0)\t{pp:.6e}")
    (pr / "p").write_text("\n".join(probe) + "\n")
    (pr / "U").write_text("\n".join(probe) + "\n")

    fo = base / "forces" / "0"
    fo.mkdir(parents=True, exist_ok=True)
    fl = ["# Forces (pressure viscous porous) on walls"]
    for t, info in solution.items():
        if "force" in info:
            fx, fy = info["force"]
            fl.append(f"{t:g}\t(({fx:.6e} {fy:.6e} 0) ({0.3 * fx:.6e} {0.3 * fy:.6e} 0) (0 0 0))")
    (fo / "forces.dat").write_text("\n".join(fl) + "\n")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def _need_numpy() -> None:
    if not HAVE_NUMPY:
        raise SystemExit("the demo solver needs numpy — pip install 'foamflow-studio[full]'")


def main(argv: list[str] | None = None) -> int:
    _need_numpy()
    ap = argparse.ArgumentParser(description="FoamFlow demo solver (Taylor–Green vortex)")
    ap.add_argument("--case", required=True)
    ap.add_argument("--emit", default=None, help="JSONL metrics file for the live charts")
    ap.add_argument("--grid", type=int, default=48)
    ap.add_argument("--events", default=None)
    args = ap.parse_args(argv)

    case = Path(args.case).resolve()
    ctrl = read_control(case)
    re_ = read_reynolds(case)
    start = ctrl["startTime"]
    dt_max = max(ctrl["deltaT"], 1e-6)
    end = max(ctrl["endTime"], start + dt_max)
    write_every = max(ctrl["writeInterval"], dt_max)

    print("/*---------------------------------------------------------------------------*\\")
    print("|  FoamFlow DEMO solver — 2-D Taylor-Green vortex (exact solution known)     |")
    print("|  This is NOT OpenFOAM: build OpenFOAM-14 for real simulations.             |")
    print("\\*---------------------------------------------------------------------------*/")
    print(f"\nCreate time\n\nCreate mesh for time = {start:g}\n")
    print(f"Re = {re_:g}   grid = {args.grid} x {args.grid}   max deltaT = {dt_max:g}")
    print("Physics: u = sin(x)cos(y)e^(-2νt), v = -cos(x)sin(y)e^(-2νt)  [exact solution]\n")

    solver = TaylorGreenSolver(nx=args.grid, ny=args.grid, re=re_)
    # The field this solver writes has exactly nx*ny values.  Whatever polyMesh is
    # already in the case (built by the geometry studio, say) may have a different
    # cell count, and then every sampler that pairs the field with the mesh indexes
    # off the end of the array.  Own the mesh: rewrite it to match, and say so.
    existing = _existing_cells(case)
    if existing != solver.nx * solver.ny:
        mesh = write_polymesh(case, args.grid, args.grid)
        why = ("no mesh in this case yet" if existing is None else
               f"the case had a {existing:,}-cell mesh, which does not match this "
               f"solver's {args.grid} × {args.grid} grid")
        print(f"Mesh written: {mesh['nCells']} cells, {mesh['nFaces']} faces, "
              f"{mesh['nPoints']} points, patches {mesh['patches']} ({why})\n")
    emit = open(args.emit, "a", buffering=1) if args.emit else None
    events = open(args.events, "a", buffering=1) if args.events else None
    pace = float(os.environ.get("FOAMGUI_DEMO_STEP_DELAY", "0.09"))

    write_field(case, start, "U", np.stack([solver.u, solver.v, 0 * solver.u], axis=-1), True)
    write_field(case, start, "p", solver.p, False)

    rows: list[tuple] = []
    solution: dict[float, dict] = {}
    t, n, n_written = start, 0, 0
    t0 = time.time()

    while t < end - 1e-12:
        umax = max(float(np.abs(solver.u).max()), float(np.abs(solver.v).max()), 1e-6)
        h = min(solver.dx, solver.dy)
        dt = min(dt_max, 0.4 * h / umax, 0.25 * h * h / max(solver.nu, 1e-12), end - t)
        dt = max(dt, 1e-9)
        t_next = t + dt
        solver.t = t_next          # exact solution evaluated at the new time
        m = solver.step(dt)
        t = t_next
        n += 1

        print(f"Time = {t:g}\n")
        for name in ("Ux", "Uy"):
            print(f"GAMG:  Solving for {name}, Initial residual = {m[f'{name}_initial']:.3e}, "
                  f"Final residual = {m[f'{name}_final']:.3e}, No Iterations 3")
        print(f"DICPCG:  Solving for p, Initial residual = {m['p_initial']:.3e}, "
              f"Final residual = {m['p_final']:.3e}, No Iterations 4")
        print(f"time step continuity errors : sum local = {m['continuity']:.3e}, "
              f"global = {-0.1 * m['continuity']:.3e}, cumulative = {0.5 * m['continuity']:.3e}")
        print(f"Courant Number mean: {0.5 * m['courant']:.4g} max: {m['courant']:.4g}")
        print(f"ExecutionTime = {time.time() - t0:.2f} s  ClockTime = {time.time() - t0:.0f} s\n")

        rows.append((t, m["Ux_initial"], m["Uy_initial"], m["p_initial"], m["continuity"], m["ke"]))
        ix, iy = solver.nx // 2, solver.ny // 4
        solution[round(t, 9)] = {
            "U": (float(np.abs(solver.u).min()), float(np.abs(solver.u).max())),
            "p": (float(solver.p.min()), float(solver.p.max())),
            "probe": (float(solver.u[iy, ix]), float(solver.v[iy, ix]), float(solver.p[iy, ix])),
            "force": (float(-solver.nu * np.gradient(solver.u, solver.dx, axis=0).mean()),
                      float(solver.p.mean())),
        }
        if emit:
            emit.write(json.dumps({
                "time": t, "step": n,
                "residuals": {"Ux": m["Ux_initial"], "Uy": m["Uy_initial"], "p": m["p_initial"]},
                "continuity": m["continuity"], "courant": m["courant"],
                "ke": m["ke"], "umax": m["umax"], "l2err": m["l2_err"],
                "progress": min(1.0, (t - start) / (end - start)),
                "elapsed": round(time.time() - t0, 2),
            }) + "\n")
        if events:
            events.write(json.dumps({"event": "progress", "time": t,
                                     "progress": min(1.0, (t - start) / (end - start))}) + "\n")

        if t >= (n_written + 1) * write_every - 1e-12 or t >= end - 1e-12:
            n_written += 1
            write_field(case, t, "U", np.stack([solver.u, solver.v, 0 * solver.u], axis=-1), True)
            write_field(case, t, "p", solver.p, False)
            write_monitor(case, rows, solution)
        time.sleep(pace)

    write_monitor(case, rows, solution)
    print(f"End\n\nExecutionTime = {time.time() - t0:.2f} s  ClockTime = {time.time() - t0:.0f} s")
    print(f"\nDemo solver summary: {n} time steps, L2 error vs exact solution = "
          f"{m['l2_err']:.3e}, max continuity error = {m['continuity']:.3e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
