"""Where the connector listens, and which Host headers it answers.

Loopback by default; public by opt-in through the environment.

    CONNECTOR_HOST   bind address, default 127.0.0.1. Set 0.0.0.0 to
                     serve the public internet (Render routes there).
    PORT             wins when set (Render sets it), else
    CONNECTOR_PORT   else 8787.

Host rule:
- Bound to a loopback address: only loopback Host headers
  (127.0.0.1 / localhost, any port) are served, as before. A
  DNS-rebound page names its own host, so it is refused.
- Bound to anything else (a public bind): any Host is served. The
  service is reachable at its public hostname by design, and the
  platform's health checker may name the instance by an internal
  address, so a Host list would only break the health check.
  Browser pages are still governed by the Origin rule in
  bot/connector.py (loopback or CONNECTOR_ALLOW_ORIGINS only).
"""
from __future__ import annotations

import os
import re

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8787
LOOPBACK_BINDS = frozenset({"127.0.0.1", "localhost", "::1"})
_LOOPBACK_HOST = re.compile(r"(127\.0\.0\.1|localhost)(:\d{1,5})?")


def bind_host() -> str:
    return os.environ.get("CONNECTOR_HOST", "").strip() or DEFAULT_HOST


def bind_port() -> int:
    """PORT, else CONNECTOR_PORT, else 8787. A bad value is an error
    naming the variable, never a silent default."""
    for name in ("PORT", "CONNECTOR_PORT"):
        raw = os.environ.get(name, "").strip()
        if raw:
            try:
                port = int(raw)
            except ValueError:
                raise ValueError(f"{name} must be a port number, got {raw!r}") from None
            if not 0 <= port <= 65535:
                raise ValueError(f"{name} must be 0-65535, got {port}")
            return port
    return DEFAULT_PORT


def is_loopback_bind(host: str) -> bool:
    return host in LOOPBACK_BINDS


def host_allowed(host_header: str | None, bound_to: str) -> bool:
    """The Host rule for the address the server is bound to."""
    if not is_loopback_bind(bound_to):
        return True
    return host_header is not None and bool(_LOOPBACK_HOST.fullmatch(host_header))


def display_url(host: str, port: int) -> str:
    """The address actually bound, for the startup log."""
    shown = f"[{host}]" if ":" in host else host
    return f"http://{shown}:{port}"
