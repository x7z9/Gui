"""
FoamFlow Studio — geometry: descriptions, generators, previews and the bridge to
real CAD / STL files.

Everything here works on a *description* of a domain — a rectangle, a cylinder, a
sphere, a boolean combination of those, or an imported STL — and can:

* ``to_stl()``   turn it into a watertight triangulated surface (for snappyHexMesh,
                for the 3-D preview, and for download);
* ``to_blockmesh()`` emit a real ``system/blockMeshDict`` (backdrop + refinement
                boxes for snappyHexMesh, or a pure block mesh for the built-in
                generator);
* ``voxelise()`` fill a structured grid with inside/outside, which is what the
                auto-suggestion engine uses to judge resolution, aspect ratio
                and cell count *before* a single cell is really built;
* ``estimate()`` predict the snappyHexMesh cell count and the time it will take.

The point is that the user never edits a dictionary to try a shape: they pick a
shape in the GUI, see it in 3-D, get told what mesh settings will survive, and
only then is a real dictionary written.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

try:                                    # numpy is optional everywhere else
    import numpy as np
    HAVE_NUMPY = True
except Exception:                       # pragma: no cover
    np = None
    HAVE_NUMPY = False


class GeometryError(ValueError):
    """Bad shape description, or an STL that cannot be read."""


# ---------------------------------------------------------------------------
# descriptions
# ---------------------------------------------------------------------------
SHAPES = ("box", "cylinder", "sphere", "cone", "plate", "torus")

PRIMITIVES = {
    "box": {"help": "a box, given by its two opposite corners",
            "fields": {"min": [0, 0, 0], "max": [1, 1, 0.1]}},
    "cylinder": {"help": "a cylinder from p1 to p2 with radius r",
                 "fields": {"p1": [0, 0, 0], "p2": [0.3, 0.3, 0], "r": 0.05}},
    "sphere": {"help": "a sphere at centre with radius r",
               "fields": {"c": [0.5, 0.5, 0.05], "r": 0.15}},
    "cone": {"help": "a cone/tapered cylinder between two radii",
             "fields": {"p1": [0, 0, 0], "p2": [0, 0, 0.2], "r1": 0.1, "r2": 0.02}},
    "plate": {"help": "a flat plate: useful as a triSurface obstacle",
              "fields": {"c": [0.5, 0.5, 0.05], "size": [0.2, 0.1, 0.01],
                         "angle": 0}},
    "torus": {"help": "a torus (ring), for wake and heat-exchanger exercises",
              "fields": {"c": [0.5, 0.5, 0.05], "R": 0.15, "r": 0.03}},
}

VOXEL_BUDGET = 220_000          # voxels the preview/estimate may allocate


def _v(v, n=3, default=0.0) -> list[float]:
    if v is None:
        return [default] * n
    if isinstance(v, (int, float)):
        return [float(v)] * n
    out = [float(x) for x in list(v)[:n]]
    return out + [default] * (n - len(out))


@dataclass
class Shape:
    """One primitive, plus how it combines with the shapes before it."""

    kind: str
    params: dict = field(default_factory=dict)
    op: str = "add"                  # add | subtract | intersect
    name: str = ""

    def __post_init__(self) -> None:
        self.kind = str(self.kind or "box").lower()
        if self.kind not in PRIMITIVES:
            raise GeometryError(f"unknown shape {self.kind!r}; known: {', '.join(SHAPES)}")
        if self.op not in ("add", "subtract", "intersect"):
            raise GeometryError(f"unknown boolean operation {self.op!r}")
        if not self.name:
            self.name = f"{self.kind}{abs(hash(json.dumps([self.kind, self.params], default=str))) % 1000:03d}"

    # -- helpers -----------------------------------------------------------
    def bbox(self) -> tuple[list[float], list[float]]:
        p = self.params
        k = self.kind
        if k in ("box", "plate"):
            if k == "box":
                a, b = _v(p.get("min")), _v(p.get("max"))
                lo = [min(a[i], b[i]) for i in range(3)]
                hi = [max(a[i], b[i]) for i in range(3)]
                return lo, hi
            c, sz = _v(p.get("c")), _v(p.get("size"), default=0.1)
            rx = math.hypot(sz[0], sz[1]) / 2          # the plate may be rotated
            rz = max(sz[2], 1e-4) / 2
            return ([c[0] - rx, c[1] - rx, c[2] - rz],
                    [c[0] + rx, c[1] + rx, c[2] + rz])
        if k == "sphere":
            c, r = _v(p.get("c")), float(p.get("r", 0.1))
            return [c[i] - r for i in range(3)], [c[i] + r for i in range(3)]
        if k == "torus":
            c = _v(p.get("c"))
            R, r = float(p.get("R", 0.15)), float(p.get("r", 0.03))
            return [c[i] - (R + r) for i in range(3)], [c[i] + (R + r) for i in range(3)]
        if k == "cylinder":
            a, b, r = _v(p.get("p1")), _v(p.get("p2")), float(p.get("r", 0.05))
            return ([min(a[i], b[i]) - r for i in range(3)],
                    [max(a[i], b[i]) + r for i in range(3)])
        # cone
        a, b = _v(p.get("p1")), _v(p.get("p2"))
        r = max(float(p.get("r1", 0.1)), float(p.get("r2", 0.02)))
        return ([min(a[i], b[i]) - r for i in range(3)],
                [max(a[i], b[i]) + r for i in range(3)])

    def to_json(self) -> dict:
        return {"kind": self.kind, "params": self.params, "op": self.op, "name": self.name}

    @staticmethod
    def from_json(d: dict) -> "Shape":
        return Shape(kind=d.get("kind", "box"), params=d.get("params") or {},
                     op=d.get("op", "add"), name=d.get("name") or "")

    # -- geometry ----------------------------------------------------------
    def contains(self, X, Y, Z):
        """Inside test on coordinate grids (numpy)."""
        p = self.params
        k = self.kind
        if k == "box":
            lo, hi = self.bbox()
            return ((X >= lo[0]) & (X <= hi[0]) & (Y >= lo[1]) & (Y <= hi[1])
                    & (Z >= lo[2]) & (Z <= hi[2]))
        if k == "sphere":
            c = _v(p.get("c")); r = float(p.get("r", 0.1))
            return (X - c[0]) ** 2 + (Y - c[1]) ** 2 + (Z - c[2]) ** 2 <= r * r
        if k == "cylinder":
            a = np.array(_v(p.get("p1"))); b = np.array(_v(p.get("p2")))
            r = float(p.get("r", 0.05))
            axis = b - a
            L2 = float(axis @ axis) or 1e-12
            P = np.stack([X - a[0], Y - a[1], Z - a[2]], axis=-1)
            t = (P @ axis) / L2
            radial = P - t[..., None] * axis
            return (t >= 0) & (t <= 1) & ((radial ** 2).sum(-1) <= r * r)
        if k == "cone":
            a = np.array(_v(p.get("p1"))); b = np.array(_v(p.get("p2")))
            r1, r2 = float(p.get("r1", 0.1)), float(p.get("r2", 0.02))
            axis = b - a
            L2 = float(axis @ axis) or 1e-12
            P = np.stack([X - a[0], Y - a[1], Z - a[2]], axis=-1)
            t = np.clip((P @ axis) / L2, 0, 1)
            radial = np.sqrt(((P - t[..., None] * axis) ** 2).sum(-1))
            return (t >= 0) & (t <= 1) & (radial <= r1 + (r2 - r1) * t)
        if k == "torus":
            c = _v(p.get("c"))
            R, r = float(p.get("R", 0.15)), float(p.get("r", 0.03))
            q = np.sqrt((X - c[0]) ** 2 + (Y - c[1]) ** 2) - R
            return q ** 2 + (Z - c[2]) ** 2 <= r * r
        if k == "plate":
            c = _v(p.get("c")); s = _v(p.get("size"), default=0.1)
            ang = math.radians(float(p.get("angle", 0) or 0))
            dx, dy, dz = X - c[0], Y - c[1], Z - c[2]
            u = dx * math.cos(ang) + dy * math.sin(ang)
            v = -dx * math.sin(ang) + dy * math.cos(ang)
            return ((np.abs(u) <= s[0] / 2) & (np.abs(v) <= s[1] / 2)
                    & (np.abs(dz) <= max(s[2], 1e-6) / 2))
        raise GeometryError(f"cannot test {k}")

    # -- triangles ---------------------------------------------------------
    def triangles(self, quality: int = 24) -> "np.ndarray":
        """Return an (n, 3, 3) array of triangles describing the surface."""
        _need_numpy()
        k = self.kind
        p = self.params
        if k == "box":
            lo, hi = self.bbox()
            x0, y0, z0 = lo
            x1, y1, z1 = hi
            v = np.array([[x0, y0, z0], [x1, y0, z0], [x1, y1, z0], [x0, y1, z0],
                          [x0, y0, z1], [x1, y0, z1], [x1, y1, z1], [x0, y1, z1]], float)
            quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
                     (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
            tris = []
            for a, b, c, d in quads:
                tris += [[v[a], v[b], v[c]], [v[a], v[c], v[d]]]
            return np.array(tris, float)
        if k == "plate":
            c = np.array(_v(p.get("c"))); s = _v(p.get("size"), default=0.1)
            ang = math.radians(float(p.get("angle", 0) or 0))
            R = np.array([[math.cos(ang), -math.sin(ang), 0],
                          [math.sin(ang), math.cos(ang), 0], [0, 0, 1]])
            corners = []
            for sx, sy, sz in ((-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
                               (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)):
                local = np.array([sx * s[0] / 2, sy * s[1] / 2, sz * max(s[2], 1e-4) / 2])
                corners.append(c + R @ local)
            v = np.array(corners)
            quads = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4),
                     (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)]
            tris = []
            for a, b, cc, d in quads:
                tris += [[v[a], v[b], v[cc]], [v[a], v[cc], v[d]]]
            return np.array(tris, float)
        if k in ("cylinder", "cone"):
            a = np.array(_v(p.get("p1"))); b = np.array(_v(p.get("p2")))
            r1 = float(p.get("r", p.get("r1", 0.05)))
            r2 = float(p.get("r2", r1)) if k == "cone" else r1
            axis = b - a
            L = float(np.linalg.norm(axis)) or 1e-9
            ez = axis / L
            tmp = np.array([0, 0, 1.0]) if abs(ez[2]) < 0.9 else np.array([1.0, 0, 0])
            ex = np.cross(ez, tmp); ex /= (np.linalg.norm(ex) or 1.0)
            ey = np.cross(ez, ex)
            n = max(8, int(quality))
            ang = np.linspace(0, 2 * math.pi, n, endpoint=False)
            ring = lambda base, r: (base[None, :] + r * (np.cos(ang)[:, None] * ex
                                                        + np.sin(ang)[:, None] * ey))
            A, B = ring(a, r1), ring(b, r2)
            tris = []
            for i in range(n):
                j = (i + 1) % n
                tris += [[A[i], A[j], B[j]], [A[i], B[j], B[i]]]
            ca, cb = a.mean() if False else a, b
            for i in range(n):
                j = (i + 1) % n
                tris += [[ca, A[j], A[i]], [cb, B[i], B[j]]]
            return np.array(tris, float)
        if k == "sphere":
            c = np.array(_v(p.get("c"))); r = float(p.get("r", 0.1))
            nu = max(8, int(quality)); nv = max(6, int(quality * 0.7))
            th = np.linspace(0, math.pi, nv + 1)
            ph = np.linspace(0, 2 * math.pi, nu + 1)
            T, P = np.meshgrid(th, ph, indexing="ij")
            pts = np.stack([np.sin(T) * np.cos(P), np.sin(T) * np.sin(P), np.cos(T)], -1)
            pts = c[None, None, :] + r * pts
            tris = []
            for i in range(nv):
                for j in range(nu):
                    p00, p01 = pts[i, j], pts[i, j + 1]
                    p10, p11 = pts[i + 1, j], pts[i + 1, j + 1]
                    tris += [[p00, p10, p11], [p00, p11, p01]]
            return np.array(tris, float)
        if k == "torus":
            c = np.array(_v(p.get("c")))
            R, r = float(p.get("R", 0.15)), float(p.get("r", 0.03))
            nu = max(12, int(quality)); nv = max(8, int(quality * 0.6))
            u = np.linspace(0, 2 * math.pi, nu, endpoint=False)
            vv = np.linspace(0, 2 * math.pi, nv, endpoint=False)
            U, V = np.meshgrid(u, vv, indexing="ij")
            X = c[0] + (R + r * np.cos(V)) * np.cos(U)
            Y = c[1] + (R + r * np.cos(V)) * np.sin(U)
            Z = c[2] + r * np.sin(V)
            pts = np.stack([X, Y, Z], -1)
            tris = []
            for i in range(nu):
                for j in range(nv):
                    i2, j2 = (i + 1) % nu, (j + 1) % nv
                    tris += [[pts[i, j], pts[i2, j], pts[i2, j2]],
                             [pts[i, j], pts[i2, j2], pts[i, j2]]]
            return np.array(tris, float)
        raise GeometryError(f"cannot triangulate {k}")


def _need_numpy() -> None:
    if not HAVE_NUMPY:
        raise GeometryError("geometry needs numpy — pip install python3-numpy "
                            "(or the [full] extras)")


# ---------------------------------------------------------------------------
# domains (a backdrop box + a set of shapes that are cut out / added)
# ---------------------------------------------------------------------------
@dataclass
class Domain:
    """The fluid region: a background box, then shapes applied in order."""

    backdrop: tuple[list[float], list[float]] = field(
        default_factory=lambda: ([0, 0, 0], [1, 1, 0.1]))
    shapes: list[Shape] = field(default_factory=list)
    name: str = "domain"

    @staticmethod
    def from_json(d: dict) -> "Domain":
        lo = _v((d.get("backdrop") or {}).get("min", [0, 0, 0]))
        hi = _v((d.get("backdrop") or {}).get("max", [1, 1, 0.1]))
        shapes = [Shape.from_json(s) for s in (d.get("shapes") or [])]
        return Domain(backdrop=(lo, hi), shapes=shapes, name=d.get("name") or "domain")

    def to_json(self) -> dict:
        lo, hi = self.backdrop
        return {"name": self.name, "backdrop": {"min": lo, "max": hi},
                "shapes": [s.to_json() for s in self.shapes]}

    # -- sanity ------------------------------------------------------------
    def validate(self) -> list[str]:
        problems: list[str] = []
        lo, hi = self.backdrop
        ext = [hi[i] - lo[i] for i in range(3)]
        if min(ext) <= 0:
            problems.append("the backdrop has a zero or negative extent")
        if ext[2] <= 0:
            problems.append("the backdrop needs a thickness in z (even for 2-D: use 0.1)")
        for s in self.shapes:
            slo, shi = s.bbox()
            if any(shi[i] < lo[i] or slo[i] > hi[i] for i in range(3)):
                problems.append(f"{s.name} lies completely outside the backdrop")
        if not any(s.op == "add" for s in self.shapes):
            problems.append("no obstacle: every shape is a subtraction, so the fluid is just a box")
        return problems

    def obstacle_shapes(self) -> list[Shape]:
        return [s for s in self.shapes if s.op != "subtract"]

    def to_stl(self, path: Path) -> dict:
        """Write the *obstacle* surfaces as ASCII STL (what snappyHexMesh eats)."""
        _need_numpy()
        solids = []
        for s in self.obstacle_shapes():
            tris = s.triangles()
            if s.op == "subtract":
                tris = tris[:, ::-1]
            solids.append((s.name, tris))
        if not solids:
            raise GeometryError("there is no obstacle to write — add a box, cylinder or sphere")
        lines = []
        for name, tris in solids:
            lines.append(f"solid {re.sub(r'[^A-Za-z0-9_.-]', '_', name)}")
            for tri in tris:
                a, b, c = tri
                n = np.cross(b - a, c - a)
                ln = float(np.linalg.norm(n)) or 1.0
                n = n / ln
                lines.append(f"  facet normal {n[0]:.6g} {n[1]:.6g} {n[2]:.6g}")
                lines.append("    outer loop")
                for v in (a, b, c):
                    lines.append(f"      vertex {v[0]:.6g} {v[1]:.6g} {v[2]:.6g}")
                lines.append("    endloop")
                lines.append("  endfacet")
            lines.append(f"endsolid {re.sub(r'[^A-Za-z0-9_.-]', '_', name)}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n")
        tri_count = sum(len(t) for _, t in solids)
        area = sum(float(np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])).sum() / 2)
                   for _, t in solids)
        return {"file": str(path), "triangles": tri_count,
                "area": round(area, 6), "solids": [n for n, _ in solids]}


def read_stl(path: Path) -> "np.ndarray":
    """Read binary or ASCII STL into (n, 3, 3) triangles."""
    _need_numpy()
    raw = path.read_bytes()
    if len(raw) >= 84:
        n = int.from_bytes(raw[80:84], "little")
        if 84 + n * 50 == len(raw) and n > 0:          # binary
            arr = np.frombuffer(raw, dtype=np.uint8, offset=84).reshape(n, 50)
            f = arr[:, 12:48].copy().view("<f4").reshape(n, 3, 3).astype(float)
            return f
    tris, cur = [], []
    for line in raw.decode("utf-8", "replace").splitlines():
        tok = line.strip().split()
        if len(tok) == 4 and tok[0] == "vertex":
            cur.append([float(tok[1]), float(tok[2]), float(tok[3])])
            if len(cur) == 3:
                tris.append(cur)
                cur = []
    if not tris:
        raise GeometryError("this STL has no triangles (corrupt, or not an STL at all)")
    return np.array(tris, float)


def stl_stats(tris: "np.ndarray") -> dict:
    lo = tris.reshape(-1, 3).min(axis=0)
    hi = tris.reshape(-1, 3).max(axis=0)
    normal = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    area = float(np.linalg.norm(normal, axis=1).sum() / 2)
    vol = float(np.einsum("ij,ij->i", tris[:, 0], np.cross(tris[:, 1], tris[:, 2])).sum() / 6)
    return {"triangles": int(len(tris)), "bounds": [lo.tolist(), hi.tolist()],
            "extent": (hi - lo).tolist(), "area": round(area, 6),
            "volume": round(abs(vol), 6),
            "watertight": bool(abs(vol) > 1e-12)}


# ---------------------------------------------------------------------------
# voxel model: the cheap, honest way to predict a snappyHexMesh result
# ---------------------------------------------------------------------------
def voxelise(domain: Domain, max_cells: int = VOXEL_BUDGET) -> dict:
    """Fill a structured grid with fluid/obstacle flags.

    The grid is sized so that the longest backdrop axis gets ~``n`` samples and
    the total stays inside ``max_cells``; the same grid is then used by
    ``estimate()`` to count real cells at a candidate refinement level.
    """
    _need_numpy()
    lo, hi = domain.backdrop
    ext = np.array(hi, float) - np.array(lo, float)
    lo = np.array(lo, float)
    longest = float(ext.max()) or 1.0
    target = int(round((max_cells / max(1e-9, float(np.prod(ext / longest)))) ** (1 / 3)))
    target = max(16, min(140, target))
    dims = [max(2, int(round(target * e / longest))) for e in ext]
    xs = lo[0] + (np.arange(dims[0]) + 0.5) * ext[0] / dims[0]
    ys = lo[1] + (np.arange(dims[1]) + 0.5) * ext[1] / dims[1]
    zs = lo[2] + (np.arange(dims[2]) + 0.5) * ext[2] / dims[2]
    X, Y, Z = np.meshgrid(xs, ys, zs, indexing="ij")
    fluid = np.ones(X.shape, bool)
    obstacle = np.zeros(X.shape, bool)
    for s in domain.shapes:
        inside = s.contains(X, Y, Z)
        if s.op == "subtract":
            fluid &= ~inside
            obstacle |= inside
        elif s.op == "intersect":
            fluid &= inside
        else:                                   # add: a solid obstacle in the fluid
            fluid &= ~inside
            obstacle |= inside
    cell = float(np.prod(ext / np.array(dims)))
    fluid_cells = int(fluid.sum())
    return {"dims": [int(d) for d in dims], "fluid": fluid, "obstacle": obstacle,
            "lo": lo, "ext": ext, "voxelVolume": float(cell),
            "fluidVolume": round(fluid_cells * cell, 8),
            "solidVolume": round(int(obstacle.sum()) * cell, 8),
            "fluidVoxels": fluid_cells, "solidVoxels": int(obstacle.sum())}


def refinement_boxes(domain: Domain, level: int) -> list[dict]:
    """The boxes snappy will refine around each obstacle (padded by 25%)."""
    lo, hi = domain.backdrop
    out = []
    for s in domain.obstacle_shapes():
        slo, shi = s.bbox()
        pad = [max(0.02 * (hi[i] - lo[i]), 0.25 * (shi[i] - slo[i])) for i in range(3)]
        bl = [max(lo[i], slo[i] - pad[i]) for i in range(3)]
        bh = [min(hi[i], shi[i] + pad[i]) for i in range(3)]
        if all(bh[i] > bl[i] for i in range(3)):
            out.append({"min": bl, "max": bh, "level": int(level)})
    return out


def default_budget(domain: Domain) -> int:
    """How many cells this machine should be asked for, by dimensionality.

    A 2-D case (one cell thick) is nearly free, so allow 2 M cells; a 3-D case on
    an 8 GB laptop should stay near 600 k.  The user can override it in the UI.
    """
    lo, hi = domain.backdrop
    ext = sorted((hi[i] - lo[i] for i in range(3)))
    flat = ext[0] <= 0.02 * max(ext[1], ext[2])
    return 2_000_000 if flat else 600_000


def mesh_plan(domain: Domain, *, level: int = 2, budget: int | None = None,
              snappy: bool = True) -> dict:
    """ONE model of the mesh, used by every page that talks about cell counts.

    Returns the backdrop cell size, the block divisions, the cell count before
    refinement and the cell count after it.  Everything in the GUI reads these
    fields, so the solver page, the mesher preview and the estimate can never
    disagree about how many cells a case has.
    """
    _need_numpy()
    if budget is None:
        budget = default_budget(domain)
    vox = voxelise(domain)
    lo, hi = domain.backdrop
    ext = np.array(hi, float) - np.array(lo, float)
    vox_size = float(ext.max()) / max(1, vox["dims"][[0, 1, 2][int(np.argmax(ext))]])
    smallest = _smallest_feature(domain, vox_size)

    # 1/3 of the smallest feature; never finer than 1/260 of the longest side
    cell = max(smallest / 3.0, float(ext.max()) / 260.0)
    boxes = refinement_boxes(domain, level) if snappy else []
    # fraction of the backdrop that snappy refines (boxes may overlap: sum of
    # volumes, clipped to the box, is an upper bound and that is the safe side)
    ref_frac = 0.0
    if boxes:
        total = float(np.prod(ext))
        vol = sum(max(0.0, float(np.prod(np.array(b["max"]) - np.array(b["min"]))))
                  for b in boxes)
        ref_frac = min(1.0, vol / max(total, 1e-12))

    def counts(c: float) -> tuple[int, int]:
        div = [max(1, int(round(e / c))) for e in ext]
        base = div[0] * div[1] * div[2]
        refined = base * (1.0 + ref_frac * (8.0 ** level - 1.0))
        return base, int(round(refined))

    base, refined = counts(cell)
    while refined > budget and level > 0:       # give up a refinement level first
        level -= 1
        boxes = refinement_boxes(domain, level)
        total = float(np.prod(ext))
        ref_frac = min(1.0, sum(max(0.0, float(np.prod(np.array(b["max"]) - np.array(b["min"]))))
                               for b in boxes) / max(total, 1e-12))
        base, refined = counts(cell)
    # Deliberately do NOT coarsen past the resolution rule: a mesh too coarse for
    # the geometry is not "within budget", it is wrong.  Report the overrun and let
    # the caller raise the budget (or the user lower the level).
    over_budget = refined > budget
    div = [max(1, int(round(e / cell))) for e in ext]
    return {"cellSize": round(float(cell), 8), "divisions": [int(v) for v in div],
            "baseCells": int(base), "estimatedCells": int(refined),
            "level": int(level), "boxCount": len(boxes),
            "refinedFraction": round(float(ref_frac), 4),
            "smallestFeature": round(float(smallest), 8), "budget": int(budget),
            "voxelDims": [int(v) for v in vox["dims"]],
            "fluidVolume": float(vox["fluidVolume"]),
            "solidVolume": float(vox["solidVolume"]), "snappy": bool(snappy),
            "overBudget": bool(over_budget)}


def auto_suggest(domain: Domain, *, level: int | None = None,
                 max_cells: int | None = None, flow_speed: float = 1.0,
                 kinematic_viscosity: float = 1e-5, target_yplus: float = 1.0,
                 snappy: bool = True) -> dict:
    """Recommend mesh settings for this geometry, and explain every number.

    The rules are the ones a CFD engineer applies by hand:

    * resolve the *smallest gap* with at least ~3 cells, so take the backdrop cell
      size from a voxel model of the geometry;
    * keep the total cell count inside ``max_cells`` (a laptop budget by default);
    * snappyHexMesh refines the boxes around the obstacles 4× per level → the
      estimate accounts for the refined volume, not the whole box;
    * first-layer thickness from a flat-plate skin-friction correlation, so y⁺ is
      in the right ballpark for the chosen wall treatment.
    """
    _need_numpy()
    if max_cells is None:
        max_cells = default_budget(domain)
    plan = mesh_plan(domain, level=(2 if level is None else int(level)),
                     budget=max_cells, snappy=snappy)
    cell = plan["cellSize"]
    ext = plan["divisions"]
    smallest = plan["smallestFeature"]

    L = float(max(hi - lo for lo, hi in zip(domain.backdrop[0], domain.backdrop[1])))
    U = max(1e-6, float(flow_speed))
    nu = max(1e-12, float(kinematic_viscosity))
    Re = U * L / nu
    Cf = 0.025 * Re ** -0.2
    u_tau = U * math.sqrt(Cf / 2.0)
    y1 = target_yplus * nu / max(u_tau, 1e-12)
    n_cells = int(plan["estimatedCells"])
    per_core = 30_000
    recommendations = [
        {"name": "backdrop cell size", "value": round(cell, 6),
         "why": f"the smallest detail is {smallest:.4g} m; ~3 cells across it means "
                f"{smallest / 3:.4g} m, capped so the backdrop stays small"},
        {"name": "backdrop divisions", "value": ext,
         "why": "extent ÷ cell size, rounded — exactly what blockMeshDict gets"},
        {"name": "refinement level", "value": plan["level"],
         "why": (f"each level halves the cell and multiplies the count by 8; around "
                 f"{plan['refinedFraction'] * 100:.0f}% of the box is refined ⇒ "
                 f"≈{n_cells:,} cells") if snappy else "no cut-out: one uniform block"},
        {"name": "cells (estimated)", "value": n_cells,
         "why": f"budget {max_cells:,}; at ~{per_core:,} cells/s on one core that is "
                f"≈{max(1, n_cells // per_core)} s per iteration"},
        {"name": "first-layer thickness", "value": round(y1, 8),
         "why": f"target y⁺ {target_yplus:g} at U={U:g} m/s, ν={nu:g} m²/s "
                f"(Re≈{Re:,.0f}): τ_w from Cf = 0.025·Re^-0.2"},
        {"name": "layers", "value": 5 if target_yplus > 5 else 3,
         "why": "5 layers suits a wall function; 3 is enough for y⁺ ≈ 1 with a "
                "low-Re model"},
    ]
    return {"level": plan["level"], "backdropCellSize": round(float(cell), 6),
            "divisions": [int(v) for v in ext], "estimatedCells": int(n_cells),
            "budget": int(max_cells),
            "yPlus": float(target_yplus), "firstLayer": round(float(y1), 8),
            "reynolds": round(float(Re), 1), "voxelDims": plan["voxelDims"],
            "fluidVolume": plan["fluidVolume"], "solidVolume": plan["solidVolume"],
            "smallestFeature": round(float(smallest), 6), "plan": plan,
            "recommendations": recommendations,
            "warnings": _mesh_warnings(domain, cell, smallest, n_cells, max_cells)
    + ([f"the estimate ({n_cells:,} cells) is above the {max_cells:,} budget: "
        f"lower the refinement level to {max(0, plan['level'] - 1)}, enlarge the "
        f"backdrop, or raise the budget if you have the RAM"]
       if plan.get("overBudget") else []),
    "overBudget": plan.get("overBudget", False)}


def _smallest_feature(domain: Domain, vox_size: float) -> float:
    """Thinnest thing the mesh has to resolve (from the voxel model)."""
    _need_numpy()
    sizes = []
    for s in domain.shapes:
        slo, shi = s.bbox()
        sizes.append(min(shi[i] - slo[i] for i in range(3)))
        if s.kind == "cylinder":
            sizes.append(2 * float(s.params.get("r", 0.05)))
        if s.kind == "cone":
            sizes.append(2 * min(float(s.params.get("r1", 0.1)),
                                 float(s.params.get("r2", 0.02))))
        if s.kind == "sphere":
            sizes.append(2 * float(s.params.get("r", 0.1)))
        if s.kind == "torus":
            sizes.append(2 * float(s.params.get("r", 0.03)))
    sizes = [x for x in sizes if x and x > 0]
    if not sizes:
        lo, hi = domain.backdrop
        return min(hi[i] - lo[i] for i in range(3)) / 4
    return max(vox_size * 1.5, min(sizes))


def _mesh_warnings(domain: Domain, cell: float, smallest: float,
                   est: int, budget: int) -> list[str]:
    out = []
    lo, hi = domain.backdrop
    ext = [hi[i] - lo[i] for i in range(3)]
    thin = int(min(range(3), key=lambda k: ext[k]))
    flow = [ext[k] for k in range(3) if k != thin]
    # a flat plate case is *meant* to be flat: measure aspect among the flow axes
    flat = ext[thin] <= 0.02 * max(flow)
    aspect = (max(flow) / max(1e-12, min(flow))) if flat else (max(ext) / max(1e-12, min(ext)))
    if aspect > 60 and not flat:
        out.append(f"the backdrop is {aspect:.0f}:1 — a very flat box meshes awkwardly; "
                   "keep z at about 5–10% of the length")
    if smallest / cell < 3:
        out.append(f"the thinnest feature ({smallest:.4g} m) is only "
                   f"{smallest / cell:.1f} cells wide at this size — snappy will "
                   "either drop it or spend a long time on it")
    if est > budget:
        out.append(f"≈{est:,} cells exceeds the {budget:,} budget")
    for s in domain.shapes:
        if s.op == "subtract" and s.kind in ("cylinder", "sphere"):
            r = float(s.params.get("r", 0.05))
            if r / cell < 4:
                out.append(f"{s.name} is a hole of radius {r:g} m — under 4 cells "
                           "across, the hole will not be round")
    if not out:
        out.append("nothing obvious to fix: resolution, aspect ratio and cell count "
                   "are all inside the usual rules of thumb")
    return out


def estimate_snappy(domain: Domain, level: int = 2,
                    cells_budget: int = 2_000_000) -> dict:
    """How many cells would snappyHexMesh produce, and how long would it take?

    Uses ``mesh_plan`` — the same numbers the GUI shows everywhere — so a user
    cannot be told 70k cells on one page and 12M on another.
    """
    plan = mesh_plan(domain, level=level, budget=10 ** 12)
    vox = voxelise(domain)
    fluid_frac = vox["fluidVoxels"] / max(1, vox["fluidVoxels"] + vox["solidVoxels"])
    cells = int(plan["estimatedCells"] * fluid_frac)
    seconds = cells / 120_000.0            # snappy: roughly 120k cells/s on one core
    return {"level": plan["level"], "cellSize": plan["cellSize"],
            "divisions": plan["divisions"], "estimatedCells": int(cells),
            "fluidFraction": round(float(fluid_frac), 4),
            "seconds": round(seconds, 1),
            "overBudget": cells > cells_budget,
            "note": ("snappyHexMesh cost grows 8× per level; this is the castellated "
                     "count, before layer addition (~10% more cells)")}


# ---------------------------------------------------------------------------
# blockMeshDict + snappyHexMeshDict writers
# ---------------------------------------------------------------------------
def _fmt(v) -> str:
    if isinstance(v, (list, tuple)):
        return "(" + " ".join(_fmt(x) for x in v) + ")"
    if isinstance(v, float):
        return f"{v:.10g}"
    return str(v)


def blockmesh_dict(domain: Domain, cell: float, *, snappy: bool = True,
                   refinement: int = 2) -> str:
    """A real, runnable blockMeshDict: one hex block with named patches.

    The thin axis becomes ``empty`` when the box is much flatter than it is wide,
    which is what makes a 2-D case behave as 2-D in OpenFOAM.  Block faces are
    written one per line — the format OpenFOAM's own tutorials use.
    """
    lo, hi = domain.backdrop
    lo = [float(v) for v in lo]
    hi = [float(v) for v in hi]
    ext = [hi[i] - lo[i] for i in range(3)]
    div = [max(1, int(round(ext[i] / cell))) for i in range(3)]
    x0, y0, z0 = lo
    x1, y1, z1 = hi
    pts = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0),
           (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    FACES = {                                   # name: (face, normal axis)
        "xmin": ((0, 4, 7, 3), 0), "xmax": ((1, 2, 6, 5), 0),
        "ymin": ((0, 1, 5, 4), 1), "ymax": ((3, 7, 6, 2), 1),
        "zmin": ((0, 3, 2, 1), 2), "zmax": ((4, 5, 6, 7), 2),
    }
    thin = int(min(range(3), key=lambda k: ext[k]))
    flat = ext[thin] < 0.05 * max(ext)
    flow_axes = sorted([k for k in range(3) if k != thin], key=lambda k: -ext[k])
    if flat:
        groups = [(f"{'xyz'[thin]}min", "empty", [thin]),
                  (f"{'xyz'[thin]}max", "empty", [thin])]
        groups.append((f"{'xyz'[flow_axes[0]]}min", "patch", [flow_axes[0]]))
        groups.append((f"{'xyz'[flow_axes[0]]}max", "patch", [flow_axes[0]]))
        groups.append((f"{'xyz'[flow_axes[1]]}min", "wall", [flow_axes[1]]))
        groups.append((f"{'xyz'[flow_axes[1]]}max", "wall", [flow_axes[1]]))
        rename = {f"{'xyz'[flow_axes[0]]}min": "inlet",
                  f"{'xyz'[flow_axes[0]]}max": "outlet",
                  f"{'xyz'[flow_axes[1]]}min": "walls",
                  f"{'xyz'[flow_axes[1]]}max": "walls",
                  f"{'xyz'[thin]}min": "frontAndBack",
                  f"{'xyz'[thin]}max": "frontAndBack"}
    else:
        groups = [("xmin", "patch", [0]), ("xmax", "patch", [0]),
                  ("ymin", "wall", [1]), ("ymax", "wall", [1]),
                  ("zmin", "wall", [2]), ("zmax", "wall", [2])]
        rename = {"xmin": "inlet", "xmax": "outlet", "ymin": "walls",
                  "ymax": "walls", "zmin": "frontAndBack", "zmax": "frontAndBack"}
    patches: list[tuple[str, str, list[str]]] = []
    for key, kind, _axes in groups:
        name = rename.get(key, key)
        for p_ in patches:
            if p_[0] == name:
                p_[2].append(key)
                break
        else:
            patches.append((name, kind, [key]))

    body = f"""/*--------------------------------*- C++ -*----------------------------------*\\
| =========                 |                                                 |
| \\\\      /  F ield         | FoamFlow Studio — generated blockMeshDict       |
|  \\\\    /   O peration     | OpenFOAM v14                                    |
|   \\\\  /    A nd           | domain: {domain.name[:43]:<43} |
|    \\\\/     M anipulation  |                                                 |
\\*---------------------------------------------------------------------------*/
FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      blockMeshDict;
}}

scale   1;

vertices
(
"""
    body += "".join(f"    {_fmt(p)}\n" for p in pts)
    body += f""");

blocks
(
    hex (0 1 2 3 4 5 6 7) {_fmt(div)} simpleGrading (1 1 1)
);

edges
(
);

boundary
(
"""
    for name, kind, keys in patches:
        faces = " ".join(_fmt(FACES[k][0]) for k in keys)
        body += f"    {name}\n    {{\n        type {kind};\n        faces ({faces});\n    }}\n"
    body += """);

mergePatchPairs
(
);
"""
    if snappy:
        body += ("\n// FoamFlow Studio: the refinement boxes snappyHexMeshDict uses are "
                 "written to system/refinementBoxes\n")
    return body


def snappy_dict(domain: Domain, *, level: int = 2, layers: int = 3,
                surface_files: list[str] | None = None) -> str:
    """A ready-to-run snappyHexMeshDict for the obstacle surfaces."""
    files = surface_files or [f"{s.name}.stl" for s in domain.obstacle_shapes()]
    geoms = ""
    for s, f in zip(domain.obstacle_shapes(), files):
        geoms += f"""    {re.sub(r'[^A-Za-z0-9_.-]', '_', s.name)}
    {{
        type triSurfaceMesh;
        file "{f}";
    }}
"""
    refs = ""
    for s in domain.obstacle_shapes():
        slo, shi = s.bbox()
        span = max(shi[i] - slo[i] for i in range(3)) or 1e-6
        refs += f"""    {re.sub(r'[^A-Za-z0-9_.-]', '_', s.name)}
    {{
        mode distance;
        levels (({span * 0.02:.6g} {level}) ({span * 0.06:.6g} {max(1, level - 1)}));
    }}
"""
    return f"""/*--------------------------------*- C++ -*----------------------------------*\\
| =========                 |                                                 |
| \\\\      /  F ield         | FoamFlow Studio — generated snappyHexMeshDict   |
|  \\\\    /   O peration     | OpenFOAM v14                                    |
|   \\\\  /    A nd           | case: {domain.name}                             |
|    \\\\/     M anipulation  |                                                 |
\\*---------------------------------------------------------------------------*/
FoamFile
{{
    version     2.0;
    format      ascii;
    class       dictionary;
    object      snappyHexMeshDict;
}}

castellatedMesh true;
snap            true;
addLayers       {'true' if layers else 'false'};

geometry
{{
{geoms}}}

castellatedMeshControls
{{
    maxLocalCells       1000000;
    maxGlobalCells      2000000;
    minRefinementCells  10;
    maxLoadUnbalance    0.10;
    nCellsBetweenLevels 3;
    features ( );
    refinementSurfaces
    {{
{refs}    }}
    resolveFeatureAngle 30;
    refinementRegions
    {{
    }}
    locationInMesh ( {(domain.backdrop[0][0] + domain.backdrop[1][0]) / 2:.6g} \
{(domain.backdrop[0][1] + domain.backdrop[1][1]) / 2:.6g} \
{(domain.backdrop[0][2] + domain.backdrop[1][2]) / 2:.6g} );
    allowFreeStandingZoneFaces true;
}}

snapControls
{{
    nSmoothPatch    3;
    tolerance       2.0;
    nSolveIter      30;
    nRelaxIter      5;
}}

addLayersControls
{{
    relativeSizes true;
    layers
    {{
""" + "".join(f'        {re.sub(r"[^A-Za-z0-9_.-]", "_", s.name)} {{ nSurfaceLayers {layers}; }}\n'
              for s in domain.obstacle_shapes()) + f"""    }}
    expansionRatio     1.2;
    finalLayerThickness 0.3;
    minThickness       0.1;
    nGrow              0;
    nRelaxIter         3;
}}

meshQualityControls
{{
    maxNonOrtho       65;
    maxBoundarySkewness 20;
    maxInternalSkewness 4;
    maxConcave        80;
    minVol            1e-13;
    minTetQuality     1e-30;
    minArea          -1;
    minTwist          0.02;
    minDeterminant    0.001;
    nSmoothScale      4;
    errorReduction    0.75;
}}
"""


# ---------------------------------------------------------------------------
# 3-D preview (no OpenGL, no VTK: a small painter's-algorithm rasteriser)
# ---------------------------------------------------------------------------
def render_preview(domain: Domain, path: Path, *, width: int = 900, height: int = 620,
                   azimuth: float = -55.0, elevation: float = 22.0,
                   mode: str = "surface", grid: int = 96,
                   selected: str | None = None) -> dict:
    """Draw the domain: obstacle surfaces, optionally the fluid voxels.

    ``mode="surface"``  — shaded STL-style triangles of every obstacle
    ``mode="solid"``    — the same, cut away at a slice so the inside is visible
    ``mode="voxels"``   — the fluid voxel model (what snappy will see)

    Deliberately implemented here rather than through matplotlib's 3-D backend:
    it must work with numpy alone and stay under a second on a laptop.
    """
    _need_numpy()
    from PIL import Image, ImageDraw

    lo = np.array(domain.backdrop[0], float)
    hi = np.array(domain.backdrop[1], float)
    centre = (lo + hi) / 2
    span = float(np.linalg.norm(hi - lo)) or 1.0

    az, el = math.radians(azimuth), math.radians(elevation)
    fwd = np.array([math.cos(el) * math.cos(az), math.cos(el) * math.sin(az), math.sin(el)])
    right = np.cross(fwd, [0, 0, 1.0])
    if np.linalg.norm(right) < 1e-6:
        right = np.array([1.0, 0, 0])
    right /= np.linalg.norm(right)
    up = np.cross(right, fwd)
    corners = np.array([[lo[0], lo[1], lo[2]], [hi[0], lo[1], lo[2]],
                        [hi[0], hi[1], lo[2]], [lo[0], hi[1], lo[2]],
                        [lo[0], lo[1], hi[2]], [hi[0], lo[1], hi[2]],
                        [hi[0], hi[1], hi[2]], [lo[0], hi[1], hi[2]]])

    def _cam(dist: float) -> "np.ndarray":
        return centre - fwd * dist

    def projector(dist: float):
        cam = _cam(dist)
        f = 0.9 * min(width, height) / (2 * math.tan(math.radians(26)))

        def project(P: "np.ndarray") -> "np.ndarray":
            d = P - cam
            z = np.maximum(d @ fwd, 1e-6)
            return np.stack([width / 2 + f * (d @ right) / z,
                             height / 2 - f * (d @ up) / z], -1)

        def depth(P: "np.ndarray") -> "np.ndarray":
            return (P - _cam(dist)) @ fwd
        return project, depth

    # fit the scene: start close and pull the camera back until the bounding box
    # sits inside the frame with a margin (never the other way round: a lake of
    # empty canvas around three small shapes is useless)
    dist = 0.9 * span
    for _ in range(40):
        project, depth = projector(dist)
        pc = project(corners)
        w = float(pc[:, 0].max() - pc[:, 0].min())
        h = float(pc[:, 1].max() - pc[:, 1].min())
        if w <= width * 0.86 and h <= height * 0.80:
            break
        dist *= 1.05

    img = Image.new("RGB", (width, height), (247, 249, 252))
    drw = ImageDraw.Draw(img)

    def depth(P: "np.ndarray") -> "np.ndarray":
        return (P - _cam(dist)) @ fwd

    # backdrop wire box, so the scene has a sense of scale
    pc = project(corners)
    for a, b in [(0, 1), (1, 2), (2, 3), (3, 0), (4, 5), (5, 6), (6, 7), (7, 4),
                 (0, 4), (1, 5), (2, 6), (3, 7)]:
        drw.line([tuple(pc[a]), tuple(pc[b])], fill=(205, 214, 226), width=2)

    tris_all, cols = [], []
    if mode in ("surface", "solid"):
        palette = [(31, 119, 180), (255, 127, 14), (44, 160, 44), (214, 39, 40),
                   (148, 103, 189), (140, 86, 75), (23, 190, 207), (188, 189, 34)]
        for i, s in enumerate(domain.obstacle_shapes()):
            t = s.triangles(quality=20)
            if mode == "solid":
                # keep only the triangles on the near half: a cut-away view
                keep = (t.mean(axis=1) - centre) @ fwd > 0
                t = t[keep]
            tris_all.append(t)
            base = np.array(palette[i % len(palette)], float)
            solid = s.op == "subtract" or (selected and s.name == selected)
            cols.append((base, solid))
    elif mode == "voxels":
        vox = voxelise(domain, max_cells=min(VOXEL_BUDGET, grid ** 3))
        dims = vox["dims"]
        fluid = vox["fluid"]
        zc = dims[2] // 2                       # one z-layer keeps the picture readable
        xs = vox["lo"][0] + (np.arange(dims[0]) + 0.5) * vox["ext"][0] / dims[0]
        ys = vox["lo"][1] + (np.arange(dims[1]) + 0.5) * vox["ext"][1] / dims[1]
        z = vox["lo"][2] + (zc + 0.5) * vox["ext"][2] / dims[2]
        ok = fluid[:, :, zc]
        sx = max(1, int(math.ceil(dims[0] / 60)))
        sy = max(1, int(math.ceil(dims[1] / 60)))
        quads = []
        for i in range(0, dims[0], sx):
            for j in range(0, dims[1], sy):
                if not ok[i, j]:
                    continue
                x0, x1 = xs[i] - vox["ext"][0] / dims[0] / 2, xs[i] + vox["ext"][0] / dims[0] / 2
                y0, y1 = ys[j] - vox["ext"][1] / dims[1] / 2, ys[j] + vox["ext"][1] / dims[1] / 2
                quads.append([[x0, y0, z], [x1, y0, z], [x1, y1, z], [x0, y1, z]])
        tris_all.append(np.array([[q[0], q[1], q[2]] for q in quads]
                                 + [[q[0], q[2], q[3]] for q in quads], float))
        cols.append((np.array([90, 160, 220], float), False))

    if tris_all:
        tris = np.concatenate(tris_all, 0)
        P = project(tris.reshape(-1, 3)).reshape(-1, 3, 2)
        n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
        ln = np.linalg.norm(n, axis=1)
        ln[ln == 0] = 1
        n = n / ln[:, None]
        light = np.array([0.4, -0.6, 0.7]); light /= np.linalg.norm(light)
        shade = np.clip(np.abs(n @ light), 0.25, 1.0)
        order = np.argsort(-depth(tris.mean(axis=1)))
        owner = np.zeros(len(tris), int) if len(cols) > 1 else np.zeros(len(tris), int)
        if len(cols) > 1:
            k = 0
            for idx, t in enumerate(tris_all):
                owner[k:k + len(t)] = idx
                k += len(t)
        for i in order:
            base, is_cut = cols[owner[i]]
            col = tuple(int(min(255, c * shade[i])) for c in base)
            drw.polygon([tuple(P[i, 0]), tuple(P[i, 1]), tuple(P[i, 2])],
                        fill=col, outline=None)

    label = f"{domain.name} · {mode} · az {azimuth:g}° el {elevation:g}°"
    drw.rectangle([0, height - 26, width, height], fill=(235, 240, 246))
    drw.text((10, height - 20), label, fill=(60, 74, 92))
    drw.text((10, 8), "FoamFlow Studio · geometry preview", fill=(60, 74, 92))
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path)
    return {"file": str(path), "mode": mode, "width": width, "height": height,
            "triangles": int(sum(len(t) for t in tris_all))}
