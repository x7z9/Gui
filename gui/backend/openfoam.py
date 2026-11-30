"""
FoamFlow Studio — OpenFOAM v14 installation, probe and build.

The GUI has to work on three kinds of machines:

1. **OpenFOAM already installed**  → just probe and use it.
2. **Source present, not compiled** → the vendored tree in this repo, built with
   ``./Allwmake`` (a 30–60 min job that is streamed to the browser).
3. **Nothing installed**            → show the exact apt/dnf commands.

Everything here is *read-only planning* plus a *managed build job*; nothing runs
until the user presses a button (or the installer package for that button).
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
from pathlib import Path

from . import config as C
from .config import SUBPROCESS_TEXT

# Packages the OpenFOAM Foundation lists for building v14 on Debian/Ubuntu,
# plus the optional pre/post-processing tools the GUI can drive.
APT_BUILD = [
    "build-essential", "cmake", "git", "ca-certificates",
    "flex", "bison", "zlib1g-dev", "libboost-system-dev", "libboost-thread-dev",
    "libcgal-dev", "libfftw3-dev", "libgmp-dev", "libmpfr-dev",
    "libopenmpi-dev", "openmpi-bin", "libscotch-dev", "libptscotch-dev",
    "libmetis-dev", "libparmetis-dev",
]
APT_PREPOST = ["paraview", "python3", "python3-pip", "python3-numpy",
               "python3-matplotlib", "gnuplot", "gmsh", "freecad"]
APT_RUNTIME_PY = ["python3-numpy", "python3-matplotlib", "python3-pandas"]

DNF_BUILD = ["gcc", "gcc-c++", "cmake", "flex", "bison", "zlib-devel",
             "boost-devel", "CGAL-devel", "fftw-devel", "gmp-devel", "mpfr-devel",
             "openmpi-devel", "scotch-devel", "ptscotch-devel", "metis-devel"]

WM_DEFAULT = "linux64GccDPInt32Opt"


# --------------------------------------------------------------------------
# probe
# --------------------------------------------------------------------------
def _run(cmd: list[str], timeout: int = 15, env: dict | None = None) -> tuple[int, str]:
    try:
        p = subprocess.run(cmd, capture_output=True, timeout=timeout,
                           env=env or os.environ.copy(), **SUBPROCESS_TEXT)
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 127, str(exc)


def _openfoam_env() -> dict:
    """Environment with OpenFOAM's etc/bashrc sourced (best effort, no shell state)."""
    env = os.environ.copy()
    bashrc = None
    for cand in (C.OF_BASHRC, C.OF_SOURCE / "etc" / "bashrc"):
        if cand.exists():
            bashrc = cand
            break
    if not bashrc:
        return env
    script = f"source '{bashrc}' >/dev/null 2>&1; env -0"
    code, out = _run(["bash", "-c", script], timeout=30)
    if code == 0 and "\0" in out:
        for item in out.split("\0"):
            if "=" in item:
                k, v = item.split("=", 1)
                env[k] = v
    return env


def unsupported_native() -> str | None:
    """Windows has no native OpenFOAM build; say it once, clearly.

    The GUI, the demo solver, case editing and all post-processing work on
    Windows, so this is a statement about the *solver*, not a refusal to start.
    """
    import platform
    if platform.system() == "Windows" and not os.environ.get("WSL_DISTRO_NAME"):
        return ("OpenFOAM v14 has no native Windows build. Install WSL2 (wsl --install), "
                "build or install OpenFOAM v14 inside it, then start FoamFlow from inside "
                "WSL — or set FOAMGUI_OF_USER_DIR to a WSL installation you can reach. "
                "The GUI's demo solver and all post-processing work here already.")
    return None


def probe(refresh: bool = False) -> dict:
    """Is OpenFOAM usable, where is it, and which binaries exist?"""
    if C.OF_PROBE_FILE.exists() and not refresh:
        try:
            cached = json.loads(C.OF_PROBE_FILE.read_text(encoding="utf-8", errors="replace"))
            if cached.get("installed"):
                # cheap re-validation: binary still there?
                bin_ = cached.get("env", {}).get("FOAM_APPBIN")
                if bin_ and Path(bin_, "foamRun").exists():
                    return cached
        except Exception:
            pass

    native = unsupported_native()
    if native:
        return {"installed": False, "version": None, "can_build": False,
                "build_missing": [], "binaries": {}, "env": {}, "hint": native,
                "native": "unsupported-platform"}
    env = _openfoam_env()
    appbin = Path(env.get("FOAM_APPBIN", C.OF_PLATFORM_BIN))
    libbin = Path(env.get("FOAM_LIBBIN", appbin.parent / "lib"))
    foam_run = appbin / "foamRun"
    installed = foam_run.exists() and any(libbin.glob("libOpenFOAM.so"))

    checks = {}
    for name in ("foamRun", "blockMesh", "snappyHexMesh", "checkMesh",
                 "decomposePar", "reconstructPar", "postProcess", "foamToVTK",
                 "foamDictionary", "foamLog", "paraFoam", "surfaceCheck",
                 "extrudeMesh", "createPatch", "createBaffles", "renumberMesh"):
        p = appbin / name
        checks[name] = {"path": str(p) if p.exists() else None, "ok": p.exists()}

    version = None
    for marker in (appbin / "foamRun", C.OF_SOURCE / "etc" / "bashrc"):
        if marker.exists():
            txt = marker.read_text(errors="replace")[:4000]
            import re
            m = re.search(r"Version:\s*(\d+)", txt)
            if m:
                version = m.group(1)
                break
    version = version or (env.get("WM_PROJECT_VERSION") or "14")

    distro = _distro()
    result = {
        "installed": bool(installed),
        "version": version,
        "distro": distro,
        "env": {
            "WM_PROJECT_DIR": env.get("WM_PROJECT_DIR"),
            "FOAM_APPBIN": str(appbin) if installed else None,
            "FOAM_LIBBIN": str(libbin) if installed else None,
            "WM_OPTIONS": env.get("WM_OPTIONS", WM_DEFAULT),
            "WM_COMPILER": env.get("WM_COMPILER", "Gcc"),
            "WM_MPLIB": env.get("WM_MPLIB", "SYSTEMOPENMPI"),
        },
        "binaries": checks,
        "source": {
            "path": str(C.OF_SOURCE),
            "present": (C.OF_SOURCE / "Allwmake").exists(),
            "thirdparty": str(C.THIRDPARTY),
            "thirdparty_present": (C.THIRDPARTY / "Allwmake").exists(),
        },
        "thirdparty_tools": {
            "paraview": shutil.which("paraview") is not None,
            "python3": shutil.which("python3") is not None,
            "pip3": shutil.which("pip3") is not None,
            "gmsh": shutil.which("gmsh") is not None,
        },
        "python": {"executable": shutil.which("python3"), "version": platform.python_version()},
        "cores": os.cpu_count() or 2,
        # what a real Allwmake needs; the Install page turns each False into a command
        # ``wmake`` is part of the vendored tree (OpenFOAM-14/wmake), so it is not
        # expected on PATH before the build — only the system toolchain is listed.
        "build_tools": {tool: bool(shutil.which(tool)) for tool in
                        ("g++", "gcc", "make", "cmake", "flex", "bison", "mpicxx", "git")},
    }
    missing = [t for t, ok in result["build_tools"].items() if not ok]
    result["can_build"] = not missing
    result["build_missing"] = missing
    C.OF_PROBE_FILE.write_text(json.dumps(result, indent=2))
    return result


def _distro() -> dict:
    info = {"id": platform.system(), "version": "", "name": platform.platform()}
    try:
        for line in Path("/etc/os-release").read_text(encoding="utf-8", errors="replace").splitlines():
            k, _, v = line.partition("=")
            if k == "ID":
                info["id"] = v.strip('"')
            elif k == "VERSION_ID":
                info["version"] = v.strip('"')
            elif k == "PRETTY_NAME":
                info["name"] = v.strip('"')
    except OSError:
        pass
    return info


def apt_search(term: str = "openfoam") -> list[dict]:
    code, out = _run(["bash", "-c", f"apt-cache search {term} 2>/dev/null | sort | head -40"], timeout=40)
    rows = []
    for line in out.splitlines():
        name, _, desc = line.partition(" - ")
        if name.strip():
            rows.append({"name": name.strip(), "description": desc.strip()})
    return rows


# --------------------------------------------------------------------------
# install plan (what a human would type — shown as a checklist in the GUI)
# --------------------------------------------------------------------------
def install_plan() -> dict:
    d = _distro()
    apt = str(d.get("id", "")).lower() in ("ubuntu", "debian", "linuxmint", "pop")
    pkg = "apt" if apt else "dnf"
    build = APT_BUILD if apt else DNF_BUILD
    pre = APT_PREPOST if apt else ["paraview", "python3", "python3-numpy", "python3-matplotlib", "gnuplot", "gmsh"]
    inst = "sudo apt-get update && sudo apt-get install -y " if apt else "sudo dnf install -y "
    opt = {}
    if apt:
        opt = {
            "paraview": (inst + "paraview", "ParaView — 3-D viewer used by paraFoam / post-processing"),
            "python": (inst + "python3 python3-pip", "Python 3 — animation, plots, ML"),
            "gmsh": (inst + "gmsh", "Gmsh — external mesher (gmshToFoam)"),
            "gnuplot": (inst + "gnuplot", "gnuplot — quick terminal plots (optional)"),
        }
    else:
        opt = {
            "paraview": (inst + "paraview", "ParaView — 3-D viewer"),
            "python": (inst + "python3 python3-pip", "Python 3"),
            "gmsh": (inst + "gmsh", "Gmsh — external mesher"),
        }
    return {
        "platform": d,
        "steps": [
            {"id": "deps", "title": "1. Compiler & libraries (build dependencies)",
             "commands": [inst + " ".join(build)] if apt else [inst + " ".join(build)],
             "why": "OpenFOAM is C++: g++, flex/bison, MPI, Scotch/METIS, CGAL, FFTW…"},
            {"id": "source", "title": "2. Source code (already vendored in this repo)",
             "commands": [
                 f"mkdir -p ~/OpenFOAM && ln -sfn {C.OF_SOURCE} ~/OpenFOAM/OpenFOAM-14",
                 f"ln -sfn {C.THIRDPARTY} ~/OpenFOAM/ThirdParty-14",
                 "source ~/OpenFOAM/OpenFOAM-14/etc/bashrc",
             ],
             "why": "OpenFOAM expects $FOAM_INST_DIR/OpenFOAM-14 — a symlink avoids copying 200 MB"},
            {"id": "build", "title": "3. Build the libraries and solvers",
             "commands": ["cd ~/OpenFOAM/OpenFOAM-14 && ./Allwmake -j $(nproc)"],
             "why": "Produces platforms/linux64GccDPInt32Opt/{bin,lib} — run it from the Build page so the console streams here"},
            {"id": "env", "title": "4. Make it available in every shell",
             "commands": ['echo "source ~/OpenFOAM/OpenFOAM-14/etc/bashrc" >> ~/.bashrc'],
             "why": "Gives you foamRun, blockMesh, … and the GUI's environment probe"},
            {"id": "check", "title": "5. Verify",
             "commands": ["foamRun -help | head -3", "mkdir -p $FOAM_RUN && cp -r $FOAM_TUTORIALS/incompressibleFluid/pitzDaily $FOAM_RUN/ && cd $FOAM_RUN/pitzDaily && ./Allrun"],
             "why": "A known-good tutorial proves the toolchain works"},
        ],
        "options": opt,
        "python": "python3 -m pip install -r gui/requirements.txt",
        "apt_openfoam": apt_search() if apt else [],
        "notes": [
            "Ubuntu/Debian packages named 'openfoam' are usually much older than v14 — "
            "this repo builds the official v14 sources instead.",
            "ParaView must match the OpenFOAM version for paraFoam; the ThirdParty "
            "makeParaView script can fetch a matching one.",
            "Building needs ~6 GB disk and 3+ GB RAM; use -j <cores> to speed it up.",
        ],
    }


# --------------------------------------------------------------------------
# environment for running OpenFOAM commands from the GUI
# --------------------------------------------------------------------------
def runtime_env(extra: dict | None = None) -> dict:
    """FOAM_* / PATH / LD_LIBRARY_PATH for executing OpenFOAM binaries."""
    env = _openfoam_env()
    appbin = env.get("FOAM_APPBIN", str(C.OF_PLATFORM_BIN))
    libbin = env.get("FOAM_LIBBIN", str(C.OF_PLATFORM_BIN.parent / "lib"))
    for b in (appbin, str(C.OF_SOURCE / "bin"), str(C.OF_SOURCE / "wmake")):
        env["PATH"] = b + os.pathsep + env.get("PATH", "")
    env["LD_LIBRARY_PATH"] = os.pathsep.join(
        [libbin, env.get("FOAM_USER_LIBBIN", ""), env.get("FOAM_EXT_LIBBIN", ""),
         env.get("LD_LIBRARY_PATH", "")])
    env["FOAM_PROJECT_DIR"] = env.get("WM_PROJECT_DIR", str(C.OF_SOURCE))
    env["FOAMGUI"] = "1"
    env["TERM"] = "xterm-256color"
    env["PYTHONUNBUFFERED"] = "1"
    if extra:
        env.update(extra)
    return env


def env_snippet() -> str:
    """Shell text the terminal/runner can source to look exactly like a user's shell."""
    return (
        f'export FOAM_INST_DIR="{C.OF_USER_DIR}"\n'
        f'[ -f "{C.OF_BASHRC}" ] && source "{C.OF_BASHRC}"\n'
        f'export FOAMGUI=1\n'
    )


# --------------------------------------------------------------------------
# build job (streamed)
# --------------------------------------------------------------------------
def build_command(cores: int | None = None, clean: bool = False) -> tuple[list[str], str, dict]:
    """Command + cwd + env for compiling the vendored OpenFOAM-14 tree."""
    cores = cores or (os.cpu_count() or 2)
    script = []
    script.append(f'[ -f "{C.OF_BASHRC}" ] || {{ echo "OpenFOAM is not installed yet — run the install steps first"; exit 2; }}')
    script.append(f'source "{C.OF_BASHRC}" >/dev/null')
    if clean:
        script.append("wcleanPlatform >/dev/null 2>&1 || true")
    script.append(f'cd "{C.OF_SOURCE}"')
    script.append(f"./Allwmake -j {cores} 2>&1")
    script.append('echo "=== BUILD FINISHED: $(ls -d platforms/* 2>/dev/null | head -1) ==="')
    return (["bash", "-c", "; ".join(script)], str(C.OF_SOURCE),
            runtime_env({"WM_NCOMPPROCS": str(cores)}))


def prepare_symlinks() -> list[str]:
    """Create ~/OpenFOAM/{OpenFOAM-14,ThirdParty-14} symlinks pointing at the repo."""
    msgs = []
    C.OF_USER_DIR.mkdir(parents=True, exist_ok=True)
    for link, target in ((C.OF_USER_DIR / "OpenFOAM-14", C.OF_SOURCE),
                         (C.OF_USER_DIR / "ThirdParty-14", C.THIRDPARTY)):
        try:
            if link.is_symlink() or link.exists():
                if link.is_symlink() and link.resolve() == target.resolve():
                    msgs.append(f"ok  {link} -> {target}")
                    continue
                if link.is_symlink():
                    link.unlink()
                else:
                    msgs.append(f"skip {link} (exists, not a symlink)")
                    continue
            link.symlink_to(target)
            msgs.append(f"new {link} -> {target}")
        except OSError as exc:
            msgs.append(f"error {link}: {exc}")
    return msgs
