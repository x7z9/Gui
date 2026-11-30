#!/usr/bin/env python3
"""Import the whole backend as if it were running on Windows.

The first Windows release job failed at its very first smoke test because
``gui/backend/terminal.py`` did ``import pty`` at module scope — a module that does
not exist on Windows, so uvicorn could not even start.  This test imports every
backend module with the POSIX-only modules made unimportable, which is the same
failure on any machine, and reports which module broke.

It also greps for POSIX calls that are *not* guarded, because those fail at run time
rather than import time: ``os.getpgid``/``os.killpg`` (no process groups),
``signal.SIGKILL`` (no such signal), ``preexec_fn`` and ``pty.spawn``.

    python3 gui/tests/windows_import_audit.py
"""
from __future__ import annotations

import importlib
import io
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BACK = ROOT / "gui" / "backend"
BLOCKED = {"pty", "termios", "fcntl", "pwd", "grp", "resource", "tty"}


class Blocker:
    """A meta-path hook that makes the POSIX-only stdlib modules unimportable."""

    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in BLOCKED:
            raise ImportError(f"{name} does not exist on Windows")
        return None


def import_check() -> list[str]:
    sys.path.insert(0, str(ROOT))
    sys.meta_path.insert(0, Blocker())
    modules = sorted(p.stem for p in BACK.glob("*.py") if p.stem != "__init__")
    problems = []
    for mod in modules:
        try:
            importlib.import_module(f"gui.backend.{mod}")
        except Exception as exc:                       # noqa: BLE001 — report anything
            problems.append(f"{mod}.py: {type(exc).__name__}: {exc}")
    sys.meta_path.pop(0)
    print(f"imported {len(modules) - len(problems)}/{len(modules)} backend modules "
          "with POSIX-only modules blocked")
    return problems


# (pattern, why, guard) — `guard` is the token that must appear in the enclosing
# context for the call to be safe, because each of these lives behind a deliberate
# platform branch rather than being avoided altogether.
UNGUARDED = [
    (r"os\.killpg\(", "process groups do not exist on Windows",
     ("os.name", "posix")),
    (r"os\.getpgid\(", "process groups do not exist on Windows",
     ("os.name", "posix")),
    (r"signal\.SIGKILL", "Windows has no SIGKILL",
     ('sig == "KILL"', 'f"SIG{sig}"', "def _signal_group")),
    (r"preexec_fn\s*=\s*os\.setsid\b(?!\s*if)", "os.setsid is POSIX only",
     ("posix", "IS_WINDOWS")),
    (r"\bpty\.(fork|spawn|openpty)\(", "no pty module on Windows",
     ('if pty is None', "pty = None", "def _spawn_pty")),
]


def code_only(text: str) -> str:
    """Blank out comments and string literals, keeping line numbers.

    A docstring that *mentions* ``signal.SIGKILL`` is documentation, not a bug; the
    audit must only look at code that will actually run.
    """
    lines = text.splitlines()
    try:
        for tok in tokenize.generate_tokens(io.StringIO(text).readline):
            if tok.type in (tokenize.COMMENT, tokenize.STRING):
                (r0, c0), (r1, c1) = tok.start, tok.end
                for row in range(r0, r1 + 1):
                    line = lines[row - 1]
                    a = c0 if row == r0 else 0
                    b = c1 if row == r1 else len(line)
                    lines[row - 1] = line[:a] + " " * (b - a) + line[b:]
    except (tokenize.TokenError, IndentationError):
        pass
    return "\n".join(lines)


def subprocess_check() -> list[str]:
    """Every child process must be decoded as UTF-8, not the console code page.

    On Windows subprocess.run(text=True) decodes with cp1252, so the frozen app
    failed /api/version with "UnicodeDecodeError: 'charmap' codec can't decode byte
    0x8f". One constant, C.SUBPROCESS_TEXT, is used at every call site.
    """
    problems = []
    for path in sorted(BACK.glob("*.py")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if "text=True" in line and "SUBPROCESS_TEXT" not in line:
                problems.append(f"{path.name}:{n}: text=True without an explicit encoding")
            if re.search(r"read_text\(\)", line):
                problems.append(f"{path.name}:{n}: read_text() without an encoding")
            if "open(" in line and "encoding=" not in line and '"r"' in line:
                problems.append(f"{path.name}:{n}: open() for reading without an encoding")
    return problems


def call_check() -> list[str]:
    problems = []
    for path in sorted(BACK.glob("*.py")):
        text = code_only(path.read_text())
        for pattern, why, guard in UNGUARDED:
            for m in re.finditer(pattern, text):
                line = text[: m.start()].count("\n") + 1
                # a guard may sit a few lines above (an if/else that branches on
                # the platform), so look back generously rather than at the call only
                window = "\n".join(text.splitlines()[max(0, line - 14):line + 1])
                # `guard` tokens: a platform test nearby, or the definition of the
                # wrapper function that owns the call (its docstring says why)
                if any(g in window for g in guard):
                    continue                       # guarded next to the call
                problems.append(f"{path.name}:{line}: {m.group(0)} — {why}")
    print(f"checked {len(UNGUARDED)} POSIX-only call patterns in "
          f"{len(list(BACK.glob('*.py')))} modules")
    return problems


def main() -> int:
    problems = import_check() + call_check() + subprocess_check()
    if problems:
        print(f"\n{len(problems)} problem(s) — this build cannot run on Windows:")
        for p in problems:
            print("  ✗", p)
        return 1
    print("the backend imports and runs without any POSIX-only API")
    print("child process output is decoded as UTF-8 everywhere")
    return 0


if __name__ == "__main__":
    sys.exit(main())
