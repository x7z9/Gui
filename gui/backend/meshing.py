"""
FoamFlow Studio — the geometry/meshing service behind the Prepare page.

Owns the glue between a :class:`gui.backend.geometry.Domain` and a real case:
save/load the description, write ``blockMeshDict``/``snappyHexMeshDict`` and the
``constant/triSurface/*.stl`` files, render the preview, estimate the cost, and
run the mesher.

When OpenFOAM is not installed the *demo* mesher still produces a real
``constant/polyMesh`` for the background box and records the cut-out obstacle as
an annotated ``system/snappyHexMeshDict`` — so the whole pipeline is visible,
but the GUI never pretends snappy ran (the job title says DEMO).
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from . import config as C
from . import geometry as G


DESC_NAME = "system/foamflow-geometry.json"


def case_dir(name: str) -> Path:
    d = C.CASES_DIR / name
    if not d.is_dir():
        raise FileNotFoundError(f"no such case: {name}")
    return d


def load(case: str) -> G.Domain:
    p = case_dir(case) / DESC_NAME
    if p.exists():
        try:
            return G.Domain.from_json(json.loads(p.read_text(encoding="utf-8", errors="replace")))
        except (ValueError, OSError, G.GeometryError):
            pass
    return default_domain(case)


def save(case: str, domain: G.Domain) -> Path:
    p = case_dir(case) / DESC_NAME
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(domain.to_json(), indent=2))
    return p


def default_domain(case: str) -> G.Domain:
    """A sensible starting domain: the case's own bounding box, if it has a mesh."""
    from . import dumps
    d = C.CASES_DIR / case
    try:
        mesh = dumps.load_mesh(d)
        lo, hi = mesh["bounds"]
        lo = [float(x) for x in lo]
        hi = [float(x) for x in hi]
        if min(hi[i] - lo[i] for i in range(3)) <= 0:
            raise ValueError("degenerate")
        return G.Domain(backdrop=(lo, hi), shapes=[], name=case)
    except Exception:
        return G.Domain(backdrop=([0, 0, 0], [1, 0.4, 0.1]),
                        shapes=[G.Shape("cylinder",
                                        {"p1": [0.35, 0.2, 0], "p2": [0.35, 0.2, 0.1],
                                         "r": 0.05}, name="pin")],
                        name=case)


def templates() -> list[dict]:
    """Starting points a student can pick in one click."""
    def domain(name, lo, hi, shapes):
        return G.Domain(backdrop=(lo, hi),
                        shapes=[G.Shape(kind, params, name=n) for kind, params, n in shapes],
                        name=name)

    return [
        {"id": "channel-2d", "title": "2-D channel with a cylinder",
         "why": "The classic: flow past a pin between two walls. Fast, 2-D, and the "
                "vortex street is visible in the field maps.",
         "domain": domain("channel2D", [0, 0, 0], [12, 4, 0.2],
                          [("cylinder", {"p1": [3, 2, 0], "p2": [3, 2, 0.2], "r": 0.35},
                            "pin")]).to_json()},
        {"id": "backward-step", "title": "Backward-facing step",
         "why": "Recirculation behind a step — the first case where separation is "
                "obvious in a vector plot.",
         "domain": domain("backwardStep", [0, 0, 0], [10, 2.4, 0.2],
                          [("box", {"min": [-0.1, 0, 0], "max": [2.0, 0.6, 0.2]},
                            "step")]).to_json()},
        {"id": "sphere-3d", "title": "3-D sphere in a duct",
         "why": "A real 3-D cut-out: shows what snappyHexMesh is for, and what it "
                "costs (watch the cell estimate change with the refinement level).",
         "domain": domain("sphereDuct", [0, 0, 0], [6, 2, 2],
                          [("sphere", {"c": [2.0, 1.0, 1.0], "r": 0.35}, "ball")]).to_json()},
        {"id": "airfoil-plate", "title": "Inclined plate (airfoil starter)",
         "why": "An inclined plate at 10°: lift and drag exist, forces are easy to "
                "add, and the mesh is still cheap.",
         "domain": domain("inclinedPlate", [0, 0, 0], [8, 3, 0.2],
                          [("plate", {"c": [2.5, 1.5, 0.1],
                                      "size": [1.2, 0.06, 0.2], "angle": 10}, "plate")]).to_json()},
        {"id": "torus-3d", "title": "3-D torus (ring)",
         "why": "Curvature everywhere: a hard case for layer addition, a good one "
                "for watching the cell count and y⁺ recommendation.",
         "domain": domain("torusCase", [0, 0, 0], [4, 4, 2],
                          [("torus", {"c": [2, 2, 1], "R": 0.8, "r": 0.2}, "ring")]).to_json()},
        {"id": "cavity-open", "title": "Driven cavity (tutorial layout)",
         "why": "The OpenFOAM tutorial everybody starts with — here with visual "
                "boundary conditions and a real mesh preview.",
         "domain": domain("cavityDomain", [0, 0, 0], [1, 1, 0.1], []).to_json()},
    ]


# ---------------------------------------------------------------------------
# writing a real case out of a domain
# ---------------------------------------------------------------------------
def write_case(case: str, domain: G.Domain, *, level: int = 2, layers: int = 3,
               budget: int | None = None, snappy: bool = True) -> dict:
    """Write system/blockMeshDict, snappyHexMeshDict and the STL surfaces."""
    d = case_dir(case)
    plan = G.mesh_plan(domain, level=level, budget=budget, snappy=snappy)
    (d / "system").mkdir(exist_ok=True)
    (d / "constant" / "triSurface").mkdir(parents=True, exist_ok=True)

    bm = G.blockmesh_dict(domain, plan["cellSize"], snappy=snappy, refinement=level)
    (d / "system" / "blockMeshDict").write_text(bm)

    stl = None
    if snappy and domain.obstacle_shapes():
        stl_path = d / "constant" / "triSurface" / "foamflow.stl"
        info = G.Domain.to_stl(domain, stl_path)
        stl = {"file": info["file"], "triangles": info["triangles"],
               "area": info["area"], "solids": info["solids"]}
        # one STL per obstacle keeps snappyHexMeshDict readable and lets the user
        # replace a single surface with their own CAD export
        files = []
        for s in domain.obstacle_shapes():
            single = G.Domain(backdrop=domain.backdrop, shapes=[s], name=domain.name)
            fname = f"{_safe(s.name)}.stl"
            _write_stl(single, d / "constant" / "triSurface" / fname)
            files.append(fname)
        (d / "system" / "snappyHexMeshDict").write_text(
            G.snappy_dict(domain, level=level, layers=layers, surface_files=files))
        (d / "system" / "refinementBoxes").write_text(json.dumps(
            G.refinement_boxes(domain, level), indent=2))
    save(case, domain)
    return {"plan": plan, "blockMeshDict": str(d / "system" / "blockMeshDict"),
            "stl": stl, "snappy": bool(snappy and domain.obstacle_shapes())}


def _write_stl(domain: G.Domain, path: Path) -> Path:
    return path if not domain.obstacle_shapes() else Path(G.Domain.to_stl(domain, path)["file"])


def _safe(name: str) -> str:
    out = "".join(ch if ch.isalnum() or ch in "_-." else "_" for ch in str(name))
    return out or "shape"


# ---------------------------------------------------------------------------
# demo mesher: a real polyMesh, without OpenFOAM
# ---------------------------------------------------------------------------
def demo_blockmesh(case: str, divisions: list[int] | None = None) -> dict:
    """Build a structured polyMesh for the backdrop box, from blockMeshDict.

    This is the *same* file OpenFOAM's blockMesh would read: the divisions are
    taken from ``system/blockMeshDict``, so what the user sees here is what a
    real blockMesh will produce later.  Faces on the thin axis are still written;
    the boundary patch *types* stay in the dict for OpenFOAM.
    """
    d = case_dir(case)
    text = (d / "system" / "blockMeshDict").read_text(encoding="utf-8", errors="replace")
    if divisions is None:
        # hex (0 1 2 3 4 5 6 7) (22 11 4) ...
        import re
        m = re.search(r"hex\s*\([^)]*\)\s*\(\s*(\d+)\s+(\d+)\s+(\d+)\s*\)", text)
        if not m:
            raise ValueError("system/blockMeshDict has no hex block to mesh")
        divisions = [int(m.group(i)) for i in (1, 2, 3)]
    nx, ny, nz = [max(1, int(v)) for v in divisions]
    # vertices from the dict (scale 1)
    import re
    verts = [(float(a), float(b), float(c)) for a, b, c in
             re.findall(r"\(\s*(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s+(-?[\d.eE+-]+)\s*\)", text)[:8]]
    if len(verts) != 8:
        raise ValueError("system/blockMeshDict needs 8 vertices on te first block")
    p000, p100, p110, p010, p001, p101, p111, p011 = verts

    def at(i, j, k):
        u, v, w = i / nx, j / ny, k / nz
        bx = [p000[a] + (p100[a] - p000[a]) * u for a in range(3)]
        by = [p010[a] + (p110[a] - p010[a]) * u for a in range(3)]
        bz = [p001[a] + (p101[a] - p001[a]) * u for a in range(3)]
        bz1 = [p011[a] + (p111[a] - p011[a]) * u for a in range(3)]
        lower = [bx[a] + (by[a] - bx[a]) * v for a in range(3)]
        upper = [bz[a] + (bz1[a] - bz[a]) * v for a in range(3)]
        return [lower[a] + (upper[a] - lower[a]) * w for a in range(3)]

    npoints = (nx + 1) * (ny + 1) * (nz + 1)
    pid = lambda i, j, k: i + (nx + 1) * (j + (ny + 1) * k)
    points = [at(i, j, k) for k in range(nz + 1) for j in range(ny + 1) for i in range(nx + 1)]

    owner, neigh, faces = [], [], []
    boundary = []                      # (name, startFace, nFaces, type)

    def add_face(pts, own, nei=None):
        faces.append(pts)
        owner.append(own)
        if nei is not None:
            neigh.append(nei)

    def cell(i, j, k):
        return i + nx * (j + ny * k)

    # Internal faces first: every pair of adjacent cells shares exactly one.
    # A face at index i (1..n-1) separates cell i-1 and cell i; faces on the
    # outer surface (i == 0 or i == n) belong to boundary patches.
    for i in range(1, nx):
        for j in range(ny):
            for k in range(nz):
                add_face([pid(i, j, k), pid(i, j + 1, k),
                          pid(i, j + 1, k + 1), pid(i, j, k + 1)],
                         cell(i - 1, j, k), cell(i, j, k))
    for j in range(1, ny):
        for i in range(nx):
            for k in range(nz):
                add_face([pid(i, j, k), pid(i, j, k + 1),
                          pid(i + 1, j, k + 1), pid(i + 1, j, k)],
                         cell(i, j - 1, k), cell(i, j, k))
    for k in range(1, nz):
        for i in range(nx):
            for j in range(ny):
                add_face([pid(i, j, k), pid(i + 1, j, k),
                          pid(i + 1, j + 1, k), pid(i, j + 1, k)],
                         cell(i, j, k - 1), cell(i, j, k))
    n_internal = len(faces)

    patches = _patches_from_dict(text)
    groups: dict[str, list] = {}
    for name, kind, fkeys in patches:
        start = len(faces)
        for key in fkeys:
            if key == "xmin":
                for k in range(nz):
                    for j in range(ny):
                        add_face([pid(0, j, k), pid(0, j, k + 1),
                                  pid(0, j + 1, k + 1), pid(0, j + 1, k)], cell(0, j, k))
            elif key == "xmax":
                for k in range(nz):
                    for j in range(ny):
                        add_face([pid(nx, j, k), pid(nx, j + 1, k),
                                  pid(nx, j + 1, k + 1), pid(nx, j, k + 1)],
                                 cell(nx - 1, j, k))
            elif key == "ymin":
                for k in range(nz):
                    for i in range(nx):
                        add_face([pid(i, 0, k), pid(i + 1, 0, k),
                                  pid(i + 1, 0, k + 1), pid(i, 0, k + 1)], cell(i, 0, k))
            elif key == "ymax":
                for k in range(nz):
                    for i in range(nx):
                        add_face([pid(i, ny, k), pid(i, ny, k + 1),
                                  pid(i + 1, ny, k + 1), pid(i + 1, ny, k)],
                                 cell(i, ny - 1, k))
            elif key == "zmin":
                for j in range(ny):
                    for i in range(nx):
                        add_face([pid(i, j, 0), pid(i + 1, j, 0),
                                  pid(i + 1, j + 1, 0), pid(i, j + 1, 0)], cell(i, j, 0))
            elif key == "zmax":
                for j in range(ny):
                    for i in range(nx):
                        add_face([pid(i, j, nz), pid(i, j + 1, nz),
                                  pid(i + 1, j + 1, nz), pid(i + 1, j, nz)],
                                 cell(i, j, nz - 1))
        groups.setdefault(name, []).append((kind, start, len(faces) - start))

    order = []
    for name, chunks in groups.items():
        kind = chunks[0][0]
        start = min(c[1] for c in chunks)
        count = sum(c[2] for c in chunks)
        order.append((name, start, count, kind))
    # merge adjacent chunks of the same patch so start/count stay contiguous
    merged: list[tuple[str, int, int, str]] = []
    for name, start, count, kind in order:
        if merged and merged[-1][0] == name and merged[-1][1] + merged[-1][2] == start:
            n, s0, c0, k0 = merged[-1]
            merged[-1] = (n, s0, c0 + count, k0)
        else:
            merged.append((name, start, count, kind))

    # Make every face point out of its owner cell (OpenFOAM requires owner →
    # neighbour and outward normals on patches; a mesh with mixed orientation
    # still parses but every cell volume comes out wrong, which is how this was
    # found: the volume of the box read 1/3 of its true value).
    def cell_centre(idx: int) -> list[float]:
        ci, cj, ck = idx % nx, (idx // nx) % ny, idx // (nx * ny)
        corners = [pid(ci + di, cj + dj, ck + dk)
                   for dk in (0, 1) for dj in (0, 1) for di in (0, 1)]
        pts = [points[c] for c in corners]
        return [sum(q[a] for q in pts) / len(pts) for a in range(3)]

    for fi in range(len(faces)):
        pts = [points[i] for i in faces[fi]]
        # Newell normal of the face
        nx_ = ny_ = nz_ = 0.0
        for a in range(len(pts)):
            b = pts[(a + 1) % len(pts)]
            nx_ += (pts[a][1] - b[1]) * (pts[a][2] + b[2])
            ny_ += (pts[a][2] - b[2]) * (pts[a][0] + b[0])
            nz_ += (pts[a][0] - b[0]) * (pts[a][1] + b[1])
        n = (nx_, ny_, nz_)
        own_c = cell_centre(owner[fi])
        if fi < n_internal:
            nei_c = cell_centre(neigh[fi])
            want = [nei_c[a] - own_c[a] for a in range(3)]
        else:
            fc = [sum(q[a] for q in pts) / len(pts) for a in range(3)]
            want = [fc[a] - own_c[a] for a in range(3)]
        if sum(n[a] * want[a] for a in range(3)) < 0:
            faces[fi] = list(reversed(faces[fi]))

    _write_polymesh(d / "constant" / "polyMesh", points, faces, owner, neigh,
                    merged, n_internal)
    return {"cells": nx * ny * nz, "points": len(points), "faces": len(faces),
            "internalFaces": n_internal, "divisions": [nx, ny, nz],
            "patches": [{"name": n, "startFace": s, "nFaces": c, "type": t}
                        for n, s, c, t in merged]}


def _patches_from_dict(text: str) -> list[tuple[str, str, list[str]]]:
    """Read the boundary{} block: name → (type, which block faces)."""
    import re
    m = re.search(r"boundary\s*\((.*?)\n\);", text, re.S)
    if not m:
        return [("walls", "wall", ["xmin", "xmax", "ymin", "ymax", "zmin", "zmax"])]
    body = m.group(1)
    out = []
    for pm in re.finditer(r"(\w+)\s*\{(.*?)\}", body, re.S):
        name, chunk = pm.group(1), pm.group(2)
        kind = (re.search(r"type\s+(\w+)\s*;", chunk) or [None, "patch"])[1] \
            if re.search(r"type\s+(\w+)\s*;", chunk) else "patch"
        faces = re.findall(r"\(([\d\s]+)\)", chunk)
        keys = []
        FACEMAP = {
            frozenset({0, 4, 7, 3}): "xmin", frozenset({1, 2, 6, 5}): "xmax",
            frozenset({0, 1, 5, 4}): "ymin", frozenset({3, 7, 6, 2}): "ymax",
            frozenset({0, 3, 2, 1}): "zmin", frozenset({4, 5, 6, 7}): "zmax",
        }
        for f in faces:
            idx = frozenset(int(x) for x in f.split())
            if idx in FACEMAP:
                keys.append(FACEMAP[idx])
        out.append((name, kind, keys))
    return out


def _write_polymesh(dir_: Path, points, faces, owner, neigh, patches, n_internal):
    dir_.mkdir(parents=True, exist_ok=True)

    def header(obj: str, note: str) -> str:
        return (f"/*--------------------------------*- C++ -*----------------------------------*\\\n"
                f"| =========                 |                                                 |\n"
                f"| \\\\      /  F ield         | FoamFlow Studio demo mesher — {note}\n"
                f"|  \\\\    /   O peration     | OpenFOAM v14 format                             |\n"
                f"|   \\\\  /    A nd           |                                                 |\n"
                f"|    \\\\/     M anipulation  |                                                 |\n"
                f"\\*---------------------------------------------------------------------------*/\n"
                f"FoamFile\n{{\n    version     2.0;\n    format      ascii;\n"
                f"    class       {('vectorField' if obj == 'points' else 'faceList' if obj == 'faces' else 'labelList')};\n"
                f"    note        \"{note}\";\n    location    \"constant/polyMesh\";\n"
                f"    object      {obj};\n}}\n\n")

    (dir_ / "points").write_text(header("points", "demo mesher") + f"{len(points)}\n(\n"
                                  + "".join(f"({' '.join(f'{v:.10g}' for v in p)})\n" for p in points)
                                  + ")\n")
    (dir_ / "faces").write_text(header("faces", "demo mesher") + f"{len(faces)}\n(\n"
                                 + "".join(f"{len(f)}({' '.join(str(i) for i in f)})\n" for f in faces)
                                 + ")\n")
    (dir_ / "owner").write_text(header("owner", "demo mesher") + f"{len(owner)}\n(\n"
                                 + "".join(f"{o}\n" for o in owner) + ")\n")
    (dir_ / "neighbour").write_text(header("neighbour", "demo mesher") + f"{len(neigh)}\n(\n"
                                    + "".join(f"{n}\n" for n in neigh) + ")\n")
    b = header("boundary", "demo mesher") + f"{len(patches)}\n(\n"
    for name, start, count, kind in patches:
        b += f"    {name}\n    {{\n        type {kind};\n"
        b += f"        nFaces {count};\n        startFace {start};\n    }}\n"
    b += ")\n"
    (dir_ / "boundary").write_text(b)


def demo_snappy(case: str, domain: G.Domain, level: int = 2) -> dict:
    """Explain, honestly, what snappy would do — and check the surfaces it needs."""
    d = case_dir(case)
    surfaces = sorted((d / "constant" / "triSurface").glob("*.stl"))
    est = G.estimate_snappy(domain, level)
    stats = []
    for f in surfaces:
        try:
            stats.append({"file": f.name, **{k: v for k, v in G.stl_stats(G.read_stl(f)).items()
                                             if k in ("triangles", "area", "volume", "watertight")}})
        except G.GeometryError as exc:
            stats.append({"file": f.name, "error": str(exc)})
    return {"demo": True, "level": level, "estimate": est, "surfaces": stats,
            "blockMeshDict": (d / "system" / "blockMeshDict").exists(),
            "snappyHexMeshDict": (d / "system" / "snappyHexMeshDict").exists(),
            "note": ("system/snappyHexMeshDict and the STL surfaces are written and can be "
                     "run the moment OpenFOAM is installed; the cell counts are estimates "
                     "from the same mesh plan the GUI shows everywhere")}


# ---------------------------------------------------------------------------
# mesh quality: what checkMesh would say, computed from the polyMesh itself
# ---------------------------------------------------------------------------
def mesh_quality(case: str) -> dict:
    """Non-orthogonality, skewness, aspect ratio and volume spread.

    Computed from the same polyMesh the solver will use, so it works for a real
    ``blockMesh``/``snappyHexMesh`` result *and* for the demo mesher.  The
    thresholds are the ones ``checkMesh`` flags.
    """
    import numpy as np
    from . import dumps

    d = case_dir(case)
    mesh = dumps.load_mesh(d)
    owner = mesh["owner"].astype(np.int64)
    neigh = mesh["neighbour"].astype(np.int64)
    centres = mesh["cellCentres"]
    areas = mesh["faceAreas"]
    face_centres = mesh["faceCentres"]
    n_int = int(neigh.size)
    out: dict = {"cells": mesh["nCells"], "faces": mesh["nFaces"],
                 "points": mesh["nPoints"], "internalFaces": n_int,
                 "patches": mesh["patches"]}
    if n_int == 0:
        out.update({"ok": False, "problems": ["the mesh has no internal faces — "
                                              "it is a single cell in at least one direction"]})
        return out
    o = owner[:n_int]
    n = neigh[:n_int]
    d_vec = centres[n] - centres[o]                    # owner → neighbour
    dn = np.linalg.norm(d_vec, axis=1)
    dn[dn == 0] = 1e-30
    S = areas[:n_int]
    Sn = np.linalg.norm(S, axis=1)
    Sn[Sn == 0] = 1e-30
    cos_theta = np.abs((S * d_vec).sum(axis=1)) / (Sn * dn)
    non_ortho = np.degrees(np.arccos(np.clip(cos_theta, -1, 1)))

    # skewness: how far the face centre sits from the line between cell centres
    t = ((face_centres[:n_int] - centres[o]) * d_vec).sum(axis=1) / (dn ** 2)
    closest = centres[o] + d_vec * t[:, None]
    skew = np.linalg.norm(face_centres[:n_int] - closest, axis=1) / dn

    vols = mesh["cellVolumes"]
    pos = vols[vols > 0]
    ratio = float(pos.max() / pos.min()) if pos.size else float("inf")
    lo, hi = mesh["bounds"]
    ext = [float(hi[i] - lo[i]) for i in range(3)]
    mean_h = float(pos.mean() ** (1 / 3)) if pos.size else 0.0
    resolution = int(round(max(ext) / mean_h)) if mean_h else 0

    out.update({
        "maxNonOrtho": round(float(non_ortho.max()), 2),
        "avgNonOrtho": round(float(non_ortho.mean()), 2),
        "maxSkewness": round(float(skew.max()), 3),
        "minVolume": float(pos.min()) if pos.size else 0.0,
        "maxVolume": float(pos.max()) if pos.size else 0.0,
        "volumeRatio": round(ratio, 2),
        "meanCellSize": round(mean_h, 6),
        "cellsAcross": resolution,
        # checkMesh's own limits
        "limits": {"nonOrtho": 70, "skewness": 4, "volumeRatio": 1e6},
    })
    problems = []
    if out["maxNonOrtho"] > 70:
        problems.append(f"non-orthogonality {out['maxNonOrtho']}° > 70°: fvSchemes "
                        "needs a non-orthogonal corrector, or the mesh needs fixing")
    if out["maxSkewness"] > 4:
        problems.append(f"skewness {out['maxSkewness']} > 4: interpolation will be poor")
    if ratio > 1e3:
        problems.append(f"cell volume spread {ratio:,.0f}: refine more evenly")
    out["ok"] = not problems
    out["problems"] = problems or ["nothing to fix: non-orthogonality, skewness and "
                                   "volume spread are inside checkMesh's limits"]
    return out
