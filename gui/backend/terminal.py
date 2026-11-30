"""
FoamFlow Studio — real interactive terminal.

Upgrades the naive "run one command" console into a *shell*:

* a persistent shell process per terminal session (bash -i), so ``cd``, ``export``
  and history behave exactly like a real terminal;
* a real PTY when ``pty`` is available → colour, prompts, curses-ish tools,
  and ``Ctrl-C`` delivered as SIGINT to the foreground group;
* graceful fallback to plain pipes when no PTY can be allocated — which includes
  every Windows machine, where a POSIX pty does not exist.

Used by the UI's Terminal panel and by the "type a command while the solver
runs" workflow (each solver job gets its own terminal too).
"""
from __future__ import annotations

import os
import select
import signal
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Optional

from . import config as C
from . import openfoam

# ``pty`` does not exist on Windows.  The GUI is cross-platform; only the *shell*
# is not, so the import is guarded and the terminal degrades to plain pipes there
# (or to cmd.exe on a machine with no bash, which is the Windows case).
try:                                    # POSIX
    import pty
except ImportError:                     # Windows
    pty = None  # type: ignore[assignment]

IS_WINDOWS = os.name == "nt"
# a Windows box has cmd.exe; unless the user is inside WSL/Git-Bash with bash on PATH
SHELL = ("bash" if not IS_WINDOWS else "cmd.exe")

MAX_BUFFER = 60_000           # characters kept for replay (a pty can flood)
# The bundled bashrc may set FOAM_PROMPT, a two-line prompt with escaping that
# looks like noise inside a web terminal; FOAMFLOW_DOCK_PLAIN_PROMPT=1 pins a
# simple one-line prompt instead.
PLAIN_PROMPT_ENV = "FOAMFLOW_DOCK_PLAIN_PROMPT"
PLAIN_PROMPT = "\\[\\e[1;36m\\]\\w\\[\\e[0m\\] \\$ "


class Terminal:
    def __init__(self, bus, cwd: Path, title: str = "shell", env: dict | None = None):
        if os.environ.get(PLAIN_PROMPT_ENV):
            env = {**(env or {}), "PS1": PLAIN_PROMPT}
        self.id = uuid.uuid4().hex[:8]
        self.bus = bus
        self.cwd = Path(cwd)
        self.title = title
        self.buffer = ""
        self.lock = threading.Lock()
        self._fd: Optional[int] = None
        self._proc: Optional[subprocess.Popen] = None

        env = dict(env or openfoam.runtime_env())
        env["TERM"] = "xterm-256color"
        env["PS1"] = r"\[\e[36m\]foam\[\e[0m\] \W $ "
        env["CLICOLOR_FORCE"] = "1"

        self.mode = "pty"
        try:
            if pty is None:
                raise OSError("no pty on this platform")
            self._spawn_pty(env)
        except OSError:
            self.mode = "pipe"
            self._spawn_pipe(env)

    # ---------------------------------------------------------------- spawn
    def _prompt_env(self, env: dict) -> dict:
        """Shell environment that greets the user without typing a command."""
        banner = (
            'echo -e "\\033[36mFoamFlow terminal\\033[0m  '
            f'({self.title})  OpenFOAM ${{WM_PROJECT_VERSION:-14}}  cwd=$(pwd)"; '
            "unset PROMPT_COMMAND"
        )
        return {**env, "PS1": "\n$ ", "PROMPT_COMMAND": banner}

    def _spawn_pty(self, env: dict) -> None:
        env = self._prompt_env(env)
        pid, fd = pty.fork()
        if pid == 0:  # child
            try:
                os.chdir(self.cwd)
                # login-less interactive bash with our prompt & OpenFOAM env.
                # PS1/PROMPT_COMMAND come from the environment (bash honours
                # inherited values), so nothing has to be *typed* -- typed input
                # would be echoed together with its own escape codes.
                os.execvpe("bash", ["bash", "--norc", "--noprofile", "-i"], env)
            finally:
                os._exit(127)
        self._fd = fd
        self.pid = pid
        threading.Thread(target=self._reader_loop, daemon=True).start()

    def _spawn_pipe(self, env: dict) -> None:
        if IS_WINDOWS:
            # cmd.exe reads the system code page, not UTF-8; a piping shell is all
            # this needs to be, and the arrow prompt is dropped with it
            shell_argv = ["cmd.exe", "/Q", "/K"]
            env = {**env, "PYTHONIOENCODING": "utf-8"}
        else:
            shell_argv = ["bash", "-i"]
        self._proc = subprocess.Popen(
            shell_argv, cwd=self.cwd, env=env, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, bufsize=1,
            **C.SUBPROCESS_TEXT,
            preexec_fn=os.setsid if not IS_WINDOWS else None,
        )
        threading.Thread(target=self._reader_loop_pipe, daemon=True).start()

    # ---------------------------------------------------------------- io
    def write(self, data: str) -> None:
        if self._fd is not None:
            try:
                os.write(self._fd, data.encode())
            except OSError:
                pass
        elif self._proc and self._proc.stdin:
            try:
                self._proc.stdin.write(data)
                self._proc.stdin.flush()
            except (BrokenPipeError, OSError):
                pass

    def run_line(self, command: str) -> None:
        self.write(command + "\n")

    def interrupt(self) -> None:
        """Ctrl-C: SIGINT to the shell's foreground process group."""
        if self._fd is not None:
            self.write("\x03")
        elif self._proc:
            if IS_WINDOWS:
                # no process groups here: terminate the child, as Ctrl-C would
                self._proc.terminate()
                return
            from .runner import _signal_group
            _signal_group(self._proc, "INT")

    def resize(self, cols: int, rows: int) -> None:
        if self._fd is None or IS_WINDOWS:
            return
        import fcntl
        import struct
        import termios
        try:
            fcntl.ioctl(self._fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
        except OSError:
            pass

    # ---------------------------------------------------------------- readers
    def _emit(self, chunk: str) -> None:
        with self.lock:
            self.buffer += chunk
            if len(self.buffer) > MAX_BUFFER:
                self.buffer = self.buffer[-MAX_BUFFER:]
        self.bus.broadcast("term", {"terminalId": self.id, "data": chunk})

    def _reader_loop(self) -> None:
        assert self._fd is not None
        while True:
            try:
                r, _, _ = select.select([self._fd], [], [], 0.5)
                if self._fd in r:
                    data = os.read(self._fd, 4096)
                    if not data:
                        break
                    self._emit(data.decode(errors="replace"))
            except OSError:
                break
            except Exception:
                break
        self._emit("\r\n[terminal closed]\r\n")
        self.bus.broadcast("term", {"terminalId": self.id, "closed": True})

    def _reader_loop_pipe(self) -> None:
        assert self._proc and self._proc.stdout
        for line in self._proc.stdout:
            self._emit(line)
        self._emit("\n[terminal closed]\n")
        self.bus.broadcast("term", {"terminalId": self.id, "closed": True})

    # ---------------------------------------------------------------- lifecycle
    @property
    def alive(self) -> bool:
        if self._fd is not None:
            try:
                pid, _ = os.waitpid(self.pid, os.WNOHANG)
                return pid == 0
            except ChildProcessError:
                return False
        return bool(self._proc and self._proc.poll() is None)

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.kill(self.pid, signal.SIGHUP)
            except OSError:
                pass
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None
        if self._proc:
            if IS_WINDOWS:
                self._proc.terminate()
            else:
                from .runner import _signal_group
                _signal_group(self._proc, "HUP")
            self._proc = None


class TerminalManager:
    MAX_TERMINALS = 8          # each one is a live shell; do not leak them

    def __init__(self, bus):
        self.bus = bus
        self.terminals: dict[str, Terminal] = {}

    def create(self, cwd: Path, title: str = "shell") -> Terminal:
        # Close shells that already exited so the tab strip does not fill with corpses
        for tid, t in list(self.terminals.items()):
            if not t.alive:
                self.close(tid)
        while len(self.terminals) >= self.MAX_TERMINALS:
            # oldest first (dicts keep insertion order)
            oldest = next(iter(self.terminals))
            self.close(oldest)
        term = Terminal(self.bus, cwd, title)
        self.terminals[term.id] = term
        return term

    def get(self, term_id: str) -> Optional[Terminal]:
        return self.terminals.get(term_id)

    def list(self) -> list[dict]:
        return [{"id": t.id, "title": t.title, "cwd": str(t.cwd),
                 "mode": t.mode, "alive": t.alive} for t in self.terminals.values()]

    def close(self, term_id: str) -> bool:
        t = self.terminals.pop(term_id, None)
        if t:
            t.close()
            return True
        return False

    def close_all(self) -> None:
        for t in list(self.terminals.values()):
            t.close()
        self.terminals.clear()
