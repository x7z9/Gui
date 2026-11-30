"""
FoamFlow Studio — cases, tutorials and the meshing pipeline.

Nothing here invents data: tutorial cases are copied from the vendored
``OpenFOAM-14/tutorials`` tree, meshing steps are the real OpenFOAM utilities
(``blockMesh``, ``snappyHexMesh``, ``checkMesh`` …) run through the job runner,
and every case keeps a ``.foamgui.json`` side-car with what the GUI knows
(tutorial origin, notes, expected controller).
"""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

from . import caseio
from . import config as C
from .caseio import CaseError, safe_name

META_FILE = ".foamgui.json"

# Which OpenFOAM utilities make up the meshing / preparation steps, in order.
MESH_PIPELINE = [
    {"id": "blockMesh", "app": "blockMesh", "title": "blockMesh",
     "needs": "system/blockMeshDict",
     "why": "Builds the background mesh from blocks (or reads an STL later)."},
    {"id": "surfaceCheck", "app": "surfaceCheck", "title": "surfaceCheck",
     "needs": "constant/triSurface",
     "why": "Checks the STL surface for holes/duplicate triangles before refining."},
    {"id": "snappyHexMesh", "app": "snappyHexMesh", "title": "snappyHexMesh",
     "needs": "system/snappyHexMeshDict", "args": ["-overwrite"],
     "why": "Cuts the STL shape out of the background mesh and adds boundary layers."},
    {"id": "extrudeMesh", "app": "extrudeMesh", "title": "extrudeMesh",
     "needs": "system/extrudeMeshDict",
     "why": "Extrudes a 2-D mesh into 3-D (or creates an axisymmetric mesh)."},
    {"id": "createPatch", "app": "createPatch", "title": "createPatch",
     "needs": "system/createPatchDict", "args": ["-overwrite"],
     "why": "Splits / merges / renames patches without re-meshing."},
    {"id": "createBaffles", "app": "createBaffles", "title": "createBaffles",
     "needs": "system/createBafflesDict", "args": ["-overwrite"],
     "why": "Duplicates internal faces into walls (thin plates, heat exchangers)."},
    {"id": "checkMesh", "app": "checkMesh", "title": "checkMesh",
     "needs": "constant/polyMesh",
     "why": "The mesh health report: non-orthogonality, skewness, aspect ratio."},
    {"id": "renumberMesh", "app": "renumberMesh", "title": "renumberMesh",
     "needs": "constant/polyMesh", "args": ["-overwrite"],
     "why": "Reorders cells to make the matrix solve faster (free speed-up)."},
    {"id": "decomposePar", "app": "decomposePar", "title": "decomposePar",
     "needs": "system/decomposeParDict",
     "why": "Splits the mesh for parallel runs."},
]

GRID_DICT = """/*--------------------------------*- C++ -*----------------------------------*\\
| =========                 | FoamFlow Studio generated blockMeshDict         |
\\*---------------------------------------------------------------------------*/
FoamFile
{{
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}

scale   1;

vertices
(
{verts}
);

blocks
(
    hex (0 1 2 3 4 5 6 7) ({nx} {ny} {nz}) simpleGrading (1 1 1)
);

edges
();

boundary
(
{patches}
);

"""


def _rect_mesh_dict(nx: int, ny: int, nz: int, lx: float, ly: float, lz: float) -> str:
    pts = [(0, 0, 0), (lx, 0, 0), (lx, ly, 0), (0, ly, 0),
           (0, 0, lz), (lx, 0, lz), (lx, ly, lz), (0, ly, lz)]
    verts = "\n".join(f"    ({x:g} {y:g} {z:g})" for x, y, z in pts)
    patches = """    inlet
    {
        type patch;
        faces ((0 4 7 3));
    }
    outlet
    {
        type patch;
        faces ((1 2 6 5));
    }
    walls
    {
        type wall;
        faces ((0 3 2 1) (4 5 6 7) (3 7 6 2));
    }
    frontAndBack
    {
        type empty;
        faces ((0 1 5 4) (2 3 7 6));
    }"""
    return GRID_DICT.format(verts=verts, nx=nx, ny=ny, nz=nz, patches=patches)


def list_tutorial_groups() -> list[dict]:
    out = []
    root = C.TUTORIALS_SRC
    if not root.is_dir():
        return out
    for group in sorted(p for p in root.iterdir() if p.is_dir()
                        and p.name not in ("resources", "legacy", "Allrun", "Allclean", "Alltest")):
        cases = sorted(p.parent.parent.name for p in group.rglob("system/controlDict"))
        # only direct case folders (group/case)
        cases = sorted({p.name for p in group.iterdir()
                        if p.is_dir() and (p / "system" / "controlDict").exists()})
        sub = []
        for c in sorted(group.iterdir()):
            if c.is_dir() and (c / "system" / "controlDict").exists():
                sub.append({"name": c.name, "controller": caseio.solver_of(c)})
            elif c.is_dir():
                for cc in sorted(x for x in c.iterdir()
                                  if x.is_dir() and (x / "system" / "controlDict").exists()):
                    sub.append({"name": f"{c.name}/{cc.name}", "controller": caseio.solver_of(cc)})
        if sub:
            out.append({
                "group": group.name,
                "count": len(sub),
                "controller": _common([s["controller"] for s in sub]),
                "cases": sub,
            })
    return out


def _common(values: list) -> str | None:
    vals = [v for v in values if v]
    return max(set(vals), key=vals.count) if vals else None


def list_cases() -> list[dict]:
    items = []
    for d in sorted(C.CASES_DIR.iterdir()) if C.CASES_DIR.exists() else []:
        if d.is_dir() and caseio.is_case(d):
            info = caseio.status_of_case(d)
            info["meta"] = _read_meta(d)
            info["openfoam"] = (d / ".foamgui-openfoam").exists()
            items.append(info)
    return items


def _read_meta(case: Path) -> dict:
    p = case / META_FILE
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8", errors="replace"))
        except Exception:
            return {}
    return {}


def _write_meta(case: Path, data: dict) -> None:
    (case / META_FILE).write_text(json.dumps(data, indent=2))


def case_path(name: str) -> Path:
    name = safe_name(name, "case name")
    p = C.CASES_DIR / name
    if not caseio.is_case(p):
        raise CaseError(f"Unknown case {name!r}")
    return p


# --------------------------------------------------------------------------
# create
# --------------------------------------------------------------------------
def create_from_tutorial(group: str, tutorial: str, name: str,
                         controller: str | None = None) -> dict:
    name = safe_name(name, "case name")
    src = C.TUTORIALS_SRC / safe_name(group, "group") / tutorial
    if not src.is_dir():
        raise CaseError(f"Tutorial not found: {group}/{tutorial}")
    if not caseio.is_case(src):
        # nested case: group/<sub>/<case>
        candidates = list(src.rglob("system/controlDict"))
        if not candidates:
            raise CaseError(f"{group}/{tutorial} is not a case")
        src = candidates[0].parent.parent
    dst = C.CASES_DIR / name
    caseio.copy_case(src, dst)
    meta = {"created": time.time(), "tutorial": f"{group}/{tutorial}",
            "controller": controller or caseio.solver_of(dst) or "incompressibleFluid",
            "notes": "", "labels": []}
    _write_meta(dst, meta)
    return {"case": name, "path": str(dst), **caseio.status_of_case(dst)}


def create_from_preview(name: str, description: str) -> dict:
    """A ready-to-run, OpenFOAM-format case with a rectangular block mesh.

    It contains the four dictionaries every case needs (controlDict, fvSchemes,
    fvSolution, blockMeshDict) + 0/U, 0/p and constant/physicalProperties.
    On a machine with OpenFOAM you press “Mesh” then “Start”; without it the GUI
    offers the demo solver, which understands exactly this case layout.
    """
    name = safe_name(name, "case name")
    dst = C.CASES_DIR / name
    if dst.exists():
        raise CaseError(f"Case {name} already exists")
    for sub in ("0", "constant", "system"):
        (dst / sub).mkdir(parents=True, exist_ok=True)

    (dst / "system" / "controlDict").write_text(
        caseio.foam_file_header("dictionary", "system", "controlDict") + """
solver          incompressibleFluid;

startFrom       start;
startTime       0;
stopAt          endTime;
endTime         1;
deltaT          0.005;
writeControl    adjustableRunTime;
writeInterval   0.05;
purgeWrite      0;
writeFormat     ascii;
writePrecision  8;
writeCompression off;
timeFormat      general;
timePrecision   6;
runTimeModifiable true;

// ************************************************************************* //
""")
    (dst / "system" / "fvSchemes").write_text(
        caseio.foam_file_header("dictionary", "system", "fvSchemes") + """
ddtSchemes      { default Euler; }
gradSchemes     { default Gauss linear; }
divSchemes
{
    default         none;
    div(phi,U)      Gauss linearUpwind grad(U);
    div((nuEff*dev2(T(grad(U))))) Gauss linear;
}
laplacianSchemes { default Gauss linear corrected; }
interpolationSchemes { default linear; }
snGradSchemes   { default corrected; }
fluxRequired    { default no; p; }

// ************************************************************************* //
""")
    (dst / "system" / "fvSolution").write_text(
        caseio.foam_file_header("dictionary", "system", "fvSolution") + """
solvers
{
    p
    {
        solver          GAMG;
        smoother        GaussSeidel;
        tolerance       1e-7;
        relTol          0.05;
    }
    U
    {
        solver          smoothSolver;
        smoother        symGaussSeidel;
        tolerance       1e-8;
        relTol          0.1;
    }
}

PIMPLE
{
    nOuterCorrectors 2;
    nCorrectors      2;
    nNonOrthogonalCorrectors 0;
    pRefCell         0;
    pRefValue        0;
}

relaxationFactors
{
    equations { ".*" 1; }
}

// ************************************************************************* //
""")
    (dst / "system" / "blockMeshDict").write_text(_rect_mesh_dict(40, 40, 1, 1, 1, 0.1))
    (dst / "system" / "decomposeParDict").write_text(
        caseio.foam_file_header("dictionary", "system", "decomposeParDict") + """
numberOfSubdomains 4;
method          scotch;

// ************************************************************************* //
""")
    (dst / "constant" / "physicalProperties").write_text(
        caseio.foam_file_header("dictionary", "constant", "physicalProperties") + """
viscosityModel  constant;
nu              0.01;

// ************************************************************************* //
""")
    (dst / "constant" / "momentumTransport").write_text(
        caseio.foam_file_header("dictionary", "constant", "momentumTransport") + """
simulationType  laminar;

// ************************************************************************* //
""")
    (dst / "constant" / "momentumTransport").write_text(
        caseio.foam_file_header("dictionary", "constant", "momentumTransport")
        + '\nsimulationType  laminar;\n\n// ************************************************************************* //\n')
    (dst / "0" / "U").write_text(
        caseio.foam_file_header("volVectorField", "0", "U") + """
dimensions      [0 1 -1 0 0 0 0];

internalField   uniform (0 0 0);

boundaryField
{
    inlet
    {
        type            fixedValue;
        value           uniform (1 0 0);
    }
    outlet
    {
        type            inletOutlet;
        inletValue      uniform (0 0 0);
        value           uniform (0 0 0);
    }
    walls
    {
        type            noSlip;
    }
    frontAndBack
    {
        type            empty;
    }
}

// ************************************************************************* //
""")
    (dst / "0" / "p").write_text(
        caseio.foam_file_header("volScalarField", "0", "p") + """
dimensions      [0 2 -2 0 0 0 0];

internalField   uniform 0;

boundaryField
{
    inlet
    {
        type            zeroGradient;
    }
    outlet
    {
        type            fixedValue;
        value           uniform 0;
    }
    walls
    {
        type            zeroGradient;
    }
    frontAndBack
    {
        type            empty;
    }
}

// ************************************************************************* //
""")
    _write_meta(dst, {"created": time.time(), "tutorial": None,
                      "controller": "incompressibleFluid",
                      "notes": description, "labels": ["preview"]})
    return {"case": name, "path": str(dst), **caseio.status_of_case(dst)}


def clone(name: str, new_name: str, clean: bool = True) -> dict:
    src = case_path(name)
    new_name = safe_name(new_name, "case name")
    dst = C.CASES_DIR / new_name
    caseio.copy_case(src, dst, clean=clean)
    meta = _read_meta(src)
    meta["created"] = time.time()
    meta["cloned_from"] = name
    _write_meta(dst, meta)
    return {"case": new_name, **caseio.status_of_case(dst)}


def delete(name: str) -> None:
    """Remove a case, even a half-deleted one.

    ``case_path`` insists the folder still has its dictionaries, which is exactly
    what is missing after an interrupted delete — so work from the plain directory
    path.  Anything still open inside (a run writing the next time folder) is
    unlinked first; the retry loop then finishes the job.
    """
    name = safe_name(name, "case name")
    p = C.CASES_DIR / name
    if not p.exists():
        raise CaseError(f"Unknown case {name!r}")
    if not p.is_dir():
        raise CaseError(f"{name} is not a case directory")
    for attempt in range(3):
        (p / "system" / "controlDict").unlink(missing_ok=True)
        shutil.rmtree(p, ignore_errors=True)
        if not p.exists():
            return
        time.sleep(0.2 * (attempt + 1))
    raise CaseError(f"could not remove {name}: files are still in use")


def recover_orphans() -> list[str]:
    """Repair case folders whose dictionaries were lost.

    A case directory without ``system/controlDict`` is invisible to every list and
    lookup (``is_case`` is false), yet a run that was started earlier may still be
    writing time directories into it.  Rather than deleting data behind the user's
    back, rewrite the missing ``0/``, ``constant/`` and ``system/`` dictionaries;
    the case then shows up again and can be cleaned, run or deleted normally.
    """
    repaired: list[str] = []
    for d in C.CASES_DIR.iterdir() if C.CASES_DIR.exists() else []:
        if not d.is_dir() or (d / "system" / "controlDict").exists():
            continue
        try:
            create_from_preview(d.name, "case repaired after a partial delete")
        except Exception:
            continue
        for sub in ("0", "constant", "system"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        repaired.append(d.name)
    return repaired


def info(name: str) -> dict:
    p = case_path(name)
    d = caseio.status_of_case(p)
    d["meta"] = _read_meta(p)
    d["functionObjects"] = caseio.list_function_objects(p)
    d["files"] = _tree(p)
    return d


def _tree(root: Path, depth: int = 3) -> list[dict]:
    out = []
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root)
        if len(rel.parts) > depth:
            continue
        if rel.parts[0].startswith("processor") or rel.parts[0] == "postProcessing":
            continue
        out.append({"path": str(rel), "dir": p.is_dir(),
                    "size": p.stat().st_size if p.is_file() else None})
    return out


# --------------------------------------------------------------------------
# editing
# --------------------------------------------------------------------------
def read_file(case: str, rel: str) -> dict:
    p = (case_path(case) / rel).resolve()
    if case_path(case) not in p.parents and p != case_path(case):
        raise CaseError("path escapes the case directory")
    if not p.is_file():
        raise CaseError(f"No such file: {rel}")
    return {"path": rel, "text": p.read_text(errors="replace"),
            "size": p.stat().st_size, "modified": p.stat().st_mtime}


def write_file(case: str, rel: str, text: str) -> dict:
    base = case_path(case)
    p = (base / rel).resolve()
    if base not in p.parents:
        raise CaseError("path escapes the case directory")
    if p.suffix in (".png", ".stl", ".gz", ".pdf"):
        raise CaseError("binary/vendor files cannot be edited as text")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)
    return {"path": rel, "size": p.stat().st_size}


def update_control(case: str, fields: dict) -> dict:
    p = case_path(case) / "system" / "controlDict"
    text = p.read_text(encoding="utf-8", errors="replace")
    for k, v in fields.items():
        if k in ("solver", "application"):
            continue
        if isinstance(v, (int, float)):
            v = f"{v:g}"
        text = caseio.set_entry(text, k, str(v))
    p.write_text(text)
    return {"ok": True, "controlDict": str(p)}


def set_controller(case: str, controller: str) -> dict:
    """v14: `solver <module>` (older cases use `application <app>`)."""
    p = case_path(case) / "system" / "controlDict"
    text = p.read_text(encoding="utf-8", errors="replace")
    text = caseio.set_entry(text, "solver", controller)
    if re.search(r"^\s*application\s+", text, re.M):
        text = caseio.set_entry(text, "application", controller)
    p.write_text(text)
    meta = _read_meta(case_path(case))
    meta["controller"] = controller
    _write_meta(case_path(case), meta)
    return {"ok": True, "controller": controller}


def boundary_summary(case: str) -> dict:
    """Per patch/field view of the boundary conditions (what the BC editor shows)."""
    p = case_path(case)
    out = {"fields": {}, "patches": caseio.patch_names(p)}
    for field in caseio.field_files(p):
        if field in ("uniform",) or not (p / "0" / field).is_file():
            continue
        text = caseio.strip_comments(caseio.read_text(p / "0" / field))
        m = re.search(r"boundaryField\s*\{(.*)\}", text, re.S)
        if not m:
            continue
        body = m.group(1)
        entries = {}
        depth = 0
        current = None
        block = []
        for line in body.splitlines():
            if depth == 0:
                mm = re.match(r"^\s*([A-Za-z0-9_.\-]+)\s*$", line)
                if mm:
                    current = mm.group(1)
                    block = []
                    continue
            depth += line.count("{") - line.count("}")
            if current:
                block.append(line.strip())
                if depth == 0 and "}" in line:
                    t = re.search(r"type\s+([^;]+);", " ".join(block))
                    val = re.search(r"value\s+([^;]+);", " ".join(block))
                    entries[current] = {
                        "type": t.group(1).strip() if t else None,
                        "value": val.group(1).strip() if val else None,
                        "raw": "\n".join(x for x in block if x),
                    }
                    current = None
        out["fields"][field] = entries
    return out


def set_boundary(case: str, field: str, patch: str, type_: str, params: dict) -> dict:
    res = caseio.set_patch_override(case_path(case), field, patch, type_, params)
    return res


def mesh_status(case: str) -> dict:
    p = case_path(case)
    meshdir = p / "constant" / "polyMesh"
    if not (meshdir / "points").exists():
        return {"built": False, "steps": _step_status(p)}
    try:
        from .dumps import load_mesh
        m = load_mesh(p)
        return {"built": True, "nCells": m["nCells"], "nFaces": m["nFaces"],
                "nPoints": m["nPoints"], "patches": len(m["patches"]),
                "steps": _step_status(p)}
    except Exception as exc:  # pragma: no cover - corrupt mesh
        return {"built": False, "error": str(exc), "steps": _step_status(p)}


def _step_status(case: Path) -> list[dict]:
    steps = []
    for s in MESH_PIPELINE:
        present = (case / s["needs"]).exists()
        steps.append({**s, "available": present})
    return steps


# --------------------------------------------------------------------------
# function objects (post-processing that the solver writes for you)
# --------------------------------------------------------------------------
FUNCTION_PRESETS = {
    "forces": {
        "title": "Forces on a patch",
        "why": "Writes postProcessing/forces/<time>/forces.dat — pressure and viscous "
               "force on a patch, which the Post-process page plots.",
        "needs": ["patch"],
        "body": """type            forces;
functionObjectLibs ("libforces.so");
patches         ({patch});
rho             rhoInf;
rhoInf          1;
CofR            (0 0 0);
writeControl    timeStep;
writeInterval   1;""",
    },
    "probes": {
        "title": "Point probes",
        "why": "Samples fields at fixed points every few steps → postProcessing/probes/0/<field>.",
        "needs": ["fields", "points"],
        "body": """type            probes;
functionObjectLibs ("libsampling.so");
fields          ({fields});
probeLocations  ({points});
interpolationScheme cellPoint;
writeControl    timeStep;
writeInterval   1;""",
    },
    "fieldMinMax": {
        "title": "Field min / max",
        "why": "One line per step with the range of every field — a cheap warning system "
               "for blow-ups.",
        "needs": ["fields"],
        "body": """type            fieldMinMax;
functionObjectLibs ("libfieldFunctionObjects.so");
fields          ({fields});
writeControl    timeStep;
writeInterval   1;""",
    },
    "residuals": {
        "title": "Residuals to a file",
        "why": "Writes the linear-solver residuals into postProcessing/residuals — the "
               "same numbers the Solver page charts, but on disk.",
        "needs": [],
        "body": """type            residuals;
functionObjectLibs ("libutilityFunctionObjects.so");
fields          (U p);
writeControl    timeStep;
writeInterval   1;""",
    },
    "wallShearStress": {
        "title": "Wall shear stress",
        "why": "Skin friction on walls (drag studies, separation detection).",
        "needs": [],
        "body": """type            wallShearStress;
functionObjectLibs ("libfieldFunctionObjects.so");
writeControl    writeTime;
""",
    },
    "yPlus": {
        "title": "y+",
        "why": "Wall distance in viscous units — the number that decides whether your "
               "turbulence model is being used correctly.",
        "needs": [],
        "body": """type            yPlus;
functionObjectLibs ("libfieldFunctionObjects.so");
writeControl    writeTime;
""",
    },
}

BC_PRESETS = {
    "inlet velocity": {"fields": ["U"], "type": "fixedValue", "value": "uniform (1 0 0)",
                       "why": "A known inflow speed. The classic inlet."},
    "inlet pressure": {"fields": ["p"], "type": "zeroGradient", "value": None,
                       "why": "Let the pressure follow the flow at an inlet (never fix both)."},
    "outlet pressure": {"fields": ["p"], "type": "fixedValue", "value": "uniform 0",
                        "why": "Anchors the pressure level somewhere in the domain."},
    "outlet velocity": {"fields": ["U"], "type": "inletOutlet", "value": "uniform (0 0 0)",
                        "why": "Outflow by default, switches to fixed value if backflow appears."},
    "moving wall": {"fields": ["U"], "type": "movingWallVelocity", "value": "uniform (0 0 0)",
                    "why": "No-slip wall that follows the mesh motion (moving-mesh cases)."},
    "stationary wall": {"fields": ["U"], "type": "noSlip", "value": None,
                        "why": "Zero velocity at a solid surface — the most common wall."},
    "slip wall": {"fields": ["U"], "type": "slip", "value": None,
                  "why": "No friction; used for symmetry and free surfaces."},
    "2-D front/back": {"fields": ["U", "p"], "type": "empty", "value": None,
                       "why": "Marks a one-cell-thick direction as two-dimensional."},
}


def function_presets() -> list[dict]:
    return [{"id": k, **v} for k, v in FUNCTION_PRESETS.items()]


def bc_presets() -> list[dict]:
    return [{"id": k, **v} for k, v in BC_PRESETS.items()]


def set_function_object_named(name: str, case: str, patch: str = "", fields: str = "",
                              points: str = "") -> dict:
    """Write one of the preset function objects into system/functions."""
    if name not in FUNCTION_PRESETS:
        raise CaseError(f"unknown function object preset {name!r}")
    preset = FUNCTION_PRESETS[name]
    path = case_path(case)
    body = preset["body"].format(patch=patch or "walls", fields=fields or "U p",
                                 points=points or "(0 0 0)")
    caseio.set_function_object(path, name, body)
    changes = caseio.ensure_functions_include(path)
    return {"case": case, "name": name, "path": "system/functions", "body": body,
            "changes": changes}


def apply_bc_preset(case: str, preset: str, patch: str) -> dict:
    """Apply a named boundary-condition preset to one patch, for all its fields."""
    if preset not in BC_PRESETS:
        raise CaseError(f"unknown boundary preset {preset!r}")
    spec = BC_PRESETS[preset]
    case_path(case)          # validate the case exists
    applied = []
    for field in spec["fields"]:
        params = {"value": spec["value"]} if spec["value"] else {}
        set_boundary(case, field, patch, spec["type"], params)
        applied.append({"field": field, "type": spec["type"], "value": spec["value"]})
    return {"case": case, "patch": patch, "preset": preset, "applied": applied,
            "why": spec["why"]}


def init_case_files(case: str) -> dict:
    """Write the minimal system/ + 0/ + constant/ files a fresh case needs."""
    p = case_path(case)
    for sub in ("0", "constant", "system"):
        (p / sub).mkdir(parents=True, exist_ok=True)
    created = []
    defaults = {
        "system/controlDict": caseio.foam_file_header("dictionary", "system", "controlDict")
        + "\nsolver incompressibleFluid;\nstartFrom start;\nstartTime 0;\nstopAt endTime;\n"
          "endTime 1;\ndeltaT 0.001;\nwriteControl adjustableRunTime;\nwriteInterval 0.1;\n"
          "// ************************************************************************* //\n",
        "system/fvSchemes": caseio.foam_file_header("dictionary", "system", "fvSchemes")
        + "\nddtSchemes { default Euler; }\ngradSchemes { default Gauss linear; }\n"
          "divSchemes { default none; div(phi,U) Gauss linearUpwind grad(U); }\n"
          "laplacianSchemes { default Gauss linear corrected; }\n"
          "interpolationSchemes { default linear; }\nsnGradSchemes { default corrected; }\n"
          "// ************************************************************************* //\n",
        "system/fvSolution": caseio.foam_file_header("dictionary", "system", "fvSolution")
        + "\nsolvers { p { solver GAMG; tolerance 1e-7; relTol 0.05; } "
          "U { solver smoothSolver; smoother symGaussSeidel; tolerance 1e-8; relTol 0.1; } }\n"
          "PIMPLE { nOuterCorrectors 2; nCorrectors 2; }\n"
          "// ************************************************************************* //\n",
        "system/blockMeshDict": _rect_mesh_dict(20, 20, 1, 1, 1, 0.1),
    }
    for rel, text in defaults.items():
        f = p / rel
        if not f.exists():
            f.write_text(text)
            created.append(rel)
    return {"created": created}
