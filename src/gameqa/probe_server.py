"""A GQP probe server in Python: for Python games (pygame, arcade, Ren'Py tools) and for testing the agent side.

    from gameqa.probe_server import serve
    serve(my_game)   # my_game.call(method, params) -> result; my_game.drain_events() -> [event dicts]

`serve` blocks; run it on a thread next to your game loop and make `call` thread-safe (queue it to the loop).
"""
from __future__ import annotations

import json
import threading
import time
from typing import Any, Protocol


class Game(Protocol):
    def call(self, method: str, params: dict) -> Any: ...
    def drain_events(self) -> list[dict]: ...


def serve(game: Game, host: str = "127.0.0.1", port: int = 47800, ready: threading.Event | None = None,
          stop: threading.Event | None = None) -> None:
    from websockets.sync.server import serve as ws_serve

    lock = threading.Lock()

    def handler(ws):
        alive = threading.Event()
        alive.set()

        def pump():
            while alive.is_set():
                with lock:
                    evs = game.drain_events()
                for e in evs:
                    try:
                        ws.send(json.dumps(e))
                    except Exception:
                        return
                time.sleep(0.05)

        threading.Thread(target=pump, daemon=True).start()
        try:
            for raw in ws:
                msg = json.loads(raw)
                try:
                    with lock:
                        result = game.call(msg.get("method", ""), msg.get("params") or {})
                    reply = {"id": msg.get("id"), "result": result}
                except Exception as e:   # the protocol's error reply: code before the first ':' when given
                    code, _, text = str(e).partition(": ")
                    reply = {"id": msg.get("id"), "error": {"code": code if text else "internal", "message": text or str(e)}}
                ws.send(json.dumps(reply))
        finally:
            alive.clear()

    with ws_serve(handler, host, port, max_size=64 * 1024 * 1024) as server:
        if ready:
            ready.set()
        if stop:
            threading.Thread(target=lambda: (stop.wait(), server.shutdown()), daemon=True).start()
        server.serve_forever()
