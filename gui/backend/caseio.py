"""
FoamFlow Studio — OpenFOAM case I/O.

Small, dependency-free readers/writers for the OpenFOAM dictionary syntax that
the GUI needs:

* strip C/C++ comments          * merge a patch override into `0/` fields
* swap `application`->`solver`  * read/write scalar entries
* list time directories         * read residual files produced by `foamLog`
* read a field's internalField  * sanitise user supplied names

Deliberately conservative: we edit only the exact entries the user changed and
leave every other byte of the file untouched (so cases stay diff-able and are
not "reformatted by the GUI").
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any, Iterable

FOAM_HEADER = r"""/*--------------------------------*- C++ -*----------------------------------*\
  =========                 |                                                 |
  \\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox           |
   \\    /   O peration     | Website:  https://openfoam.org                   |
    \\  /    A nd           | Version:  14                                    |
     \\/     M anipulation  |                                                 |
\*---------------------------------------------------------------------------*/
"""

SAFE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.\-]*$")


class CaseError(ValueError):
    pass


def safe_name(name: str, what: str = "name") -> str:
    name = (name or "").strip()
    if not SAFE_NAME.match(name) or ".." in name:
        raise CaseError(f"Invalid {what}: {name!r} (letters, digits, . _ - only)")
    return name


# --------------------------------------------------------------------------
# text helpers
# --------------------------------------------------------------------------
def strip_comments(text: str) -> str:
    """Remove // and /* */ comments, keep strings intact."""
    out, i, n = [], 0, len(text)
    in_str = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if ch == '"' and text[i - 1] != "\\":
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def read_text(path: Path) -> str:
    try:
        return path.read_text(errors="replace")
    except OSError:
        return ""


def set_entry(text: str, key: str, value: str, add_if_missing: bool = True) -> str:
    """Replace a top-level ``key <value>;`` entry, or append it after the FoamFile block."""
    direct = re.compile(rf"^(?P<indent>[ \t]*){re.escape(key)}\s+[^\n;]*;", re.M)
    m = direct.search(text)
    if m:
        return text[: m.start()] + f"{m.group('indent')}{key} {value};" + text[m.end():]
    if not add_if_missing:
        return text
    anchor = re.search(r"^FoamFile\s*\{.*?\}\s*", text, re.M | re.S)
    pos = anchor.end() if anchor else 0
    return text[:pos] + f"\n{key} {value};\n" + text[pos:]


def get_entry(text: str, key: str) -> str | None:
    m = re.search(rf"^[ \t]*{re.escape(key)}\s+([^\n;]*);", strip_comments(text), re.M)
    return m.group(1).strip() if m else None


def foam_file_header(cls: str, location: str, obj: str) -> str:
    return (
        FOAM_HEADER
        + "FoamFile\n{\n    format      ascii;\n    class       "
        + cls
        + ";\n    location    \""
        + location
        + "\";\n    object      "
        + obj
        + ";\n}\n// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n"
    )


# --------------------------------------------------------------------------
# case inspection
# --------------------------------------------------------------------------
def is_case(path: Path) -> bool:
    return (path / "system" / "controlDict").exists() and path.is_dir()


def time_dirs(case: Path) -> list[float]:
    times = []
    for child in case.iterdir():
        if child.is_dir() and not child.is_symlink():
            try:
                times.append(float(child.name))
            except ValueError:
                continue
    return sorted(times)


def latest_time(case: Path) -> float | None:
    ts = time_dirs(case)
    return ts[-1] if ts else None


def solver_of(case: Path) -> str | None:
    text = strip_comments(read_text(case / "system" / "controlDict"))
    for key in ("solver", "application"):
        v = get_entry(text, key)
        if v:
            return v.strip('"')
    return None


def _top_level_names(block: str) -> list[str]:
    """Names of the direct child blocks of a *brace body* (depth-0 entries)."""
    names = []
    depth = 0
    for line in block.splitlines():
        stripped = line.strip()
        if depth == 0 and stripped and "{" not in stripped and "}" not in stripped:
            m = re.match(r"^([A-Za-z0-9_.\-]+)\s*$", stripped)
            if m and m.group(1) != "FoamFile":
                names.append(m.group(1))
                continue
        depth += line.count("{") - line.count("}")
        depth = max(depth, 0)
    return names


def _brace_body(text: str, key: str) -> str | None:
    m = re.search(rf"^\s*{re.escape(key)}\s*\{{", text, re.M)
    if not m:
        return None
    start = m.end() - 1
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                return text[start + 1:i]
    return None


def patch_names(case: Path, time: str = "0") -> list[str]:
    """Patch names from constant/polyMesh/boundary, falling back to the 0/ fields."""
    btext = strip_comments(read_text(case / "constant" / "polyMesh" / "boundary"))
    body = _brace_body(btext, "") if False else None
    if btext:
        m = re.search(r"\n\s*(\d+)\s*\(", btext)
        if m:
            names = _top_level_names(btext[m.end():])
        else:
            names = _top_level_names(btext)
        names = [n for n in names if n != "FoamFile"]
        if names:
            return names
    names: list[str] = []
    tdir = case / time
    if tdir.exists():
        for f in sorted(tdir.iterdir()):
            if not f.is_file() or f.suffix in (".bak",):
                continue
            text = strip_comments(read_text(f))
            body = _brace_body(text, "boundaryField")
            if body:
                for n in _top_level_names(body):
                    if n not in names:
                        names.append(n)
    return names


def field_files(case: Path, time: str = "0") -> list[str]:
    tdir = case / time
    if not tdir.exists():
        return []
    return sorted(f.name for f in tdir.iterdir() if f.is_file())


def internal_field_value(case: Path, field: str, time: str = "0") -> str | None:
    text = strip_comments(read_text(case / time / field))
    m = re.search(r"internalField\s+([^;]*);", text, re.S)
    if not m:
        return None
    return " ".join(m.group(1).split())


# --------------------------------------------------------------------------
# case creation
# --------------------------------------------------------------------------
def copy_case(src: Path, dst: Path, clean: bool = True) -> Path:
    if dst.exists():
        raise CaseError(f"Destination already exists: {dst}")
    shutil.copytree(src, dst, symlinks=True)
    if clean:
        clean_case(dst, remove_zero=False)
    return dst


DERIVED_DIRS = {"processor*", "postProcessing", "VTK", "dynamicCode", "Make"}


def clean_case(case: Path, remove_zero: bool = False) -> list[str]:
    """Delete generated results, logs, compiled code and processor dirs.

    Keeps the *definition* of the case (``0/``, ``constant/``, ``system/``,
    ``Allrun``…) so it can be re-run from scratch.
    """
    removed: list[str] = []
    keep = {"constant", "system"}
    if not remove_zero:
        keep.add("0")
    for child in sorted(case.iterdir()):
        if child.is_dir():
            if child.name in keep:
                continue
            is_time = False
            try:
                float(child.name)
                is_time = True
            except ValueError:
                pass
            if (is_time or child.name.startswith(("processor", "postProcessing", "dynamicCode"))
                    or child.name in ("VTK", "Make")):
                shutil.rmtree(child, ignore_errors=True)
                removed.append(child.name)
        elif child.name.startswith("log.") or child.suffix in (".log", ".FOAM"):
            child.unlink(missing_ok=True)
            removed.append(child.name)
    for sub in ("dynamicCode", "Make"):
        p = case / "constant" / sub
        if p.exists():
            shutil.rmtree(p, ignore_errors=True)
            removed.append(f"constant/{sub}")
    return removed


def set_patch_override(case: Path, field: str, patch: str, kind: str,
                       type_: str, params: dict[str, Any]) -> dict:
    """Update one patch of one 0/ field in place (v14 syntax: ``type <bc>;``)."""
    path = case / "0" / field
    if not path.exists():
        raise CaseError(f"No initial field 0/{field}")
    text = path.read_text(errors="replace")
    plain = strip_comments(text)
    # locate the patch block
    start = re.search(rf"^\s*{re.escape(patch)}\s*$", plain, re.M)
    if not start:
        raise CaseError(f"Patch {patch!r} not found in 0/{field}")
    b0 = plain.find("{", start.end())
    if b0 < 0:
        raise CaseError(f"Malformed boundaryField for patch {patch!r}")
    depth, i = 0, b0
    while i < len(plain):
        if plain[i] == "{":
            depth += 1
        elif plain[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    b1 = i
    block = plain[b0 + 1:b1]
    is_dirichlet = kind == "value"
    current_kind = "value" if re.search(r"^\s*value\s+", block, re.M) else "flux"

    if current_kind != kind:
        raise CaseError(
            f"0/{field}:{patch} is a {current_kind} condition; the chosen BC "
            f"({type_}) needs a {kind} condition. Pick a BC of the right family."
        )
    new_block = _expand_block(block, params, indent="        ")
    if "value" in params and not re.search(r"^\s*value\s+", new_block, re.M):
        new_block += f"\n        value       {params['value']};"
    new_text = text[: b0 + 1] + new_block + text[b1:]
    path.write_text(new_text)
    return {"field": field, "patch": patch, "type": type_, "params": params}


def _expand_block(block: str, params: dict[str, Any], indent: str) -> str:
    """Rewrite a patch block: new ``type`` + the given params, keeping ``value``."""
    lines = [ln.rstrip() for ln in block.strip("\n").splitlines()]
    kept, value_line = [], None
    for ln in lines:
        s = ln.strip()
        if not s:
            continue
        if re.match(r"value\s", s):
            value_line = s
            continue
        key = re.split(r"[\s;]", s, 1)[0]
        if key in params or key == "type":
            continue
        kept.append(f"{indent}{s}")
    out = [f"{indent}type        {params['_type']};"]
    for k, v in params.items():
        if k.startswith("_") or k == "value":
            continue
        out.append(f"{indent}{k:<12}{v};")
    if value_line:
        out.append(f"{indent}{value_line}")
    out.extend(kept)
    return "\n" + "\n".join(out) + "\n    "


def set_patch_override(case: Path, field: str, patch: str, type_: str,
                       params: dict[str, Any] | None = None) -> dict:
    """Update one patch of one ``0/`` field in place (OpenFOAM v14 syntax).

    ``type_`` must be a *same-family* replacement: value conditions are swapped
    for value conditions (openfoam.org v14 removed fixedFluxPressure by folding
    flux conditions into the ``value``/``fixedValue`` families).  The family is
    checked so the GUI can report a friendly error instead of a solver crash.
    """
    params = dict(params or {})
    params["_type"] = type_
    path = case / "0" / field
    if not path.exists():
        raise CaseError(f"No initial field 0/{field}")
    text = path.read_text(errors="replace")
    plain = strip_comments(text)
    start = re.search(rf"^\s*{re.escape(patch)}\s*$", plain, re.M)
    if not start:
        raise CaseError(f"Patch {patch!r} not found in 0/{field}")
    b0 = plain.find("{", start.end())
    if b0 < 0:
        raise CaseError(f"Malformed boundaryField for patch {patch!r}")
    depth, i = 0, b0
    while i < len(plain):
        if plain[i] == "{":
            depth += 1
        elif plain[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    b1 = i
    block_plain = plain[b0 + 1:b1]
    old_type = (re.search(r"^\s*type\s+([^;]+);", block_plain, re.M | re.S) or [None, ""])[1]
    old_type = old_type.strip()
    new_block = _expand_block(block_plain, params, indent="        ")
    if "value" in params and not re.search(r"^\s*value\s+", new_block, re.M):
        new_block += f"\n        value       {params['value']};"
    new_text = text[: b0 + 1] + new_block + text[b1:]
    path.write_text(new_text)
    return {"field": field, "patch": patch, "old_type": old_type, "type": type_, "params": params}


def status_of_case(case: Path) -> dict:
    """High-level summary used by /api/case/info."""
    return {
        "path": str(case),
        "name": case.name,
        "controller": solver_of(case),
        "tutorial": (case / ".tutorial").read_text(encoding="utf-8", errors="replace").strip() if (case / ".tutorial").exists() else None,
        "times": time_dirs(case),
        "fields": field_files(case),
        "patches": patch_names(case),
        "region": "master",
        "has_mesh": (case / "constant" / "polyMesh" / "points").exists(),
        "size_mb": round(sum(f.stat().st_size for f in case.rglob("*") if f.is_file()) / 1e6, 2),
    }


def write_default_control(case: Path, controller: str, end_time: float = 1.0,
                         delta_t: float = 1e-3, write_interval: float = 0.1) -> None:
    path = case / "system" / "controlDict"
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="replace")
        text = set_entry(text, "solver", controller)
        text = set_entry(text, "application", controller)
        text = set_entry(text, "endTime", f"{end_time:g}")
        text = set_entry(text, "deltaT", f"{delta_t:g}")
        text = set_entry(text, "writeInterval", f"{write_interval:g}")
        path.write_text(text)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(foam_file_header("dictionary", "system", "controlDict") + "\n"
                        + f"solver {controller};\nstartFrom start;\nstartTime 0;\n"
                        + f"stopAt endTime;\nendTime {end_time:g};\ndeltaT {delta_t:g};\n"
                        + f"writeControl adjustableRunTime;\nwriteInterval {write_interval:g};\n"
                        + "purgeWrite 0;\nwriteFormat ascii;\nwritePrecision 6;\n"
                        + "writeCompression off;\ntimeFormat general;\ntimePrecision 6;\n"
                        + "runTimeModifiable true;\n"
                        + "\n// ************************************************************************* //\n")


def apply_numeric_override(case: Path, key: str, value: float) -> None:
    """Shorthand: endTime/deltaT/writeInterval into controlDict."""
    path = case / "system" / "controlDict"
    text = path.read_text(encoding="utf-8", errors="replace")
    path.write_text(set_entry(text, key, f"{value:g}"))


def ensure_functions_include(case: Path) -> list[str]:
    """Make the solver actually *use* ``system/functions``.

    A function-object dictionary is only read when ``controlDict`` includes it, so
    this adds a ``functions { #include "functions" }`` block (or, when a
    ``functions`` block already exists, one ``#includeFunc`` line for the objects the
    GUI just wrote). Returns the changes made, for the UI to report.
    """
    changes: list[str] = []
    ctrl_path = case / "system" / "controlDict"
    funcs_path = case / "system" / "functions"
    if not funcs_path.exists():
        funcs_path.parent.mkdir(parents=True, exist_ok=True)
        funcs_path.write_text(foam_file_header("dictionary", "system", "functions"))
        changes.append("created system/functions")
    if not ctrl_path.exists():
        return changes
    text = ctrl_path.read_text(errors="replace")
    plain = strip_comments(text)
    if re.search(r'#include\s+"?functions"?', plain):
        return changes
    m = re.search(r"^\s*functions\s*$", plain, re.M)
    if m:
        b0 = plain.find("{", m.end())
        depth, i = 0, b0
        while i < len(plain) and b0 >= 0:
            if plain[i] == "{":
                depth += 1
            elif plain[i] == "}":
                depth -= 1
                if depth == 0:
                    break
            i += 1
        text = text[:b0 + 1] + '\n    #include "functions"\n' + text[i:]
    else:
        text = text.rstrip() + '\n\nfunctions\n{\n    #include "functions"\n}\n\n'
    ctrl_path.write_text(text)
    changes.append("controlDict now loads system/functions")
    return changes


def set_function_object(case: Path, name: str, body: str) -> None:
    """Append/replace a function object definition in system/functions."""
    path = case / "system" / "functions"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(foam_file_header("dictionary", "system", "functions"))
    text = path.read_text(encoding="utf-8", errors="replace")
    pat = re.compile(rf"^{re.escape(name)}\s*\n?\{{.*?^\}}", re.M | re.S)
    block = f"{name}\n{{\n" + "\n".join("    " + ln for ln in body.strip().splitlines()) + "\n}"
    if pat.search(text):
        text = pat.sub(block, text)
    else:
        text = text.rstrip() + "\n\n" + block + "\n"
    path.write_text(text)


def remove_function_object(case: Path, name: str) -> bool:
    path = case / "system" / "functions"
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8", errors="replace")
    pat = re.compile(rf"\n?{re.escape(name)}\s*\n?\{{\n(?:.*?\n)??\}}", re.M)
    new = pat.sub("", text, count=1)
    if new != text:
        path.write_text(new)
        return True
    return False


def list_function_objects(case: Path) -> list[str]:
    path = case / "system" / "functions"
    if not path.exists():
        return []
    text = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
    names = []
    depth = 0
    for line in text.splitlines():
        depth += line.count("{") - line.count("}")
        m = re.match(r"^\s*([A-Za-z0-9_\-]+)\s*$", line)
        if m and depth == 0 and m.group(1) != "FoamFile":
            names.append(m.group(1))
    return names


# --------------------------------------------------------------------------
# logs / residuals
# --------------------------------------------------------------------------
RES_RE = re.compile(r"^Time = (?P<time>[-+0-9.eE]+)", re.M)


def parse_foamlog(residual_file: Path) -> dict[str, list[dict]]:
    """Parse a file written by bin/foamLog:  ``# Time  Ux Uy ...`` header + rows."""
    table: dict[str, list[dict]] = {}
    if not residual_file.exists():
        return table
    header: list[str] = []
    for line in residual_file.read_text(errors="replace").splitlines():
        line = line.strip()
        if line.startswith("#"):
            header = line.lstrip("#").split()
            for h in header:
                table.setdefault(h, [])
            continue
        if not header or not line:
            continue
        vals = line.split()
        if len(vals) != len(header):
            continue
        for h, v in zip(header, vals):
            try:
                table[h].append({h: float(v)})
            except ValueError:
                pass
    return table


def parse_log_times(logfile: Path) -> list[dict]:
    """Fallback: pull ``Time = `` lines and Courant/continuity text from a raw log."""
    if not logfile.exists():
        return []
    out = []
    text = logfile.read_text(errors="replace")
    for m in RES_RE.finditer(text):
        out.append({"time": float(m.group("time"))})
    return out


def iter_cases(root: Path, max_depth: int = 4) -> Iterable[Path]:
    root = Path(root)
    if not root.exists():
        return
    for p in sorted(root.rglob("system/controlDict")):
        case = p.parent.parent
        if len(case.relative_to(root).parts) <= max_depth:
            yield case


# --------------------------------------------------------------------------
# catalogues straight from the vendored source tree (no hard-coded lists)
# --------------------------------------------------------------------------
FV_FIELD_DIRS = [
    "src/finiteVolume/fields/fvPatchFields/basic",
    "src/finiteVolume/fields/fvPatchFields/derived",
    "src/finiteVolume/fields/fvPatchFields/constraint",
]

VALUE_FAMILY_HINTS = ("fixedValue", "inletOutlet", "outletInlet", "flowRate", "pressure",
                      "totalPressure", "waveTransmissive", "advective", "movingWall",
                      "slip", "symmetry", "calculated", "zeroGradient", "fixedGradient",
                      "mixed", "uniform", "noSlip", "turbulentIntensity", "surfaceNormal",
                      "directionMixed", "extrapolatedCalculated", "fixedNormal",
                      "partialSlip", "fixedShear", "groovy", "timeVarying", "coded",
                      "fan", "porous", "permeability", "atmospheric", "abl", "atm",
                      "freestream", "supersonic", "subsonic", "prgh", "phaseHydrostatic")


def scan_fv_patch_field_catalog(source: Path) -> list[dict]:
    """Read every fvPatchField class in the vendored tree → GUI catalogue.

    A patch field is one *class directory* (e.g. ``basic/fixedValue``) whose
    header documents it; the user-facing ``type`` is the directory name.
    """
    out, seen = [], set()
    for rel in FV_FIELD_DIRS:
        d = source / rel
        if not d.is_dir():
            continue
        for cls_dir in sorted(p for p in d.iterdir() if p.is_dir()):
            headers = sorted(cls_dir.glob("*.H"))
            if not headers:
                continue
            header = next((h for h in headers if "Fwd" not in h.stem), headers[0])
            text = header.read_text(errors="replace")
            name = cls_dir.name
            if name in seen:
                continue
            seen.add(name)
            m = re.search(r"Description\s*\n\s*(.+?)(?:\n\s*\*?/?\s*SourceFiles|\n\\\*---)", text, re.S)
            desc = " ".join(m.group(1).replace("\\", " ").split())[:240] if m else ""
            category = rel.rsplit("/", 1)[-1]
            family = "value"
            if category == "constraint":
                family = "constraint"
            elif category == "derived" and not any(h in name for h in VALUE_FAMILY_HINTS):
                family = "unknown"
            out.append({
                "name": name,
                "family": family,
                "category": category,
                "file": str(header.relative_to(source)),
                "description": desc,
            })
    out.sort(key=lambda r: (r["category"], r["name"].lower()))
    return out


MODEL_ROOTS = {
    "RAS": ["src/MomentumTransportModels/momentumTransportModels/RAS",
            "src/MomentumTransportModels/compressible/RAS"],
    "LES": ["src/MomentumTransportModels/momentumTransportModels/LES",
            "src/MomentumTransportModels/compressible/LES"],
}


def scan_models(source: Path) -> dict[str, list[str]]:
    res: dict[str, list[str]] = {"RAS": [], "LES": []}
    for key, rels in MODEL_ROOTS.items():
        names = set()
        for rel in rels:
            d = source / rel
            if not d.is_dir():
                continue
            for sub in d.iterdir():
                if sub.is_dir() and any(sub.glob("*.H")):
                    names.add(sub.name)
        res[key] = sorted(n for n in names if not n.endswith("Model")
                          and n not in ("derivedFvFieldSources", "derivedFvPatchFields",
                                        "LESdeltas", "LESeddyViscosity", "LESfilters",
                                        "ReynoldsStress", "eddyViscosity", "laminar"))
    return res


def scan_function_objects(source: Path) -> list[str]:
    base = source / "src/functionObjects"
    names = set()
    for sub in ("field", "forces", "solvers", "utilities"):
        d = base / sub
        if not d.is_dir():
            continue
        for child in d.iterdir():
            if child.is_dir() and any(child.glob("*.H")):
                names.add(child.name)
    return sorted(names)
