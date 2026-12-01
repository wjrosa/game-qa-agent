from __future__ import annotations

import base64
from abc import ABC, abstractmethod
from typing import Any, Callable


class LinkError(RuntimeError):
    pass


class Link(ABC):
    """One connected game. Methods mirror the GQP methods; events pile up until drain_events()."""

    info: dict[str, Any]
    # set by the session while recording: called with (png bytes, game seconds) for every frame the link can supply
    frame_sink: Callable[[bytes, float], None] | None = None

    @property
    def capabilities(self) -> set[str]:
        return set(self.info.get("capabilities", []))

    def can(self, cap: str) -> bool:
        return cap in self.capabilities

    @abstractmethod
    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> Any: ...

    @abstractmethod
    def drain_events(self) -> list[dict]: ...

    def close(self) -> None:
        pass

    # thin wrappers so callers read like the protocol table
    def state(self) -> dict:
        return self.call("state", {})

    def act(self, action: dict) -> dict:
        return self.call("act", action, timeout=max(30.0, float(action.get("seconds", 0)) + 30.0))

    def cheat(self, name: str, args: dict | None = None) -> dict:
        return self.call("cheat", {"name": name, "args": args or {}})

    def screenshot(self, max_width: int | None = None) -> bytes:
        r = self.call("screenshot", {"max_width": max_width} if max_width else {})
        return base64.b64decode(r["png_base64"])

    def dump_text(self) -> list[dict]:
        return self.call("dump_text", {}).get("strings", [])

    def dump_ui(self) -> dict:
        return self.call("dump_ui", {})
