"""
FoamFlow Studio — write a real OpenFOAM ``polyMesh`` for the demo case.

So that the GUI's field viewer, timelines and "cell count" read-outs work on a
demo run without OpenFOAM, the demo solver writes an actual polyMesh directory
(``points``, ``faces``, ``owner``, ``neighbour``, ``boundary``) for its
structured grid: x ∈ [0, 2π] (inlet/outlet), y ∈ [0, π] (walls),
z ∈ [0, dz] (frontAndBack, type ``empty`` — i.e. a 2-D case).

The face orientation is derived, not assumed: every face is emitted so that its
Newell normal points away from its owner cell, which is what OpenFOAM requires.
File format is exactly the OpenFOAM ASCII polyMesh format, so ``checkMesh`` and
ParaView can read it too.
"""
from __future__ import annotations

import math
from pathlib import Path

try:
    import numpy as np
    HAVE_NUMPY = True
except Exception:          # pragma: no cover
    np = None
    HAVE_NUMPY = False


def _header(cls: str, obj: str) -> str:
    return (
        "/*--------------------------------*- C++ -*----------------------------------*\\\n"
        "| =========                 | FoamFlow Studio demo mesh                     |\n"
        "| \\\\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox        |\n"
        "\\*---------------------------------------------------------------------------*/\n"
        "FoamFile\n{\n"
        f"    format      ascii;\n    class       {cls};\n"
        f"    location    \"constant/polyMesh\";\n    object      {obj};\n"
        "}\n"
        "// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n\n"
    )


def write_polymesh(case: Path, nx: int, ny: int, dz: float = 0.01) -> dict:
    lx, ly = 2.0 * math.pi, math.pi
    dx, dy = lx / nx, ly / ny
    mesh_dir = case / "constant" / "polyMesh"
    mesh_dir.mkdir(parents=True, exist_ok=True)

    # ---- points (two layers in z) -----------------------------------------
    def pid(i: int, j: int, k: int) -> int:
        return ((j * (nx + 1)) + i) * 2 + k

    pts = []
    for j in range(ny + 1):
        for i in range(nx + 1):
            for k in (0, 1):          # must match pid(): (j*(nx+1)+i)*2 + k
                pts.append((i * dx, j * dy, k * dz))
    pts_arr = np.array(pts)

    # ---- cells ------------------------------------------------------------
    def cell(i: int, j: int) -> int:
        return j * nx + i

    faces: list[list[int]] = []
    owner: list[int] = []
    neighbour: list[int] = []

    def add_face(points_idx: list[int], own: int, nei: int | None, ref: tuple[float, float, float]) -> None:
        """Append a face, flipping it so its normal follows `ref` (away from owner)."""
        p = pts_arr[points_idx]
        n = np.zeros(3)
        for a in range(len(p)):
            b = (a + 1) % len(p)
            n += np.cross(p[a], p[b])
        if float(np.dot(n, np.array(ref))) < 0.0:
            points_idx = list(reversed(points_idx))
        faces.append(points_idx)
        owner.append(own)
        if nei is not None:
            neighbour.append(nei)

    # internal x-faces
    for j in range(ny):
        for i in range(1, nx):
            add_face([pid(i, j, 0), pid(i, j + 1, 0), pid(i, j + 1, 1), pid(i, j, 1)],
                     cell(i - 1, j), cell(i, j), (1.0, 0.0, 0.0))
    # internal y-faces
    for j in range(1, ny):
        for i in range(nx):
            add_face([pid(i, j, 0), pid(i, j, 1), pid(i + 1, j, 1), pid(i + 1, j, 0)],
                     cell(i, j - 1), cell(i, j), (0.0, 1.0, 0.0))

    n_internal = len(faces)

    # boundary patches in this order: inlet, outlet, walls, frontAndBack
    patches = []

    def add_patch_faces(name: str, quads: list[tuple[list[int], int, tuple[float, float, float]]]) -> None:
        start = len(faces)
        for idx, own, ref in quads:
            add_face(idx, own, None, ref)
        patches.append({"name": name, "startFace": start, "nFaces": len(faces) - start,
                        "type": "empty" if name == "frontAndBack" else
                                ("wall" if name == "walls" else "patch")})

    add_patch_faces("inlet", [
        ([pid(0, j, 0), pid(0, j, 1), pid(0, j + 1, 1), pid(0, j + 1, 0)], cell(0, j), (-1.0, 0.0, 0.0))
        for j in range(ny)])
    add_patch_faces("outlet", [
        ([pid(nx, j, 0), pid(nx, j + 1, 0), pid(nx, j + 1, 1), pid(nx, j, 1)], cell(nx - 1, j), (1.0, 0.0, 0.0))
        for j in range(ny)])
    add_patch_faces("walls", [
        ([pid(i, 0, 0), pid(i + 1, 0, 0), pid(i + 1, 0, 1), pid(i, 0, 1)], cell(i, 0), (0.0, -1.0, 0.0))
        for i in range(nx)] + [
        ([pid(i, ny, 0), pid(i, ny, 1), pid(i + 1, ny, 1), pid(i + 1, ny, 0)], cell(i, ny - 1), (0.0, 1.0, 0.0))
        for i in range(nx)])
    add_patch_faces("frontAndBack", [
        ([pid(i, j, 0), pid(i + 1, j, 0), pid(i + 1, j + 1, 0), pid(i, j + 1, 0)], cell(i, j), (0.0, 0.0, -1.0))
        for j in range(ny) for i in range(nx)] + [
        ([pid(i, j, 1), pid(i, j + 1, 1), pid(i + 1, j + 1, 1), pid(i + 1, j, 1)], cell(i, j), (0.0, 0.0, 1.0))
        for j in range(ny) for i in range(nx)])

    n_cells = nx * ny

    # ---- write files ------------------------------------------------------
    with open(mesh_dir / "points", "w") as fh:
        fh.write(_header("vectorField", "points"))
        fh.write(f"{len(pts)}\n(\n")
        fh.write("".join(f"({p[0]:.10g} {p[1]:.10g} {p[2]:.10g})\n" for p in pts_arr))
        fh.write(")\n")

    with open(mesh_dir / "faces", "w") as fh:
        fh.write(_header("faceList", "faces"))
        fh.write(f"{len(faces)}\n(\n")
        fh.write("".join(f"{len(f)}(" + " ".join(str(x) for x in f) + ")\n" for f in faces))
        fh.write(")\n")

    with open(mesh_dir / "owner", "w") as fh:
        fh.write(_header("labelList", "owner"))
        fh.write(f"{len(owner)}\n(\n" + "".join(f"{o}\n" for o in owner) + ")\n")

    with open(mesh_dir / "neighbour", "w") as fh:
        fh.write(_header("labelList", "neighbour"))
        fh.write(f"{len(neighbour)}\n(\n" + "".join(f"{n}\n" for n in neighbour) + ")\n")

    with open(mesh_dir / "boundary", "w") as fh:
        fh.write(_header("polyBoundaryMesh", "boundary"))
        fh.write(f"{len(patches)}\n(\n")
        for p in patches:
            fh.write(f"    {p['name']}\n    {{\n        type            {p['type']};\n"
                     f"        nFaces          {p['nFaces']};\n"
                     f"        startFace       {p['startFace']};\n    }}\n")
        fh.write(")\n")

    return {"nCells": n_cells, "nFaces": len(faces), "nInternalFaces": n_internal,
            "nPoints": len(pts), "patches": [p["name"] for p in patches]}
