#!/usr/bin/env python3
"""Stand-in for OpenFOAM v14 binaries, so the *real* code paths can be tested.

This sandbox cannot compile OpenFOAM (2 cores, no cmake/flex/bison), so without
this helper the "OpenFOAM is installed" branch of the GUI — probe, parallel
decomposition, ``log.foamRun`` parsing, ``foamToVTK``, ``reconstructPar``,
``postProcessing`` readers — would never be executed here.

``--install`` creates a throw-away prefix (default ``/tmp/fake-of``) containing
``bin/foamRun``, ``blockMesh``, ``checkMesh``, ``decomposePar``, ``reconstructPar``,
``mpirun``, ``foamToVTK``, ``postProcess``, ``foamLog`` … Each is a small shell/python
script that prints realistic OpenFOAM output, writes ``0/``, ``0.04/``, ``0.1/``,
``0.2/`` time directories with ``U``/``p``, fills ``postProcessing/`` and emits
``Initial residual =`` lines.  It never writes to the real OpenFOAM tree.

    python3 gui/dev/fake_openfoam.py --install        # build the prefix
    python3 gui/dev/fake_openfoam.py --selftest       # install + exercise it
    python3 gui/dev/fake_openfoam.py --uninstall      # remove it

Then start a second server that thinks OpenFOAM is installed::

    FOAMGUI_OF_USER_DIR=/tmp/fake-of \\
    FOAMGUI_OF_BIN=/tmp/fake-of/platforms/linux64GccDPInt32Opt/bin \\
    FOAMGUI_WORKSPACE=/tmp/fake-of/workspace \\
    python3 -m uvicorn gui.backend.server:app --port 8001

and run ``python3 gui/selftest.py --url http://127.0.0.1:8001`` against it.
"""
from __future__ import annotations

import argparse
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = str(Path(__file__).resolve().parents[2])
PREFIX = Path(os.environ.get("FAKE_OF_PREFIX", "/tmp/fake-of"))
PLATFORM = "linux64GccDPInt32Opt"
BIN = PREFIX / "platforms" / PLATFORM / "bin"
LIB = PREFIX / "platforms" / PLATFORM / "lib"

BANNER = r"""/*---------------------------------------------------------------------------*\
| =========                 |                                                 |
| \\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |
|  \\    /   O peration     | Version:  14                                    |
|   \\  /    A nd           | Website:  www.openfoam.org                      |
|    \\/     M anipulation  |                                                 |
\*---------------------------------------------------------------------------*/
Build  : 14-fake
Exec   : {exec}
Date   : {date}
Host   : sandbox
Case   : {case}
nProcs : {nprocs}
"""

SOLVER = r'''
import json, math, os, random, sys, time
case = os.getcwd()
args = sys.argv[1:]
solver = "incompressibleFluid"
for i, a in enumerate(args):
    if a == "-solver" and i + 1 < len(args):
        solver = args[i + 1]
parallel = "-parallel" in args
nprocs = os.environ.get("FAKE_NPROCS", "1" if not parallel else "2")
print(BANNER.replace("{exec}", "foamRun -solver " + solver)
             .replace("{date}", time.strftime("%b %d %Y"))
             .replace("{case}", case).replace("{nprocs}", nprocs))
print("Create mesh for time = 0\n")
print("Selecting solver incompressibleFluid")
print("PIMPLE: Operating solver in PISO mode\n")
steps = int(os.environ.get("FAKE_STEPS", "40"))
dt = float(os.environ.get("FAKE_DT", "0.005"))
delay = float(os.environ.get("FAKE_DELAY", "0.06"))
emit = os.environ.get("FOAM_EMIT")
random.seed(7)
for step in range(1, steps + 1):
    t = step * dt
    res = {}
    for name, base in (("Ux", 2e-3), ("Uy", 1.5e-3), ("p", 1e-4), ("k", 2e-5)):
        r = base * math.exp(-step / 9.0) * (1 + 0.3 * random.random())
        res[name] = r
        print(f"Solving for {name}, Initial residual = {r:.6e}, Final residual = {r*0.15:.3e},"
              f" No Iterations 1")
    cont = 3e-7 * math.exp(-step / 15.0)
    print(f"time step continuity errors : sum local = {cont:.3e}, global = {-1e-9:.3e},"
          f" cumulative = {cont*2:.3e}")
    print("Courant Number mean: 0.104 max: 0.271")
    if step % 4 == 0:
        print(f"Time = {t:.6g}\n")
        print(f"ExecutionTime = {step*0.12:.2f} s  ClockTime = {step*0.13:.0f} s\n")
    if step in (8, 20, 40):
        for d in [case] + [os.path.join(case, f"processor{i}") for i in range(int(nprocs))]:
            if os.path.isdir(d):
                write_fields(d, t, nprocs=int(nprocs))
    if emit:
        with open(emit, "a") as fh:
            fh.write(json.dumps({"time": t, "step": step, "residuals": res,
                                 "continuity": cont, "courant": 0.271}) + "\n")
    time.sleep(delay)
print("ExecutionTime = %.2f s  ClockTime = %.0f s" % (steps*0.12, steps*0.13))
print("End")
'''

WRITER = r'''
import math
from pathlib import Path

HEADER = """/*--------------------------------*- C++ -*----------------------------------*\\
| =========                 |                                                 |
| \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |
|  \\\\    /   O peration     | Version:  14                                    |
|   \\\\  /    A nd           | Website:  www.openfoam.org                      |
|    \\\\/     M anipulation  |                                                 |
\\*---------------------------------------------------------------------------*/
FoamFile
{
    version     2.0;
    format      ascii;
    class       %(cls)s;
    object      %(obj)s;
}
// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //

dimensions      %(dim)s;

internalField   nonuniform List<%(typ)s>
%(n)d
(
%(body)s
)
;

boundaryField
{
    inlet
    {
        type            fixedValue;
        value           uniform %(inlet)s;
    }
    outlet
    {
        type            zeroGradient;
    }
    walls
    {
        type            %(wall)s;
    }
    frontAndBack
    {
        type            empty;
    }
}
"""

def grid_size(case):
    """Match the mesh that is actually in the case (Faces/cells header of owner)."""
    import re
    owner = Path(case) / "constant" / "polyMesh" / "owner"
    if owner.exists():
        txt = owner.read_text(errors="replace")
        m = re.search(r"(\d+)\s*\n\(", txt)
        if not m:
            m = re.search(r"note\s+"nCells:(\d+)", txt)
        if m:
            n = int(m.group(1))
            nx = max(1, round(n ** 0.5))
            if n % nx == 0:
                return nx, n // nx
    return 48, 48


def cells(nx, ny):
    for j in range(ny):
        for i in range(nx):
            x = (i + 0.5) * 6.283185307179586 / nx
            y = (j + 0.5) * 3.141592653589793 / ny
            yield i, j, x, y


def write_fields(case, t, nprocs=1):
    amp = math.exp(-2 * 0.005 * t)
    root = Path(case)
    nx, ny = grid_size(case)
    u = [f"({math.sin(x)*math.cos(y)*amp:.6f} {-math.cos(x)*math.sin(y)*amp:.6f} 0)"
         for _, _, x, y in cells(nx, ny)]
    p = [f"{(math.cos(2*x)+math.cos(2*y))*amp*amp/4:.6f}" for _, _, x, y in cells(nx, ny)]
    for d in (root,):
        (d / f"{t:g}").mkdir(parents=True, exist_ok=True)
    (root / f"{t:g}" / "U").write_text(HEADER % dict(
        cls="volVectorField", obj="U", dim="[0 1 -1 0 0 0 0]", typ="vector",
        n=nx*ny, body="\n".join(u), inlet="(1 0 0)", wall="noSlip"))
    (root / f"{t:g}" / "p").write_text(HEADER % dict(
        cls="volScalarField", obj="p", dim="[0 2 -2 0 0 0 0]", typ="scalar",
        n=nx*ny, body="\n".join(p), inlet="0", wall="zeroGradient"))
'''


def _lib_script(name: str) -> str:
    return f'''#!/bin/bash
exec python3 {BIN}/_{name}.py "$@"
'''


def install(prefix: Path = PREFIX, quiet: bool = False) -> int:
    global PREFIX, BIN, LIB
    PREFIX = prefix
    BIN = PREFIX / "platforms" / PLATFORM / "bin"
    LIB = PREFIX / "platforms" / PLATFORM / "lib"
    if PREFIX.exists():
        shutil.rmtree(PREFIX)
    BIN.mkdir(parents=True)
    LIB.mkdir(parents=True)
    (LIB / "libOpenFOAM.so").write_text("fake shared object placeholder\n")
    (PREFIX / "etc").mkdir(parents=True, exist_ok=True)
    (PREFIX / "etc" / "bashrc").write_text(
        "# fake OpenFOAM 14 bashrc (testing only)\n"
        "export WM_PROJECT_VERSION=14\n"
        f"export WM_PROJECT_DIR={PREFIX}\n"
        f"export FOAM_APPBIN={BIN}\n"
        f"export FOAM_LIBBIN={LIB}\n"
        f"export WM_OPTIONS={PLATFORM}\n"
        "export FOAM_ETC=$WM_PROJECT_DIR/etc\n")

    (BIN / "_fake_solver.py").write_text(
        f"BANNER = {BANNER!r}\n" + WRITER + SOLVER)
    (BIN / "_foamRun.py").write_text(SOLVER.join(
        [f"import sys; sys.path.insert(0, {str(BIN)!r})\nfrom _fake_solver import *\n", ""]))
    # simpler: foamRun executes the combined module directly
    (BIN / "_foamRun.py").write_text(
        f"import sys; sys.path.insert(0, {str(BIN)!r})\n"
        "import runpy; runpy.run_path(__file__.replace('_foamRun.py', '_fake_solver.py'),"
        " run_name='__main__')\n")
    _exe(BIN / "foamRun", "#!/bin/bash\nexec python3 %s/_fake_solver.py \"$@\"\n" % BIN)

    _exe(BIN / "blockMesh", f'''#!/bin/bash
echo "Create time"
echo ""
echo "Creating block mesh from \\"system/blockMeshDict\\""
echo "Creating block mesh topology"
echo "Creating curved edges"
echo "Creating blocks"
echo "Creating block mesh structure"
echo "Creating merge list (topological search)...  done."
echo ""
echo "Writing polyMesh"
# a real (small) polyMesh so the post-processing pages have geometry to read
python3 - "{REPO}" <<'PYEOF'
import sys, pathlib
sys.path.insert(0, sys.argv[1])
from gui.backend.demo.polymesh_writer import write_polymesh
out = write_polymesh(pathlib.Path("."), 24, 24)
print("   wrote", out)
PYEOF
echo ""
echo "End"
''')
    _exe(BIN / "checkMesh", '''#!/bin/bash
echo "Create time"
echo ""
echo "Create polyMesh for time = 0"
echo ""
echo "Mesh stats"
echo "    points:           4802"
echo "    internal points:  0"
echo "    faces:            9312"
echo "    internal faces:   4512"
echo "    cells:            2304"
echo "    faces per cell:   8.0833"
echo ""
echo "Checking geometry..."
echo "    Overall domain bounding box (0 0 0) (6.28319 3.14159 0.01)"
echo "    Mesh non-orthogonality Max: 0 average: 0"
echo "    Max aspect ratio = 20.833 OK."
echo "    Boundary openness (-8e-18 -1e-17 0) OK."
echo "    Min volume = 8.5672e-05.  Max volume = 8.5672e-05.  Total volume = 0.197392."
echo ""
echo "Mesh OK."
echo ""
echo "End"
''')
    _exe(BIN / "decomposePar", '''#!/bin/bash
np=2
for a in "$@"; do case "$a" in -*) ;; *) np=$a;; esac; done
echo "Create time"
echo ""
echo "Decomposing mesh"
echo ""
echo "Create mesh"
echo "Calculating distribution of cells"
echo "Selected decomposition method scotch."
echo "Number of processor directories = $np"
i=0
while [ $i -lt $np ]; do mkdir -p "processor$i"; echo "Writing processor$i"; i=$((i+1)); done
echo "End"
''')
    _exe(BIN / "reconstructPar", '''#!/bin/bash
echo "Create time"
echo ""
echo "reconstructPar: reconstructing fields for time 0.04 0.1 0.2"
echo "End"
''')
    _exe(BIN / "mpirun", '''#!/bin/bash
# swallow mpirun flags, then run the real command
while [ $# -gt 0 ]; do
  case "$1" in
    -np|--np) np=$2; shift 2;;
    --allow-run-as-root|-ppn) shift;;
    -*) shift;;
    *) break;;
  esac
done
echo "Running on $np processes"
exec "$@"
''')
    _exe(BIN / "foamToVTK", '''#!/bin/bash
echo "Create time"
echo ""
echo "Exporting fields: U p"
mkdir -p VTK
echo "End"
''')
    _exe(BIN / "postProcess", '''#!/bin/bash
mkdir -p postProcessing/residuals/0
cat > postProcessing/residuals/0/residuals.dat <<EOF
# Time	Ux	Uy	p	continuity
0.005	2.0e-03	1.5e-03	1.0e-04	3.0e-07
0.010	1.4e-03	1.1e-03	8.0e-05	2.2e-07
0.015	1.0e-03	8.0e-04	6.1e-05	1.6e-07
EOF
echo "End"
''')
    _exe(BIN / "foamDictionary", '#!/bin/bash\necho "dictionary updated"\n')
    _exe(BIN / "paraFoam", '#!/bin/bash\necho "paraFoam is a wrapper around ParaView (not present in the fake prefix)"\n')
    _exe(BIN / "foamLog", f'''#!/bin/bash
log=${{1:-log}}
out=${{2:-logs}}
mkdir -p "$out"
python3 - "$log" "$out" <<'EOF'
import re, sys, pathlib
src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
if src.exists():
    series = {{}}
    for line in src.read_text(errors="replace").splitlines():
        m = re.search(r"Solving for (\\w+), Initial residual = ([\\d.eE+-]+)", line)
        if m:
            series.setdefault(m.group(1), []).append(m.group(2))
    for k, vals in series.items():
        (out / (k + ".dat")).write_text(
            "\\n".join(f"{{i+1}}\\t{{v}}" for i, v in enumerate(vals)) + "\\n")
EOF
echo "End"
''')
    if not quiet:
        print(f"fake OpenFOAM installed in {PREFIX}")
    return 0


def _exe(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(path.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)


def selftest() -> int:
    install()
    tmp = Path(tempfile.mkdtemp(prefix="fakeof-case-"))
    for d in ("0", "constant", "system"):
        (tmp / d).mkdir(parents=True)
    env = os.environ.copy()
    env.update({"FAKE_STEPS": "12", "FAKE_DELAY": "0", "FOAM_EMIT": str(tmp / "metrics.jsonl")})
    print("\n-- foamRun (serial) --")
    r = subprocess.run([str(BIN / "foamRun"), "-solver", "incompressibleFluid"],
                       cwd=tmp, env=env, capture_output=True, text=True)
    print("\n".join(r.stdout.splitlines()[:6]))
    print("   … exit", r.returncode, "| time dirs:",
          sorted(p.name for p in tmp.iterdir() if p.is_dir() and p.name[0].isdigit()))
    print("-- checkMesh --")
    print(subprocess.run([str(BIN / "checkMesh")], cwd=tmp, capture_output=True,
                         text=True).stdout.splitlines()[-3].strip())
    print("-- decomposePar + mpirun --")
    subprocess.run([str(BIN / "decomposePar"), "-force", "2"], cwd=tmp, capture_output=True)
    r = subprocess.run(["bash", "-c", f"{BIN}/mpirun --allow-run-as-root -np 2 foamRun "
                                      f"-solver incompressibleFluid -parallel"],
                       cwd=tmp, env={**env, "PATH": f"{BIN}:{os.environ['PATH']}"},
                       capture_output=True, text=True)
    print("   parallel exit", r.returncode, "| processors:",
          sorted(p.name for p in tmp.iterdir() if p.name.startswith("processor")))
    print("-- blockMesh (real polyMesh) --")
    bm = subprocess.run([str(BIN / "blockMesh")], cwd=tmp, capture_output=True, text=True)
    print("  ", [l for l in bm.stdout.splitlines() if "wrote" in l or "End" in l])
    ok_mesh = (tmp / "constant" / "polyMesh" / "points").exists()
    print("-- foamToVTK --")
    print("  ", subprocess.run([str(BIN / "foamToVTK")], cwd=tmp, capture_output=True,
                               text=True).stdout.splitlines()[2:5])
    ok = (tmp / "0.04" / "U").exists() and (tmp / "metrics.jsonl").exists() and ok_mesh
    print("\nselftest:", "OK" if ok else "FAILED")
    shutil.rmtree(tmp, ignore_errors=True)
    return 0 if ok else 1


def uninstall() -> int:
    if PREFIX.exists():
        shutil.rmtree(PREFIX)
        print(f"removed {PREFIX}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--uninstall", action="store_true")
    ap.add_argument("--prefix", default=str(PREFIX))
    a = ap.parse_args()
    if a.uninstall:
        return uninstall()
    if a.selftest:
        return selftest()
    return install(Path(a.prefix))


if __name__ == "__main__":
    sys.exit(main())
