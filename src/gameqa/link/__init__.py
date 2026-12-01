"""How gameqa talks to a running game. See docs/PROTOCOL.md."""
from __future__ import annotations

from .base import Link, LinkError


def open_link(target: str, **kw) -> Link:
    """target: "sim" | "ws://host:port/gqp" (the game's probe) | "reverse://host:port" (a web game connects to us)."""
    if target == "sim" or target.startswith("sim:"):
        from .sim import SimLink
        return SimLink(**kw)
    if target.startswith(("ws://", "wss://")):
        from .probe import ProbeLink
        return ProbeLink.connect(target, **kw)
    if target.startswith("reverse://"):
        from .probe import ProbeLink
        host, _, port = target[len("reverse://"):].partition(":")
        return ProbeLink.accept(host or "127.0.0.1", int(port or 47801), **kw)
    raise LinkError(f"unknown game target {target!r}: use sim, ws://... or reverse://host:port")


__all__ = ["Link", "LinkError", "open_link"]
