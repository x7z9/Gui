"""
FoamFlow Studio — mesh/field dumps and 2-D field rendering.

Reads OpenFOAM's *native* case data (the same files the solvers write) and
turns it into pictures for the browser:

* ``load_mesh(case)``    – points/faces/owner/neighbour/boundary → cell volumes,
  cell centres and the polyMesh connectivity;
* ``read_field(case, name, time)`` – ``internalField`` of any volScalarField /
  volVectorField / volTensorField (uniform or nonuniform, ascii or binary
  header tolerated for ascii data);
* ``render_field(...)``  – nearest-cell sampling on a pixel grid + matplotlib
  colour map → PNG (no ParaView required);
* ``slice_line(...)``    – cell values along a line (for charts).

Without numpy the module still imports (the launcher and the web UI keep
working); mesh/field rendering then reports "install the full extras" instead of
crashing the server.

This is a lightweight viewer, not a full renderer: it is meant for quick
feedback ("is my dam break doing what I expect?"), while `paraFoam` handles
publication-quality 3-D rendering.
"""
from __future__ import annotations

import math
import re
import threading
from pathlib import Path

from . import config as C

try:                       # numpy is optional: the GUI still runs without it
    import numpy as np
    HAVE_NUMPY = True
except Exception:          # pragma: no cover - slim installs
    np = None
    HAVE_NUMPY = False

try:  # optional, speeds up nearest-cell sampling
    from scipy.spatial import cKDTree  # type: ignore
    HAVE_SCIPY = True
except Exception:  # pragma: no cover
    HAVE_SCIPY = False

class MissingDependency(RuntimeError):
    """Raised by the mesh/field helpers when numpy is not installed."""


def _require_numpy() -> None:
    if not HAVE_NUMPY:
        raise MissingDependency(
            "reading OpenFOAM meshes and fields needs numpy — "
            "install it with:  pip install 'foamflow-studio[full]'  "
            "or  sudo apt install python3-numpy")


_CACHE: dict[tuple[str, float, float], dict] = {}
_CACHE_LOCK = threading.Lock()
MAX_CACHE = 12


# --------------------------------------------------------------------------
# mesh
# --------------------------------------------------------------------------
# The list header is "<count>\n(" — and the banner comment has already been
# stripped, so the first match is the real header.  Both an inline "N (" and the
# usual two-line form must work.
_LIST_START = re.compile(r"(?:^|\n)\s*(\d+)\s*\(\s*", re.M)


def _split_numbers(body: str) -> str:
    """Turn OpenFOAM list text into a plain space-separated number string."""
    body = body.replace("(", " ").replace(")", " ").replace("\n", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", body).strip()


def _list_body(path: Path) -> str:
    """Text between the ``N (`` header and the closing ``)`` of an ascii list."""
    text = path.read_bytes().decode(errors="replace")
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)     # strip the banner comment
    m = _LIST_START.search(text)
    if not m:
        raise ValueError(f"{path.name}: no '<N> (' list header")
    return text[m.end(): text.rfind(")")]


def _read_int_list(path: Path) -> np.ndarray:
    """Flat int list (owner, neighbour, packed face stream)."""
    return np.fromstring(_split_numbers(_list_body(path)), sep=" ", dtype=np.int64)


def _read_points(path: Path) -> np.ndarray:
    arr = np.fromstring(_split_numbers(_list_body(path)), sep=" ", dtype=np.float64)
    n = arr.size // 3
    return arr[: n * 3].reshape(n, 3)


def _read_label_list(path: Path) -> np.ndarray:
    return _read_int_list(path)


def load_mesh(case: Path) -> dict:
    """Parse polyMesh and compute cell centres/volumes (divergence theorem)."""
    mesh_dir = case / "constant" / "polyMesh"
    points_f = mesh_dir / "points"
    faces_f = mesh_dir / "faces"
    owner_f = mesh_dir / "owner"
    neigh_f = mesh_dir / "neighbour"
    if not points_f.exists():
        raise FileNotFoundError(f"No polyMesh in {mesh_dir}")
    key = (str(case), points_f.stat().st_mtime, faces_f.stat().st_mtime)
    with _CACHE_LOCK:
        if key in _CACHE:
            return _CACHE[key]

    points = _read_points(points_f)
    faces = _read_int_list(faces_f)
    owner = _read_label_list(owner_f)
    neighbour = _read_label_list(neigh_f)

    n_faces = owner.size
    face_sizes = np.zeros(n_faces, dtype=np.int64)
    pos = 0
    for i in range(n_faces):
        n = int(faces[pos])
        face_sizes[i] = n
        pos += n + 1
    max_pts = int(face_sizes.max()) if n_faces else 3

    # face point indices padded with the first point (degenerate → zero area)
    fpts = np.zeros((n_faces, max_pts), dtype=np.int64)
    valid = np.zeros((n_faces, max_pts), dtype=bool)
    pos = 0
    for i in range(n_faces):
        n = int(faces[pos])
        idx = faces[pos + 1: pos + 1 + n]
        fpts[i, :n] = idx
        valid[i, :n] = True
        fpts[i, n:] = idx[0]
        pos += n + 1

    P = points[fpts]                                   # (nF, maxPts, 3)
    Cf = P.mean(axis=1)
    # Newell area vector
    Pn = points[np.roll(fpts, -1, axis=1)]             # next point (wraps to the first)
    cross = np.cross(P, Pn)
    A = 0.5 * cross.sum(axis=1)

    # Cell count comes from the owner list: OpenFOAM writes every face's owner,
    # while `neighbour` only covers internal faces.  Taking the max of both (as an
    # earlier version did) is harmless for blockMesh output where the last cell
    # owns a boundary face, but silently wrong for any other mesher.
    n_cells = int(owner.max()) + 1 if owner.size else 0
    vol = np.zeros(n_cells)
    csum = np.zeros((n_cells, 3))
    # fan triangulation for volume/centroid (relative to origin)
    tri_v = np.zeros(n_faces)
    tri_c = np.zeros((n_faces, 3))
    p0 = P[:, 0, :]
    for k in range(1, max_pts - 1):
        p1, p2 = P[:, k, :], P[:, k + 1, :]
        dv = np.einsum("ij,ij->i", p0, np.cross(p1, p2)) / 6.0
        tri_v += dv
        tri_c += dv[:, None] * (p0 + p1 + p2) / 4.0
    vol_f = tri_v
    cen_f = np.divide(tri_c, tri_v[:, None], out=Cf.copy(), where=tri_v[:, None] != 0)

    np.add.at(vol, owner, vol_f)
    np.add.at(csum, owner, vol_f[:, None] * cen_f)
    if neighbour.size:
        # internal faces come first: owner face i is neighbour face i
        nb = neighbour.astype(np.int64).ravel()
        k = nb.size
        np.add.at(vol, nb, -vol_f[:k])
        np.add.at(csum, nb, -vol_f[:k, None] * cen_f[:k])
    vol = np.abs(vol)
    with np.errstate(invalid="ignore", divide="ignore"):
        centres = np.divide(csum, vol[:, None], out=np.zeros_like(csum), where=vol[:, None] > 0)

    # boundary patches (name, startFace, nFaces)
    patches = []
    bf = mesh_dir / "boundary"
    if bf.exists():
        text = bf.read_text(errors="replace")
        for m in re.finditer(r"^\s*([A-Za-z0-9_.\-]+)\s*\n?\s*\{\s*([^}]*)\}", text, re.M | re.S):
            name, body = m.group(1), m.group(2)
            if name == "FoamFile":
                continue
            sf = re.search(r"startFace\s+(\d+)\s*;", body)
            nf = re.search(r"nFaces\s+(\d+)\s*;", body)
            typ = re.search(r"type\s+([A-Za-z]+)\s*;", body)
            if sf and nf:
                patches.append({"name": name, "startFace": int(sf.group(1)),
                                "nFaces": int(nf.group(1)),
                                "type": typ.group(1) if typ else "patch"})

    mesh = {
        "points": points, "faces": faces, "owner": owner, "neighbour": neighbour,
        "faceCentres": Cf, "faceAreas": A, "cellCentres": centres, "cellVolumes": vol,
        "nCells": n_cells, "nFaces": n_faces, "nPoints": points.shape[0],
        "nInternalFaces": int(neighbour.size), "patches": patches,
        "bounds": (points.min(axis=0), points.max(axis=0)),
    }
    with _CACHE_LOCK:
        if len(_CACHE) > MAX_CACHE:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[key] = mesh
    return mesh


# --------------------------------------------------------------------------
# fields
# --------------------------------------------------------------------------
FIELD_RE = re.compile(
    r"internalField\s+(?P<kind>uniform|nonuniform)\s+"
    r"(?:List<(?P<type>[A-Za-z]+)>\s*(?P<count>\d+)\s*)?",
    re.M | re.S)


def read_field(case: Path, name: str, time: float | None = None) -> dict:
    """Return {'values': ndarray(nCells[, 3]), 'components': [...], 'type': ...}."""
    _require_numpy()
    times = _time_dirs(case)
    if not times:
        raise FileNotFoundError("case has no time directories")
    t = time if time is not None else times[-1]
    path = case / f"{t:g}" / name
    if not path.exists():
        # try exact name match (times can be written as 0.1 vs 1e-01)
        for d in case.iterdir():
            if d.is_dir() and d.name not in ("constant", "system"):
                if (d / name).exists():
                    path = d / name
                    break
    if not path.exists():
        raise FileNotFoundError(f"{name} not found at time {t}")

    text = path.read_text(errors="replace")
    m = FIELD_RE.search(text)
    if not m:
        raise ValueError(f"cannot parse internalField of {name}")
    kind = m.group("kind")
    ftype = m.group("type") or ""
    start = m.end()
    is_vector = "vector" in ftype.lower() or "tensor" in ftype.lower() or "symm" in ftype.lower()

    if kind == "uniform":
        body = text[start: text.find(";", start)]
        vals = np.fromstring(body.replace("(", " ").replace(")", " "), sep=" ")
        if is_vector and vals.size >= 3:
            comps = [vals[i] for i in range(3)]
            return {"uniform": True, "type": ftype, "components": comps}
        return {"uniform": True, "type": ftype, "components": [float(vals[0]) if vals.size else 0.0]}

    open_paren = text.find("(", start)
    close_paren = text.rfind(")", 0, text.find("boundaryField", open_paren))
    if open_paren < 0 or close_paren < 0:
        raise ValueError(f"malformed nonuniform list in {name}")
    body = text[open_paren + 1: close_paren]
    clean = body.replace("(", " ").replace(")", " ").replace("\n", " ")
    arr = np.fromstring(clean, sep=" ", dtype=np.float64)
    if is_vector:
        n = arr.size // 3
        arr = arr[: n * 3].reshape(n, 3)
    else:
        arr = arr.reshape(-1)
    return {"uniform": False, "type": ftype, "values": arr,
            "components": ["x", "y", "z"] if is_vector else ["scalar"]}


def _time_dirs(case: Path) -> list[float]:
    out = []
    for child in case.iterdir():
        if child.is_dir():
            try:
                out.append(float(child.name))
            except ValueError:
                pass
    return sorted(out)


# --------------------------------------------------------------------------
# sampling / rendering
# --------------------------------------------------------------------------
def _project_axes(mesh: dict) -> tuple[int, int]:
    """Pick the two axes that best describe a 2-D case (x-y by default)."""
    lo, hi = mesh["bounds"]
    ext = hi - lo
    order = np.argsort(ext)[::-1]
    return int(order[0]), int(order[1])


def _check_field_matches_mesh(name: str, data_vals, mesh: dict) -> None:
    """Refuse to index a field written for a different mesh.

    Re-meshing a case that already has results is a normal thing to do (that is
    exactly what the geometry studio's blockMesh button does).  The old time
    folders then hold fewer values than the new polyMesh has cells, and the
    nearest-cell sampler would wander off the end of the array — which used to
    surface as ``index 2304 is out of bounds for axis 0 with size 2304`` three
    panels away from the cause.
    """
    n_cells = int(mesh.get("nCells", 0) or 0)
    n_vals = int(np.asarray(data_vals).shape[0])
    if n_cells and n_vals != n_cells:
        raise ValueError(
            f"{name} has {n_vals:,} values but the mesh has {n_cells:,} cells — "
            "the mesh was rebuilt after this field was written, so the numbers no "
            "longer line up. Re-run the solver on the new mesh, or read an older "
            "time folder from before the re-mesh (checkMesh > blockMesh rewrites "
            "the polyMesh, it does not touch the fields).")


class Sampler:
    """Nearest-cell sampler, cached per mesh."""

    def __init__(self, mesh: dict):
        self.mesh = mesh
        self.ax, self.ay = _project_axes(mesh)
        self.centres = mesh["cellCentres"][:, [self.ax, self.ay]]
        self.tree = cKDTree(self.centres) if HAVE_SCIPY else None

    def nearest(self, xs: np.ndarray, ys: np.ndarray) -> np.ndarray:
        """Index of the nearest cell centre for each point of the meshgrid.

        Accepts X, Y of shape (H, W) OR two 1-D axis vectors (which are turned
        into the grid here).  Returns an (H, W) array.
        """
        xs = np.asarray(xs)
        ys = np.asarray(ys)
        if xs.ndim == 1 and ys.ndim == 1 and xs.shape != ys.shape:
            xs, ys = np.meshgrid(xs, ys)
        elif xs.ndim == 1 and ys.ndim == 1 and xs.shape == ys.shape:
            # same-length axis vectors still describe a grid
            if xs.size > 1 and not np.allclose(xs, ys):
                xs, ys = np.meshgrid(xs, ys)
        pts = np.column_stack([xs.ravel(), ys.ravel()])
        if self.tree is not None:
            _, idx = self.tree.query(pts)
        else:
            # Brute force, but in chunks: a whole-canvas broadcast would allocate
            # points x cells x 2 floats (900*640*2304*2*8 B = 20 GiB).  400k
            # distances per chunk keeps the peak around 6 MB.
            n_cells = max(1, self.centres.shape[0])
            chunk = max(1, int(400_000 // n_cells))
            idx = np.empty(pts.shape[0], dtype=np.int64)
            for start in range(0, pts.shape[0], chunk):
                block = pts[start:start + chunk]
                d2 = ((block[:, None, :] - self.centres[None, :, :]) ** 2).sum(-1)
                idx[start:start + chunk] = d2.argmin(axis=1)
        return np.asarray(idx).reshape(xs.shape)


def sample_field(case: Path, name: str, time: float | None = None,
                 component: str = "mag", width: int = 220, height: int = 160) -> dict:
    """The field as a small 2-D array — the input for upscaling and analyses.

    Same path as ``render_field`` (mesh → nearest cell → grid) but returns the
    numbers instead of a picture, so the AI analysis works on what is really in
    the case rather than on the PNG.
    """
    _require_numpy()
    mesh = load_mesh(case)
    field = read_field(case, name, time)
    vals = field.get("values")
    if vals is None or field.get("uniform"):
        raise ValueError(f"{name} has no per-cell values at this time "
                         "(boundary-only field: pick a later time)")
    if vals.ndim == 2:
        comp = {"x": vals[:, 0], "y": vals[:, 1], "z": vals[:, 2],
                "mag": np.sqrt((vals ** 2).sum(axis=1))}
        data_vals = comp.get(component, comp["mag"])
    else:
        data_vals = vals
    _check_field_matches_mesh(name, data_vals, mesh)
    sampler = Sampler(mesh)
    ax, ay = sampler.ax, sampler.ay
    lo, hi = mesh["bounds"]
    pad = 0.02 * max(hi - lo)
    w = max(24, min(240, int(width)))
    h = max(24, min(240, int(height)))
    X, Y = np.meshgrid(np.linspace(lo[ax] - pad, hi[ax] + pad, w),
                       np.linspace(lo[ay] - pad, hi[ay] + pad, h))
    idx = sampler.nearest(X, Y)
    data = data_vals[np.asarray(idx).ravel()].reshape(h, w)
    return {"values": data, "width": w, "height": h,
            "min": float(np.nanmin(data)), "max": float(np.nanmax(data)),
            "mean": float(np.nanmean(data)), "cells": mesh["nCells"],
            "axes": ["xyz"[ax], "xyz"[ay]]}


def render_field(case: Path, name: str, time: float | None = None,
                 component: str = "mag", out_dir: Path | None = None,
                 width: int = 900, height: int = 640) -> dict:
    """Render one field component to a PNG and return its metadata."""
    _require_numpy()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    mesh = load_mesh(case)
    field = read_field(case, name, time)
    vals = field.get("values", None)
    if vals is None or field.get("uniform"):
        # A time folder whose field is boundary-only (e.g. the initial condition of a
        # case that starts from a uniformField) has no per-cell data.  Rather than
        # inventing a picture, fall back to the newest time that does have data.
        if time is not None:
            for alt in reversed(_time_dirs(case)):
                if alt >= time:
                    continue
                try:
                    alt_field = read_field(case, name, alt)
                except Exception:
                    continue
                if alt_field.get("values") is not None and not alt_field.get("uniform"):
                    return render_field(case, name, alt, component=component,
                                        out_dir=out_dir, width=width, height=height)
        v = float(field["components"][0])
        data = np.full((10, 10), v)
        mesh_center = mesh["cellCentres"]
        comp = "uniform"
    else:
        _check_field_matches_mesh(name, vals, mesh)
        if vals.ndim == 2:  # vector
            comp_map = {
                "x": vals[:, 0], "y": vals[:, 1], "z": vals[:, 2],
                "mag": np.sqrt((vals ** 2).sum(axis=1)),
            }
            data_vals = comp_map.get(component, comp_map["mag"])
            comp = component if component in comp_map else "mag"
        else:
            data_vals = vals
            comp = "scalar"
        # Draw on a fixed pixel budget no matter how large the mesh or grid is:
        # a 2304-cell mesh sampled on a 900x640 canvas is fine, but a mesh whose
        # coordinates are in a different unit must not turn into a 20 GiB array.
        max_px = 900 * 640
        scale = min(1.0, (max_px / float(width * height)) ** 0.5)
        w = max(64, int(width * scale))
        h = max(64, int(height * scale))
        sampler = Sampler(mesh)
        # A nearest-cell field is piecewise constant, so without a KD-tree we may
        # sample every 4th pixel (cells are ~15 px across) and repeat the result:
        # 16x less arithmetic, the same picture.  With scipy we sample every pixel.
        step = 1 if sampler.tree is not None else 4
        sw, sh = max(16, w // step), max(16, h // step)
        ax, ay = sampler.ax, sampler.ay
        lo, hi = mesh["bounds"]
        pad = 0.02 * max(hi - lo)
        xs = np.linspace(lo[ax] - pad, hi[ax] + pad, sw)
        ys = np.linspace(lo[ay] - pad, hi[ay] + pad, sh)
        X, Y = np.meshgrid(xs, ys)                       # (sh, sw): meshgrid yields sh rows
        idx = sampler.nearest(X, Y)
        if idx.shape[:2] != (sh, sw):                    # guard against (sw, sh)
            idx = idx.reshape(sh, sw)
        data = data_vals[idx.ravel()].reshape(sh, sw)
        if step > 1:
            data = np.repeat(np.repeat(data, step, axis=0), step, axis=1)[:h, :w]

    cmap = "coolwarm" if name.startswith("p") else "viridis"
    out_dir = out_dir or (C.WORKSPACE / "renders")
    out_dir.mkdir(parents=True, exist_ok=True)
    tag = f"{case.name}_{name}_{comp}_{(time if time is not None else _time_dirs(case)[-1]):g}"
    out = out_dir / (re.sub(r"[^A-Za-z0-9_.\-]", "_", tag) + ".png")

    fig, axp = plt.subplots(figsize=(width / 130, height / 130), dpi=110)
    if data.size and np.nanmax(data) != np.nanmin(data):
        im = axp.imshow(data, origin="lower", cmap=cmap, aspect="equal")
    else:
        im = axp.imshow(data, origin="lower", cmap=cmap, aspect="equal")
    fig.colorbar(im, ax=axp, shrink=0.85).set_label(f"{name} ({comp})")
    _unused_cb = None
    axp.set_title(f"{case.name} · {name} [{comp}] · t = {(time if time is not None else _time_dirs(case)[-1]):g}",
                  fontsize=10)
    axp.set_xticks([])
    axp.set_yticks([])
    b = mesh["bounds"][0], mesh["bounds"][1]
    axp.set_xlabel(f"cells: {mesh['nCells']}", fontsize=8)
    fig.tight_layout()
    fig.savefig(out)
    plt.close(fig)
    return {
        "file": str(out), "url": f"/api/file?path={out}",
        "field": name, "component": comp, "time": time,
        "min": float(np.nanmin(data)) if data.size else 0.0,
        "max": float(np.nanmax(data)) if data.size else 0.0,
        "cells": mesh["nCells"],
    }


def vector_samples(case: Path, time: float | None = None, stride: int = 1) -> dict:
    """Cells + velocity vectors, for the in-browser quiver/streamline view."""
    mesh = load_mesh(case)
    try:
        U = read_field(case, "U", time)
    except FileNotFoundError:
        return {"cells": [], "vectors": []}
    vals = U.get("values")
    if vals is None:
        return {"cells": [], "vectors": []}
    c = mesh["cellCentres"]
    idx = np.arange(0, mesh["nCells"], max(1, stride))
    return {
        "cells": c[idx].tolist(),
        "vectors": vals[idx].tolist(),
        "nCells": mesh["nCells"],
        "time": time,
    }
