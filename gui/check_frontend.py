#!/usr/bin/env python3
"""Static sanity check for the front-end modules.

There is no browser in the build sandbox, so this script catches the mistakes
that a browser would otherwise report only at runtime, in the console:

* a syntax error (``node --check``),
* an ``import { x } from '../app.js'`` where ``app.js`` exports no ``x``,
* a view module that does not export the ``render…`` function the router calls,
* an ``id="foo"`` element that a view later queries but never renders
  (typo detector),
* a WebSocket/bus handler registered for a message ``kind`` that the backend
  never publishes.

Exit code 0 = clean. Run it after editing anything in ``gui/frontend``::

    python3 gui/check_frontend.py
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FE = ROOT / "gui" / "frontend"
BACK = ROOT / "gui" / "backend"

IMPORT_RE = re.compile(r"import\s*\{([^}]*)\}\s*from\s*['\"]([^'\"]+)['\"]")
EXPORT_RE = re.compile(r"export\s+(?:async\s+)?(?:function|const|let|var|class)\s+([A-Za-z0-9_$]+)"
                       r"|export\s*\{([^}]*)\}")
ID_DEF_RE = re.compile(r'id="([^"]+)"')
ID_USE_RE = re.compile(r"querySelector\(\s*['\"]#([A-Za-z0-9_-]+)['\"]")


def exported_names(src: str) -> set[str]:
    names: set[str] = set()
    for m in EXPORT_RE.finditer(src):
        if m.group(1):
            names.add(m.group(1))
        else:
            for part in m.group(2).split(","):
                part = part.strip()
                if not part:
                    continue
                names.add(part.split(" as ")[-1].strip())
    return names


def main() -> int:
    problems: list[str] = []
    files = sorted(FE.rglob("*.js"))
    if not files:
        print("no JS files found", file=sys.stderr)
        return 2

    exports: dict[Path, set[str]] = {}
    for f in files:
        exports[f] = exported_names(f.read_text())

    node = shutil.which("node")
    import tempfile
    tmpdir = Path(tempfile.mkdtemp(prefix="fecheck-"))
    for f in files:
        src = f.read_text()
        if node:
            # copy to a .mjs so node parses it as an ES module (views use import/export
            # and template literals; a `.js` copy can be parsed as CommonJS and slip through)
            probe = tmpdir / (f.relative_to(FE).as_posix().replace("/", "_") + ".mjs")
            probe.write_text(src)
            r = subprocess.run([node, "--check", str(probe)], capture_output=True, text=True)
            if r.returncode != 0:
                msg = r.stderr.strip().replace(str(probe), str(f.relative_to(ROOT)))
                problems.append(f"{msg[:800]}")
        for names, spec in IMPORT_RE.findall(src):
            if not spec.startswith("."):
                continue
            target = (f.parent / spec).resolve()
            if target not in exports:
                problems.append(f"{f.relative_to(ROOT)}: imports '{spec}' which does not exist")
                continue
            have = exports[target]
            for name in [n.strip() for n in names.split(",") if n.strip()]:
                if name not in have:
                    problems.append(
                        f"{f.relative_to(ROOT)}: imports {{ {name} }} from {spec}, "
                        f"but {spec} does not export it (has: {', '.join(sorted(have))})")

    # router <-> view contract
    app = (FE / "js" / "app.js").read_text()
    for tab in re.findall(r"data-nav=\"([a-z]+)\"", (FE / "index.html").read_text()):
        mod = FE / "js" / "views" / f"{tab}.js"
        if not mod.exists():
            problems.append(f"index.html: nav '{tab}' has no view module")
            continue
        fn = "render" + tab.capitalize()
        if fn not in exports[mod]:
            problems.append(f"{mod.relative_to(ROOT)}: missing export {fn}() (router expects it)")
        if tab not in app:
            problems.append(f"app.js: router does not mention '{tab}'")

    # id typo detector, per view file
    for f in files:
        src = f.read_text()
        defined = set(ID_DEF_RE.findall(src))
        used = set(ID_USE_RE.findall(src))
        if f.name == "app.js":
            defined |= set(ID_DEF_RE.findall((FE / "index.html").read_text()))
        for name in sorted(used - defined):
            problems.append(f"{f.relative_to(ROOT)}: querySelector('#{name}') but no id=\"{name}\" in that module")

    # bus kinds
    published = set(re.findall(r'["\']kind["\']\s*:\s*["\']([a-z]+)["\']',
                               (BACK / "bus.py").read_text()))
    for f in files:
        for kind in set(re.findall(r"on\(\s*['\"]([a-z]+)['\"]", f.read_text())):
            if published and kind not in published:
                problems.append(f"{f.relative_to(ROOT)}: listens for bus kind '{kind}' "
                                f"which bus.py never publishes {sorted(published)}")

    # Number formatting is used by every page, and a trailing-zero bug there printed
    # "108 cells" for 1080 for an entire release. app.js needs a DOM to import, so
    # exercise the function body directly instead of the module.
    if node:
        src = (FE / "js" / "app.js").read_text()
        mm = re.search(r"\n  num\(v, d = 3\) \{([\s\S]*?)\n  \},", src)
        if mm:
            probe = tmpdir / "fmtprobe.cjs"
            cases = [[1080, 0, "1080"], [100, 0, "100"], [233800, 0, "2.34e+5"],
                     [1.5, 3, "1.5"], [0, 0, "0"], [0.0001, 3, "1.00e-4"]]
            probe.write_text(
                "const f = (v, d) => {" + mm.group(1) + "};\n"
                "const cases = " + json.dumps(cases) + ";\n"
                "const bad = cases.filter(([v, d, w]) => f(v, d) !== w)"
                ".map(([v, d, w]) => `${v} -> ${f(v, d)} (want ${w})`);\n"
                "if (bad.length) { console.log(bad.join('; ')); process.exit(3); }\n")
            r = subprocess.run([node, str(probe)], capture_output=True, text=True, timeout=30)
            if r.returncode == 3:
                problems.append(f"app.js fmt.num() mis-formats numbers: {r.stdout.strip()}")

    if problems:
        print(f"{len(problems)} problem(s):\n")
        for p in problems:
            print(" •", p)
        return 1
    print(f"front-end OK — {len(files)} modules checked, all imports and ids resolve")
    return 0


if __name__ == "__main__":
    sys.exit(main())
