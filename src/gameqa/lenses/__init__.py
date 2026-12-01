"""Lenses: one per area of the game. Each turns a recorded run into findings (from code) and review items (for eyes).

A lens returns candidates; nothing it returns is a bug until verified (a measured number past a stated limit is
verified by itself; a pattern or a picture is a lead until a second look or a reproduction).
"""
from __future__ import annotations

import bisect
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from ..models import Finding, ReviewItem
from ..session import read_timeline
from ..spec import GameSpec, load


@dataclass
class Context:
    run: Path
    spec: GameSpec
    timeline: list[dict]
    findings: list[Finding] = field(default_factory=list)
    reviews: list[ReviewItem] = field(default_factory=list)
    not_covered: list[str] = field(default_factory=list)     # what this analysis could NOT look at or hear
    generic_limits: list[str] = field(default_factory=list)  # limits that came from defaults, not from the spec

    def __post_init__(self) -> None:
        self.events = [r for r in self.timeline if r.get("type") == "event"]
        self.states = [r["state"] for r in self.timeline if r.get("type") == "state"]
        changes = [(e["t"], e["data"].get("to")) for e in self.events if e.get("event") == "beat_changed"]
        first = next((s.get("beat") for s in self.states if s.get("beat")), None)
        self._beat_t = [float("-inf")] + [t for t, _ in changes]
        self._beat_v = [first] + [b for _, b in changes]
        sc = [(e["t"], e["data"].get("to")) for e in self.events if e.get("event") == "scene_changed"]
        first_scene = next((s.get("scene") for s in self.states if s.get("scene")), None)
        self._scene_t = [float("-inf")] + [t for t, _ in sc]
        self._scene_v = [first_scene] + [s for _, s in sc]

    def ev(self, name: str) -> list[dict]:
        return [e for e in self.events if e.get("event") == name]

    def beat_at(self, t: float | None) -> str | None:
        if t is None:
            return None
        return self._beat_v[bisect.bisect_right(self._beat_t, t) - 1]

    def scene_at(self, t: float | None) -> str | None:
        if t is None:
            return None
        return self._scene_v[bisect.bisect_right(self._scene_t, t) - 1]

    def add(self, lens: str, **kw) -> Finding:
        f = Finding(lens=lens, source=kw.pop("source", "detector"), **kw)
        if f.t is not None:
            f.scene = f.scene or self.scene_at(f.t)
            f.beat = f.beat or self.beat_at(f.t)
        self.findings.append(f)
        return f

    def limit(self, section: str, name: str, value):
        """Read a limit and remember when it was a default, so the report can say it was not the designer's number."""
        if not self.spec.given(section):
            self.generic_limits.append(f"{section}.{name} = {value} (default)")
        return value


Lens = Callable[[Context], None]


def registry() -> dict[str, Lens]:
    from .. import route
    from . import audio, text, timeline, ui, visual
    return {
        "route": route.route_findings,
        "stability": timeline.stability,
        "progression": timeline.progression,
        "mechanics": timeline.mechanics,
        "balance": timeline.balance,
        "animation": timeline.animation,
        "performance": timeline.performance,
        "ux": timeline.ux,
        "audio": audio.audio,
        "ui": ui.ui,
        "text": text.text,
        "visual": visual.visual,
        "narrative": text.narrative,
    }


def analyze(run: Path, lenses: list[str] | None = None, spec_path: str | None = None) -> Context:
    meta = json.loads((run / "session.json").read_text(encoding="utf-8"))
    sp = spec_path or meta.get("spec")
    spec = load(sp) if sp else GameSpec(game=meta.get("game", "game"))
    ctx = Context(run=run, spec=spec, timeline=read_timeline(run))
    for name, fn in registry().items():
        if lenses and name not in lenses:
            continue
        fn(ctx)
    ctx.generic_limits = sorted(set(ctx.generic_limits))
    return ctx
