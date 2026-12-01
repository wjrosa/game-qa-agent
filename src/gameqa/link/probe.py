"""GQP over WebSocket: to a probe that listens inside the game, or reverse (a browser game connects to us)."""
from __future__ import annotations

import itertools
import json
import threading
from collections import deque
from concurrent.futures import Future
from typing import Any

from .base import Link, LinkError


class ProbeLink(Link):
    def __init__(self, ws, hello: bool = True):
        self._ws = ws
        self._ids = itertools.count(1)
        self._pending: dict[int, Future] = {}
        self._events: deque[dict] = deque(maxlen=200_000)
        self._lock = threading.Lock()
        self._closed = False
        self._reader = threading.Thread(target=self._read, name="gqp-reader", daemon=True)
        self._reader.start()
        self.info = self.call("hello", {"client": "gameqa", "version": "0"}) if hello else {}

    # ------------------------------------------------------------- opening
    @classmethod
    def connect(cls, url: str, open_timeout: float = 10.0) -> "ProbeLink":
        from contextlib import ExitStack

        from websockets.sync.client import connect
        stack = ExitStack()
        try:
            ws = stack.enter_context(connect(url, open_timeout=open_timeout, max_size=64 * 1024 * 1024))
        except Exception as e:  # refused, timed out, bad handshake: all mean "the probe is not there"
            raise LinkError(f"no probe at {url} ({e}). Was the game started with --gqp?") from e
        link = cls(ws)
        link._stack = stack
        return link

    @classmethod
    def accept(cls, host: str, port: int, wait_s: float = 120.0) -> "ProbeLink":
        """Reverse mode: listen, and wait for the game's web probe to connect out to us."""
        from websockets.sync.server import serve
        got: Future = Future()
        done = threading.Event()

        def handler(ws):
            if got.done():
                ws.close(1013, "another game is already connected")
                return
            got.set_result(ws)
            done.wait()          # keep the connection open for as long as the link lives

        server = serve(handler, host, port, max_size=64 * 1024 * 1024)
        threading.Thread(target=server.serve_forever, name="gqp-reverse", daemon=True).start()
        try:
            ws = got.result(timeout=wait_s)
        except Exception as e:
            server.shutdown()
            raise LinkError(f"no game connected to reverse://{host}:{port} within {wait_s:.0f} s") from e
        link = cls(ws)
        link._server, link._release = server, done
        return link

    # ------------------------------------------------------------- traffic
    def _read(self) -> None:
        try:
            for raw in self._ws:
                msg = json.loads(raw)
                if "event" in msg:
                    self._events.append(msg)
                    continue
                fut = self._pending.pop(msg.get("id"), None)
                if fut is not None:
                    fut.set_result(msg)
        except Exception:
            pass
        finally:
            self._closed = True
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_exception(LinkError("the game closed the connection"))

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> Any:
        if self._closed:
            raise LinkError("the game is not connected (it closed or crashed)")
        rid = next(self._ids)
        fut: Future = Future()
        self._pending[rid] = fut
        with self._lock:
            self._ws.send(json.dumps({"id": rid, "method": method, "params": params or {}}))
        try:
            msg = fut.result(timeout=timeout)
        except TimeoutError as e:
            self._pending.pop(rid, None)
            raise LinkError(f"{method}: no reply in {timeout:.0f} s (game hung?)") from e
        if "error" in msg:
            err = msg["error"]
            raise LinkError(f"{method}: {err.get('code')}: {err.get('message')}")
        return msg.get("result")

    def drain_events(self) -> list[dict]:
        out = []
        while self._events:
            out.append(self._events.popleft())
        return out

    def close(self) -> None:
        try:
            self._ws.close()
            if getattr(self, "_stack", None):
                self._stack.close()
        finally:
            if getattr(self, "_release", None):
                self._release.set()
                self._server.shutdown()
