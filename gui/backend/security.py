"""
FoamFlow Studio -- request guards.

The GUI is a local tool that can run shell commands by design (build, solver,
terminal).  That is fine when it listens on loopback and is driven by its own
page; it is not fine when any page in the browser, or any host that resolves to
127.0.0.1, can drive it.  Three cheap guards close the usual holes:

1. origin check     -- a cross-site page cannot POST to us (CSRF).  Browsers
                       always send ``Origin`` on cross-origin writes, so a
                       missing Origin means a CLI client (curl, our tests).
2. host check       -- ``Host: evil.example`` resolving to 127.0.0.1
                       (DNS rebinding) is refused, unless explicitly allowed.
3. optional token   -- ``FOAMGUI_AUTH_TOKEN`` makes every /api and /ws request
                       carry ``X-FoamFlow-Token`` (the desktop shell sets it and
                       injects it into the page it serves).
4. body cap         -- no request may carry more than ``MAX_BODY`` bytes.

Environment
    FOAMGUI_AUTH_TOKEN       shared secret; empty = loopback trust
    FOAMGUI_ALLOWED_ORIGINS  extra origins/hosts, comma separated, ``*`` = any
    FOAMGUI_MAX_BODY_MB      request body cap (default 8)
"""
from __future__ import annotations

import ipaddress
import os
import re
import secrets
from typing import Iterable, Optional
from urllib.parse import urlsplit

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_BODY = int(float(os.environ.get("FOAMGUI_MAX_BODY_MB", "8")) * 1024 * 1024)
MAX_TERMINAL_WRITE = 64 * 1024
TOKEN_HEADER = "X-FoamFlow-Token"

# Preview/sandbox hosts are legitimate front doors for this app.
_DEFAULT_HOST_SUFFIXES = (
    ".e2b.app",
    ".localhost",
)


def auth_token() -> str:
    return os.environ.get("FOAMGUI_AUTH_TOKEN", "")


def _extra() -> list[str]:
    raw = os.environ.get("FOAMGUI_ALLOWED_ORIGINS", "")
    return [x.strip().lower() for x in raw.split(",") if x.strip()]


def _host_only(value: str) -> str:
    """'http://a.b:8000' -> 'a.b'; 'a.b:8000' -> 'a.b'; '[::1]:80' -> '::1'."""
    value = (value or "").strip().lower()
    if not value:
        return ""
    if "://" in value:
        value = urlsplit(value).netloc
    value = value.split("@")[-1]
    if value.startswith("["):
        return value[1:value.find("]")]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def host_allowed(host_header: str, request_host: str | None = None) -> bool:
    """Is this Host header one we are willing to serve?

    Note: ASGI derives the request URL from the Host header, so *never* trust it
    as evidence -- a rebinding attack sends exactly the name it wants us to
    accept.  Only loopback literals, IP literals, known preview domains and
    FOAMGUI_ALLOWED_ORIGINS pass.
    """
    host = _host_only(host_header)
    if not host:
        return True                        # HTTP/1.0 without Host: not a browser
    extra = _extra()
    if "*" in extra:
        return True
    if host in ("localhost", "::1") or host.startswith("127.") or _is_ip(host):
        return True
    if any(host.endswith(suf) for suf in _DEFAULT_HOST_SUFFIXES):
        return True
    for entry in extra:
        if entry.startswith("*.") and host.endswith(entry[1:]):
            return True
        if entry.startswith(".") and host.endswith(entry):
            return True
        if _host_only(entry) == host:
            return True
    return False


def origin_allowed(origin: str | None, host_header: str) -> bool:
    """A write may only come from our own page (or a CLI client without Origin)."""
    if not origin:
        return True                        # curl, our test suite, the desktop shell
    if origin in ("null", "file://"):
        return True                        # desktop shell loads the app from disk
    extra = _extra()
    if "*" in extra:
        return True
    o_host = _host_only(origin)
    if not o_host:
        return False
    if o_host in ("localhost", "::1") or o_host.startswith("127."):
        return True
    if any(o_host.endswith(suf) for suf in _DEFAULT_HOST_SUFFIXES):
        return True
    if _host_only(host_header) == o_host:
        return True
    for entry in extra:
        if o_host == _host_only(entry) or o_host.endswith(entry):
            return True
    return False


def token_ok(headers, query_token: str | None) -> bool:
    want = auth_token()
    if not want:
        return True
    got = headers.get(TOKEN_HEADER) or headers.get(TOKEN_HEADER.lower()) or query_token or ""
    return secrets.compare_digest(str(got), want)


def redact(text: str, secrets_: Iterable[str] = ()) -> str:
    out = text
    for s in secrets_:
        if s:
            out = out.replace(s, "***")
    return out


def random_token() -> str:
    return secrets.token_urlsafe(24)


# /api/file?path=... must point inside the workspace even after resolving symlinks
WORKSPACE_ROOTS: list[Path] = []


def set_workspace_root(path) -> None:
    from pathlib import Path as _P
    WORKSPACE_ROOTS.append(_P(path).resolve())
    for p in WORKSPACE_ROOTS:      # the GUI is a normal user here, never root
        if p.is_dir():
            try:
                os.chmod(p, 0o700)
            except OSError:
                pass


def inside_workspace(path) -> bool:
    """True only for a real file whose resolved path is under the workspace.

    ``resolve()`` follows symlinks *before* the comparison, so a link planted in
    the workspace that points at /etc/passwd is rejected -- comparing string
    prefixes (the previous behaviour) accepted it.
    """
    from pathlib import Path as _P
    try:
        p = _P(path).resolve(strict=True)
    except (OSError, RuntimeError):
        return False
    if not p.is_file():
        return False
    for root in WORKSPACE_ROOTS:
        try:
            p.relative_to(root)
            return True
        except ValueError:
            continue
    return False


_TRAVERSAL = re.compile(r"(^|[\\/])\.\.([\\/]|$)")


def looks_like_traversal(path: str) -> bool:
    p = (path or "").replace("\\", "/")
    return bool(_TRAVERSAL.search(p)) or p.startswith("/") or "\x00" in p
