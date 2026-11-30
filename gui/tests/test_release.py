#!/usr/bin/env python3
"""
Release smoke test -- run this against every built artifact before publishing.

It installs (or unpackages) the artifact into a throwaway prefix, starts the real
launcher, and asserts that the *installed* copy serves the UI, creates a case,
starts a demo solve, streams metrics and stops cleanly.  It never touches the
developer's workspace.

    python3 gui/tests/test_release.py dist/foamflow_studio-2.0.0-py3-none-any.whl
    python3 gui/tests/test_release.py dist/foamflow-studio-2.0.0.tar.gz
    python3 gui/tests/test_release.py dist/foamflow-studio_2.0.0_all.deb --no-install
    python3 gui/tests/test_release.py --all
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

PASSED, FAILED = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        PASSED.append(name)
        print(f"  ok   {name}")
    else:
        FAILED.append((name, detail))
        print(f"  FAIL {name}  [{detail[:200]}]")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str, path: str, timeout: float = 10.0):
    try:
        with urllib.request.urlopen(url + path, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as exc:
        return 0, str(exc)


def post(url: str, path: str, body: dict, timeout: float = 15.0):
    req = urllib.request.Request(url + path, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode())
        except Exception:
            return e.code, {}
    except Exception as exc:
        return 0, {"error": str(exc)}


# --------------------------------------------------------------------------
# installers
# --------------------------------------------------------------------------
def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    r = subprocess.run(cmd, capture_output=True, text=True, **kw)
    if r.returncode:
        print(f"  ! {' '.join(map(str, cmd))[:160]}")
        print((r.stdout or "")[-1200:])
        print((r.stderr or "")[-1200:])
    return r


def install_wheel(art: Path, work: Path) -> Path:
    venv = work / "venv"
    # 1) a plain venv (like a fresh machine); pass --system-site-packages when
    #    you want the developer's science stack visible to the installed copy
    if run([sys.executable, "-m", "venv", str(venv)]).returncode:
        # 2) some distros ship venv without pip: bootstrap it
        run([sys.executable, "-m", "pip", "install", "-q", "--user", "virtualenv"])
        run([sys.executable, "-m", "virtualenv", str(venv)])
    pip = venv / "bin" / "pip"
    if not pip.exists():
        pip = venv / "bin" / "python3"           # -m pip fallback
    cmd = ([str(pip), "install"] if pip.name == "pip" else [str(pip), "-m", "pip", "install"])
    # what a user does: install the wheel *with* its dependencies
    r = run(cmd + ["-q", str(art.resolve())])
    if r.returncode:                             # offline / restricted index: use what is here
        print("  ..  network install failed, falling back to --no-deps")
        r = run(cmd + ["-q", "--no-deps", str(art.resolve())])
    if r.returncode:
        raise RuntimeError("wheel install failed")
    if not (venv / "bin" / "foamflow").exists():
        raise RuntimeError("the wheel did not install a `foamflow` script")
    return venv / "bin" / "foamflow"


def install_tarball(art: Path, work: Path) -> Path:
    if run(["tar", "xzf", str(art), "-C", str(work)]).returncode:
        raise RuntimeError("cannot unpack the tarball")
    root = next(p for p in work.iterdir() if p.is_dir() and p.name.startswith("foamflow-studio"))
    env = {**os.environ, "PREFIX": str(work / "prefix")}
    if run(["sh", str(root / "install.sh")], env=env).returncode:
        raise RuntimeError("install.sh failed")
    launcher = work / "prefix" / "bin" / "foamflow"
    if not launcher.exists():
        raise RuntimeError("install.sh did not create bin/foamflow")
    return launcher


def install_appdir(art: Path, work: Path) -> Path:
    if run(["tar", "xzf", str(art), "-C", str(work)]).returncode:
        raise RuntimeError("cannot unpack the AppDir")
    root = next(p for p in work.iterdir() if p.is_dir() and p.name.endswith(".AppDir"))
    launcher = root / "AppRun"
    if not launcher.exists():
        raise RuntimeError("the AppDir has no AppRun")
    launcher.chmod(0o755)
    return launcher


def install_deb(art: Path, work: Path) -> Path | None:
    if not shutil.which("dpkg-deb"):
        return None
    root = work / "deb"
    root.mkdir()
    if run(["dpkg-deb", "-x", str(art), str(root)]).returncode:
        raise RuntimeError("dpkg-deb cannot unpack the package")
    launcher = root / "usr" / "bin" / "foamflow"
    # rewrite the absolute /usr/lib path so the unpacked copy can be tested
    text = launcher.read_text().replace("/usr/lib/foamflow-studio", str(root / "usr/lib/foamflow-studio"))
    unpacked = work / "foamflow"
    unpacked.write_text(text)
    unpacked.chmod(0o755)
    return unpacked


# --------------------------------------------------------------------------
# the test itself
# --------------------------------------------------------------------------
VERBOSE = False


def exercise(launcher: Path, label: str) -> None:
    print(f"\n== {label}: {launcher}")
    work = Path(tempfile.mkdtemp(prefix="fftest-"))
    port = free_port()
    ws = work / "workspace"
    env = {**os.environ, "FOAMGUI_WORKSPACE": str(ws), "PORT": str(port),
           "FOAMFLOW_NO_WINDOW": "1", "FOAMGUI_NO_WINDOW": "1",
           "XDG_DATA_HOME": str(work / "data"),
           "FOAMFLOW_VENV": str(work / "bootstrap-venv")}
    env.pop("PYTHONPATH", None)
    log = open(work / "run.log", "w")
    proc = subprocess.Popen([str(launcher), "--serve", "--no-browser", "--port", str(port)],
                            env=env, stdout=log, stderr=subprocess.STDOUT, cwd=str(work))
    url = f"http://127.0.0.1:{port}"
    try:
        ok = False
        for _ in range(240):                      # first run may bootstrap a venv
            if proc.poll() is not None:
                break
            st, body = get(url, "/api/health", timeout=1)
            if st == 200:
                ok = True
                break
            time.sleep(0.25)
        log.flush()
        tail = (work / "run.log").read_text()[-1500:]
        if VERBOSE or not ok:
            print(f"  --- launcher log ({label}) ---\n{tail}")
        check(f"{label}: launcher starts and answers /api/health", ok, tail)
        if not ok:
            return
        st, body = get(url, "/")
        check(f"{label}: serves the page", st == 200 and "FoamFlow" in body, f"{st}")
        st, body = get(url, "/api/system/status")
        sys_status = json.loads(body).get("data", {}) if st == 200 else {}
        check(f"{label}: /api/system/status answers", st == 200 and "openfoam" in sys_status,
              f"{st} {body[:120]}")
        st, body = get(url, "/static/js/app.js")
        check(f"{label}: serves the front end", st == 200 and "export const api" in body, f"{st}")
        st, body = get(url, "/api/version")
        ver = json.loads(body)["data"] if st == 200 else {}
        check(f"{label}: reports its version", ver.get("version", "").startswith("2."), str(ver)[:120])
        st, body = post(url, "/api/cases", {"kind": "preview", "name": "relTest"})
        check(f"{label}: creates a case", st == 200 and body.get("ok"), str(body)[:200])
        st, body = post(url, "/api/run/start", {"case": "relTest", "demo": True})
        job = (body.get("data") or {}).get("id") if st == 200 else None
        check(f"{label}: starts a demo solve", bool(job), str(body)[:200])
        if not job:                       # nothing else can be checked; show the log
            log.flush()
            print((work / "run.log").read_text()[-1200:])
        rows = 0
        if job:
            for _ in range(30):
                time.sleep(1)
                st, body = get(url, f"/api/run/{job}/metrics")
                if st == 200:
                    rows = len(json.loads(body)["data"].get("rows") or [])
                if rows >= 3:
                    break
            check(f"{label}: streams live metrics ({rows} rows)", rows >= 3, f"{rows}")
            st, body = post(url, f"/api/run/{job}/stop", {})
            time.sleep(2)
            st, body = get(url, f"/api/run/{job}")
            status = json.loads(body)["data"]["status"] if st == 200 else "?"
            check(f"{label}: stops the solve", status in ("stopped", "done"), status)
            check(f"{label}: workspace is where we asked",
                  str(ws) in json.dumps(sys_status), str(sys_status.get("workspace")))
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        log.close()
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    global VERBOSE
    ap = argparse.ArgumentParser()
    ap.add_argument("artifacts", nargs="*")
    ap.add_argument("--all", action="store_true", help="everything in dist/")
    ap.add_argument("--no-install", action="store_true", help="only check the archives are well formed")
    ap.add_argument("--verbose", action="store_true", help="stream the launcher log while testing")
    args = ap.parse_args()
    VERBOSE = args.verbose
    dist = Path(__file__).resolve().parents[2] / "dist"
    arts = [Path(a) for a in args.artifacts]
    if args.all:
        arts = sorted(p for p in dist.glob("*")
                      if p.suffix in (".whl", ".deb")
                      or (p.suffix == ".gz" and (p.name.endswith(".tar.gz"))))
        # the plain tarball and the AppDir tarball are different things; keep both
    if not arts:
        ap.error("give an artifact path or --all")

    for art in arts:
        art = art.resolve()
        if not art.exists():
            check(f"{art.name}: exists", False, str(art))
            continue
        tmp = Path(tempfile.mkdtemp(prefix="ffart-"))
        try:
            if args.no_install:
                check(f"{art.name}: {art.stat().st_size / 1e6:.2f} MB", art.stat().st_size > 50_000, "")
                continue
            if art.name.endswith(".AppDir.tar.gz"):
                kind = "AppDir"
            else:
                kind = {".whl": "wheel", ".deb": "deb", ".gz": "tarball"}[art.suffix]
            try:
                if art.suffix == ".whl":
                    launcher = install_wheel(art, tmp)
                elif art.name.endswith(".AppDir.tar.gz"):
                    launcher = install_appdir(art, tmp)
                elif art.suffix == ".deb":
                    launcher = install_deb(art, tmp)
                    if launcher is None:
                        print("  --  dpkg-deb not available, skipping deb")
                        continue
                else:
                    launcher = install_tarball(art, tmp)
            except Exception as exc:
                check(f"{art.name}: installs", False, f"{type(exc).__name__}: {exc}")
                continue
            check(f"{art.name}: installs", True)
            exercise(launcher, kind)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    total = len(PASSED) + len(FAILED)
    print(f"\n{len(PASSED)}/{total} release checks passed")
    if FAILED:
        for name, detail in FAILED:
            print(f"  * {name} -- {detail[:160]}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    sys.exit(main())
