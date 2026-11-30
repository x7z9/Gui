"""
FoamFlow Studio — post-processing.

Everything here reads *real* output produced by the run (OpenFOAM time
directories, log files) and writes pictures / CSVs / reports:

* ``residuals(run)``   – convergence plot + raw series (JSON for the UI chart)
* ``field_plot``       – field map (PNG) through the mesh sampler
* ``timeline``         – animation frames of one field over all write times
* ``forces``           – force/lift history from ``postProcessing/forces``
* ``report``           – one self-contained HTML file (images inlined)
* ``build_dataset``    – tidy CSV: one row per time step (ML input)

matplotlib is used with the Agg backend, so the server never needs a display.
"""
from __future__ import annotations

import base64
import csv
import io
import json
import re
import time
from pathlib import Path

from . import caseio, config as C

try:                       # numpy is optional (slim installs keep the UI running)
    import numpy as np
    HAVE_NUMPY = True
except Exception:          # pragma: no cover
    np = None
    HAVE_NUMPY = False

try:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    HAVE_MPL = True
except Exception:  # pragma: no cover
    HAVE_MPL = False


def _clean_positive(values) -> list[float]:
    """Log-safe copy of a numeric list: values <= 0 become None (gaps in the plot)."""
    out = []
    for v in values:
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(None)
            continue
        out.append(f if f > 0 else None)
    return out


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=130)
    plt.close(fig)
    return buf.getvalue()


def _b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _save(data: bytes, name: str) -> str:
    out = C.REPORTS_DIR / name
    out.write_bytes(data)
    return str(out)


def _job(job_id: str):
    from .server import get_runner
    return get_runner().get(job_id)


def _case_of(job) -> Path | None:
    if job and job.case:
        return Path(job.case)
    return None


# --------------------------------------------------------------------------
# residuals
# --------------------------------------------------------------------------
def residual_series(case: Path) -> dict[str, list[float]]:
    """Prefer the residuals.dat written by foamLog; fall back to live metrics."""
    table: dict[str, list[float]] = {}
    for f in sorted(case.glob("postProcessing/**/residuals.dat")):
        rows = [ln.split() for ln in f.read_text(errors="replace").splitlines()
                if ln and not ln.startswith("#")]
        header = None
        for ln in f.read_text(errors="replace").splitlines():
            if ln.startswith("#"):
                header = ln.lstrip("#").split()
                break
        if not header or not rows:
            continue
        for i, name in enumerate(header):
            if i == 0:
                continue
            series = []
            for r in rows:
                try:
                    series.append(float(r[i]))
                except (IndexError, ValueError):
                    series.append(float("nan"))
            table.setdefault(name, []).extend(series)
        break
    if not table:
        for f in sorted(case.glob("postProcessing/**/residuals*.dat")):
            table = caseio.parse_foamlog(f)
            if table:
                break
    if not table:
        for log in case.glob("log.*"):
            text = log.read_text(errors="replace")
            if "Initial residual" not in text:
                continue
            for m in re.finditer(r"Solving for (\w+), Initial residual = ([-+0-9.eE]+)", text):
                table.setdefault(m.group(1), []).append(float(m.group(2)))
            if table:
                break
    return table


def plot_residuals(job_id: str) -> dict:
    job = _job(job_id)
    case = _case_of(job)
    if not case or not case.exists():
        raise ValueError("job/case not found")
    table = residual_series(case)
    if not table:
        # for jobs still running: derive from the live metrics file
        from .simulate import resolve_metrics
        mp = resolve_metrics(job_id)
        if mp and mp.exists():
            d: dict[str, list[float]] = {}
            for line in mp.read_text(errors="replace").splitlines():
                try:
                    obj = json.loads(line)
                except ValueError:
                    continue
                for k, v in obj.get("residuals", {}).items():
                    d.setdefault(k, []).append(v)
            table = d
    if not table:
        raise ValueError("No residuals found — has the case been run?")

    result = {"jobId": job_id, "series": {}}
    if HAVE_MPL:
        fig, ax = plt.subplots(figsize=(8, 4.2))
        for name, vals in table.items():
            if name.lower() in ("time", "continuity"):
                continue
            v = _clean_positive(vals)
            ax.semilogy(v, label=name, linewidth=1.4)
        ax.set_yscale("log")
        ax.set_xlabel("iteration")
        ax.set_ylabel("initial residual")
        ax.set_title(f"Residuals · {case.name}")
        ax.grid(True, which="both", alpha=0.25)
        ax.legend(ncol=2, fontsize=8)
        fig.tight_layout()
        png = _png(fig)
        path = _save(png, f"residuals_{job_id}.png")
        result["image"] = f"/api/file?path={path}"
        result["imageBase64"] = _b64(png)
        plt.close("all")
    result["series"] = {k: v[-600:] for k, v in table.items() if k.lower() != "time"}
    return result


# --------------------------------------------------------------------------
# fields
# --------------------------------------------------------------------------
def plot_field(case: str, field: str = "U", component: str = "mag",
               time: float | None = None) -> dict:
    from .dumps import render_field
    path = C.CASES_DIR / case
    info = render_field(path, field, time, component=component)
    info["url"] = f"/api/file?path={info['file']}"
    # the timeline builds frames with the same helper and needs the URL too
    info["imageUrl"] = info["url"]
    return info


def timesteps(case: str) -> list[float]:
    return caseio.time_dirs(C.CASES_DIR / case)


def timeline(case: str, field: str = "U", component: str = "mag", every: int = 1) -> dict:
    from .dumps import render_field
    path = C.CASES_DIR / case
    times = caseio.time_dirs(path)
    if len(times) <= 1:
        raise ValueError("only one time directory — nothing to animate yet")
    frames = []
    for t in times[:: max(1, every)][:40]:
        try:
            # a time folder that only holds boundary conditions has no internal field;
            # fall back to magnitude of whatever component the data does contain
            f = render_field(path, field, t, component=component)
            if not f.get("cells"):
                raise ValueError(f"no cell values at t={t:g} (boundary-only folder)")
            f["url"] = f["imageUrl"] = f"/api/file?path={f['file']}"
            frames.append(f)
        except Exception as exc:
            frames.append({"error": str(exc), "time": t})
    return {"case": case, "field": field, "component": component,
            "times": times, "frames": frames}


FUNC_ALIASES = {
    "forces": ["forces", "forceCoeffs"],
    "probes": ["probes"],
    "fieldMinMax": ["fieldMinMax"],
    "residuals": ["residuals", "solverInfo"],
    "yPlus": ["yPlus"],
    "wallShearStress": ["wallShearStress"],
}


def functions(case: str) -> dict:
    """Which function objects this case has written, and the numeric files they left.

    Every ``postProcessing/<name>/<startTime>/*`` file is listed with its columns and
    a short preview — that is what the Post-process page shows for probes, forces,
    fieldMinMax, yPlus … whether they came from our presets or from a tutorial.
    """
    path = C.CASES_DIR / case
    root = path / "postProcessing"
    if not root.exists():
        return {"case": case, "available": False, "objects": [],
                "hint": "No postProcessing/ yet — add a function object on the "
                        "Pre-process page (or run the case)."}
    objects = []
    for obj in sorted(p for p in root.iterdir() if p.is_dir()):
        files = []
        for f in sorted(obj.rglob("*")):
            if not f.is_file():
                continue
            rel = f.relative_to(obj).as_posix()
            try:
                lines = [ln for ln in f.read_text(errors="replace").splitlines() if ln.strip()]
            except OSError:
                continue
            head = lines[:3]
            cols = [c for c in re.split(r"\s+|\t", head[0].lstrip("# ")) if c] if head else []
            numeric = []
            for ln in lines[:400]:
                vals = [v for v in re.split(r"[\s\t]+", ln.strip()) if _is_float(v)]
                if vals:
                    numeric.append([float(v) for v in vals])
            files.append({
                "path": rel,
                "bytes": f.stat().st_size,
                "columns": cols,
                "rows": len(numeric),
                "first": numeric[0] if numeric else None,
                "last": numeric[-1] if numeric else None,
                "preview": "\n".join(lines[:6]),
                "kind": "numeric" if numeric else "text",
                "url": f"/api/file?path={f}",
            })
        # classify from the object name first (file names inside probes/ are just U, p)
        kinds = sorted({FUNC_ALIASES_REV.get(obj.name, obj.name)}) \
            if obj.name in FUNC_ALIASES_REV else ["custom"]
        objects.append({"name": obj.name, "files": files, "kinds": kinds,
                        "numeric": sum(1 for f in files if f["kind"] == "numeric")})
    return {"case": case, "available": bool(objects), "objects": objects}


FUNC_ALIASES_REV = {alias: key for key, aliases in FUNC_ALIASES.items() for alias in aliases}


def forces(case: str) -> dict:
    """Read postProcessing/forces/*/forces.dat (OpenFOAM column layout)."""
    path = C.CASES_DIR / case
    files = sorted(path.glob("postProcessing/forces/*/forces.dat"))
    for pat in ("postProcessing/forceCoeffs/*/forceCoeffs.dat",
                "postProcessing/*/forces.dat", "postProcessing/*/forceCoeffs.dat"):
        files += sorted(path.glob(pat))
    files = sorted(set(files))
    if not files:
        return {"case": case, "available": False, "series": {}}
    rows = []
    for line in files[-1].read_text(errors="replace").splitlines():
        if line.lstrip().startswith("#") and _is_float(line.split()[0].lstrip("#")):
            pass                      # header comment: skip, but a commented row is used
        text = re.sub(r"[()]", " ", line)
        text = text.replace("#", " ")
        vals = [v for v in text.split() if _is_float(v)]
        if len(vals) >= 4:
            rows.append([float(v) for v in vals])
    if not rows:
        return {"case": case, "available": True, "series": {}}
    # typical order: Time, Fx Fy Fz, Mx My Mz, Fpx Fpy Fpz, ...
    t = [r[0] for r in rows]
    out = {"time": t,
           "Fx": [r[1] for r in rows], "Fy": [r[2] for r in rows], "Fz": [r[3] for r in rows]}
    result = {"case": case, "available": True, "series": out, "file": str(files[-1])}
    if HAVE_MPL:
        fig, ax = plt.subplots(figsize=(8, 3.6))
        for k in ("Fx", "Fy", "Fz"):
            ax.plot(t, out[k], label=k, linewidth=1.2)
        ax.set_xlabel("time"); ax.set_ylabel("force [N]")
        ax.set_title(f"Forces · {case}"); ax.grid(alpha=0.3); ax.legend()
        fig.tight_layout()
        png = _png(fig)
        p = _save(png, f"forces_{case}.png")
        result["image"] = f"/api/file?path={p}"
        result["imageBase64"] = _b64(png)
    return result


def _is_float(s: str) -> bool:
    try:
        float(s)
        return True
    except ValueError:
        return False


def monitored(case: str) -> dict:
    """Any postProcessing/*/*/ files: return their first numeric columns."""
    path = C.CASES_DIR / case
    out = {}
    for f in sorted(path.glob("postProcessing/*/*/*.dat"))[:12]:
        rows = []
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            vals = [float(v) for v in re.split(r"[,\s()]+", line) if _is_float(v)]
            if vals:
                rows.append(vals)
        if rows:
            n = min(len(r) for r in rows)
            out[str(f.relative_to(path))] = {"time": [r[0] for r in rows],
                                             "values": [r[1:min(4, n)] for r in rows]}
    return {"case": case, "series": out}


# --------------------------------------------------------------------------
# dataset (ML input) and CSV export
# --------------------------------------------------------------------------
def build_dataset(case: str) -> dict:
    """One row per time step: time, residuals, continuity, monitored values."""
    path = C.CASES_DIR / case
    times = caseio.time_dirs(path)
    res = residual_series(path)
    metrics = {}
    for f in sorted(path.glob("postProcessing/*/*/*.dat")):
        rows = []
        for line in f.read_text(errors="replace").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            vals = re.split(r"[,\s()]+", line.strip())
            rows.append([float(v) for v in vals if _is_float(v)])
        if rows:
            metrics[str(f.relative_to(path))] = rows
    n = max([len(v) for v in res.values()] + [len(v) for v in metrics.values()] + [0])
    if not n:
        raise ValueError("no numeric data yet — run the case first")
    rows = []
    keys = sorted(res.keys())
    for i in range(n):
        row = {"step": i}
        for k in keys:
            row[f"res_{k}"] = res[k][i] if i < len(res[k]) else ""
        if "time" in row:
            pass
        for name, data in metrics.items():
            tag = Path(name).parts[-1].replace(".dat", "")
            if i < len(data):
                row[f"{tag}_0"] = data[i][0] if data[i] else ""
                row[f"{tag}_1"] = data[i][1] if len(data[i]) > 1 else ""
        rows.append(row)
    # attach the time column from the first metric series
    first = next(iter(metrics.values()), None)
    if first:
        for i, r in enumerate(rows):
            if i < len(first) and first[i]:
                r["time"] = first[i][0]
    out = C.DATASETS_DIR / f"dataset_{case}.csv"
    fields = sorted({k for r in rows for k in r})
    with open(out, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    return {"case": case, "rows": len(rows), "columns": fields,
            "path": str(out), "times": len(times),
            "preview": rows[:5]}


def csv_rows(case: str) -> dict:
    path = C.CASES_DIR / case
    res = residual_series(path)
    rows = []
    t = next(iter(res.values()), [])
    for i in range(len(t)):
        rows.append({"step": i, **{k: (v[i] if i < len(v) else "") for k, v in res.items()}})
    return {"case": case, "rows": rows[:2000], "columns": ["step"] + sorted(res)}


# --------------------------------------------------------------------------
# HTML report
# --------------------------------------------------------------------------
def html_report(case: str, job_id: str | None = None) -> dict:
    path = C.CASES_DIR / case
    info = caseio.status_of_case(path)
    sections = []

    def add(title: str, body: str, why: str = "") -> None:
        sections.append(f"<section><h2>{title}</h2>{f'<p class=q>{why}</p>' if why else ''}{body}</section>")

    add("Case summary", _kv({
        "case": info["name"], "controller": info["controller"],
        "tutorial": info.get("tutorial"), "time directories": len(info["times"]),
        "latest time": info["times"][-1] if info["times"] else None,
        "fields in 0/": ", ".join(info["fields"]), "patches": ", ".join(info["patches"]),
    }), "What was simulated.")

    try:
        r = plot_residuals(job_id) if job_id else None
    except Exception:
        r = None
    if not r:
        try:
            table = residual_series(path)
            if table and HAVE_MPL:
                fig, ax = plt.subplots(figsize=(7, 3.5))
                for k, v in table.items():
                    if k.lower() == "time":
                        continue
                    ax.semilogy(_clean_positive(v), label=k)
                ax.legend(fontsize=8); ax.grid(alpha=0.3); ax.set_ylabel("residual")
                fig.tight_layout()
                r = {"imageBase64": _b64(_png(fig))}
                plt.close("all")
        except Exception:
            r = None
    if r and r.get("imageBase64"):
        add("Convergence", f'<img src="data:image/png;base64,{r["imageBase64"]}">',
            "Residuals should fall steadily; a flat line means the solver is stuck.")

    try:
        f = plot_field(case, "U", "mag")
        with open(f["file"], "rb") as fh:
            add("Velocity magnitude", f'<img src="data:image/png;base64,{_b64(fh.read())}">',
                "The last written time step, sampled on the mesh.")
    except Exception:
        pass

    try:
        fc = forces(case)
        if fc.get("available") and fc.get("imageBase64"):
            add("Forces", f'<img src="data:image/png;base64,{fc["imageBase64"]}">',
                "Integrated pressure and viscous forces on the walls.")
    except Exception:
        pass

    add("Files", _kv({"0/ fields": ", ".join(info["fields"]),
                      "time directories": ", ".join(f"{t:g}" for t in info["times"]),
                      "mesh": "built" if info["has_mesh"] else "not built"}))

    html = f"""<!doctype html><html><head><meta charset="utf-8">
<title>OpenFOAM report · {case}</title>
<style>
 body{{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;background:#f6f8fb;color:#12202f}}
 main{{max-width:960px;margin:0 auto;padding:32px}}
 h1{{margin:0 0 4px}} .sub{{color:#5c6b7d;margin-bottom:24px}}
 section{{background:#fff;border:1px solid #e2e8f0;border-radius:12px;padding:18px 22px;margin:18px 0}}
 h2{{margin:0 0 10px;font-size:18px}} .q{{color:#5c6b7d;font-size:13px;margin:0 0 12px}}
 img{{max-width:100%;border-radius:8px;border:1px solid #e2e8f0}}
 table{{border-collapse:collapse;width:100%;font-size:14px}} td{{padding:6px 8px;border-bottom:1px solid #eef2f7}}
 td:first-child{{color:#5c6b7d;width:220px}} .foot{{color:#8794a5;font-size:12px;margin-top:28px}}
</style></head><body><main>
<h1>OpenFOAM v14 report</h1>
<div class="sub">{case} · generated {time.strftime('%Y-%m-%d %H:%M')} · FoamFlow Studio</div>
{''.join(sections)}
<div class="foot">Generated from the case files on disk. Numbers come from OpenFOAM's own
post-processing output.</div>
</main></body></html>"""
    out = C.REPORTS_DIR / f"report_{case}_{time.strftime('%Y%m%d-%H%M%S')}.html"
    out.write_text(html)
    return {"path": str(out), "url": f"/api/file?path={out}", "bytes": out.stat().st_size}


def _kv(d: dict) -> str:
    rows = "".join(f"<tr><td>{k}</td><td>{v}</td></tr>" for k, v in d.items() if v not in (None, ""))
    return f"<table>{rows}</table>"
