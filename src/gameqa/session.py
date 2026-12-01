"""A session: one run of the game against one spec, written to disk as it happens.

Everything the lenses need is in the run folder, so analysis can be re-run (with better lenses, or a corrected spec)
without replaying the game.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import spec as specmod
from .link import Link
from .models import BeatCoverage

RUNS_ROOT = Path.cwd() / "runs"


def _slug(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")[:40] or "game"


class Session:
    def __init__(self, link: Link, spec_path: str | None, runs_root: Path | None = None, name: str | None = None):
        self.link = link
        self.spec_path = spec_path
        self.spec = specmod.load(spec_path) if spec_path else specmod.GameSpec(game=link.info.get("game", "game"))
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self.id = name or stamp
        self.dir = (runs_root or RUNS_ROOT) / _slug(self.spec.game) / self.id
        for sub in ("shots", "frames", "sheets", "ui"):
            (self.dir / sub).mkdir(parents=True, exist_ok=True)
        self._tl = open(self.dir / "timeline.jsonl", "a", encoding="utf-8")
        self.coverage: dict[str, BeatCoverage] = {b.id: BeatCoverage(beat=b.id) for b in self.spec.beats()}
        self.last_state: dict = {}
        self.screens_seen: set[str] = set()
        self.capture_failures: dict[str, int] = {}
        self.frame_count = 0
        self.recording = False
        self.started = time.time()
        self.notes: list[str] = []
        self._write_meta(status="running")
        self.log("session", hello=link.info, spec=spec_path, spec_digest=specmod.digest(spec_path) if spec_path else None)
        self.observe()

    # ------------------------------------------------------------- timeline
    def log(self, kind: str, **data: Any) -> None:
        rec = {"type": kind, "wall": round(time.time() - self.started, 3), **data}
        self._tl.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self._tl.flush()

    def _pump_events(self) -> list[dict]:
        evs = self.link.drain_events()
        for e in evs:
            self.log("event", **e)
            if e.get("event") == "beat_changed":
                self._enter_beat(e["data"].get("to"), e.get("t"))
        return evs

    # ------------------------------------------------------------- coverage
    def _enter_beat(self, beat: str | None, t: float | None) -> None:
        if not beat:
            return
        cov = self.coverage.setdefault(beat, BeatCoverage(beat=beat))
        if cov.mark == "not_reached":
            cov.mark, cov.first_t = "played", t
        cov.last_t = t

    def route_beat(self, label: str | None, t: float | None = None) -> str | None:
        """A route step announced a spec beat: it is covered from now on, alongside whatever beat the game reports
        (games name rooms, specs name story beats; Bernadette pilot 1 Dec 2026 showed every spec beat 'not_reached')."""
        b = next((b for b in self.spec.beats() if label in (b.id, b.name)), None) if label else None
        self.current_route_beat = b.id if b else None
        if b:
            self._enter_beat(b.id, t if t is not None else self.last_state.get("t"))
        return self.current_route_beat

    def goal_missed(self, missing: list[str]) -> None:
        b = getattr(self, "current_route_beat", None)
        if b and b in self.coverage:
            self.coverage[b].goal_missed += [m for m in missing if m not in self.coverage[b].goal_missed]

    def _shortcut(self, what: str) -> None:
        for beat in dict.fromkeys([self.last_state.get("beat"), getattr(self, "current_route_beat", None)]):
            if not beat:
                continue
            cov = self.coverage.setdefault(beat, BeatCoverage(beat=beat))
            cov.shortcuts.append(what)
            if cov.mark == "played":
                cov.mark = "assisted"
            if what.startswith("cheat:skip_beat"):
                cov.mark = "skipped"

    # ------------------------------------------------------------- recording
    def record(self, on: bool = True) -> str:
        """Frames come from the link when it can supply them (sim, probes with 'frames'); otherwise attach a video
        with attach_video() (the game's own recorder, or ffmpeg/OBS capture of the game window)."""
        if not self.link.can("frames"):
            return "this game link cannot stream frames: record the window (ffmpeg/OBS) and call session_attach_video"
        self.recording = on
        self.link.frame_sink = self._frame if on else None
        return "recording frames" if on else "recording stopped"

    def _frame(self, png: bytes, t: float) -> None:
        self.frame_count += 1
        (self.dir / "frames" / f"f_{self.frame_count:06d}_{t:09.2f}.png").write_bytes(png)

    def attach_audio(self, path: str) -> None:
        """A sound recording of the run (e.g. the Unity probe's -gqp-audio WAV); the audio lens prefers it to the video's track."""
        self.log("audio", path=str(Path(path).resolve()))
        self._write_meta(audio=str(Path(path).resolve()))

    def attach_video(self, path: str) -> None:
        self.log("video", path=str(Path(path).resolve()))
        self._write_meta(video=str(Path(path).resolve()))

    # ------------------------------------------------------------- acting
    def observe(self) -> dict:
        st = self.link.state()
        self._pump_events()
        self.last_state = st
        self._enter_beat(st.get("beat"), st.get("t"))
        self.log("state", state=st)
        self._capture_ui(st)
        return st

    def act(self, action: dict) -> dict:
        self.log("action", action=action)
        reply = self.link.act(action)
        self.log("reply", reply=reply)
        if action.get("kind") == "goto" and action.get("mode") == "teleport" or reply.get("shortcut"):
            self._shortcut(f"act:{reply.get('shortcut') or 'teleport'}")
        self._pump_events()
        st = self.observe()
        return {"reply": reply, "state": st}

    def cheat(self, name: str, args: dict | None = None) -> dict:
        self.log("cheat", name=name, args=args or {})
        self._shortcut(f"cheat:{name}")
        r = self.link.cheat(name, args)
        self._pump_events()
        self.observe()
        return r

    def screenshot(self, label: str = "") -> Path:
        png = self.link.screenshot()
        t = self.last_state.get("t", 0)
        p = self.dir / "shots" / f"{float(t):09.2f}_{_slug(label) or 'shot'}.png"
        p.write_bytes(png)
        self.log("screenshot", path=p.relative_to(self.dir).as_posix(), label=label, t=t)
        return p

    def _capture_ui(self, st: dict) -> None:
        """One screenshot + widget dump per UI screen the first time it appears: the UI lens and the reviewer need both."""
        ui_st = st.get("ui") or {}
        screen = ui_st.get("screen")
        # wait until the screen has settled: the first frames of a "title" can still be a card over it, and a "hud"
        # can still be the loading overlay (Bernadette pilot, 1 Dec 2026: both UI shots showed the wrong thing)
        prev, n = getattr(self, "_screen_streak", (None, 0))
        n = n + 1 if prev == screen else 1
        self._screen_streak = (screen, n)
        if not screen or screen in self.screens_seen:
            return
        # first sight: capture at once (a screen may be shown only briefly); once it has settled (seen 3 times in a
        # row, a menu with a focused item, no loading overlay) capture it again, and that take is the one reviewed
        settled = (n >= 3 and not (st.get("input_mode") == "loading" and screen != "loading")
                   and not (st.get("input_mode") == "menu" and not ui_st.get("focused") and n < 8))
        early = getattr(self, "_early_screens", set())
        self._early_screens = early
        if screen in early and not settled:
            return
        if settled:
            self.screens_seen.add(screen)
            early.discard(screen)
        else:
            early.add(screen)
        try:
            shot = self.screenshot(f"ui-{screen}")
            ui = self.link.dump_ui() if self.link.can("dump_ui") else None
        except Exception as e:      # a capture the game cannot give must not end the run: note it, retry next visit
            self.capture_failures[screen] = self.capture_failures.get(screen, 0) + 1
            if self.capture_failures[screen] < 3:      # retry on a later visit, but never let it slow every step
                self.screens_seen.discard(screen)
                early.discard(screen)
            self.log("capture_failed", screen=screen, error=str(e)[:300])
            return
        if ui is not None:
            (self.dir / "ui" / f"{_slug(screen)}.json").write_text(json.dumps(ui, indent=1, ensure_ascii=False), encoding="utf-8")
            self.log("ui_dump", screen=screen, shot=shot.relative_to(self.dir).as_posix(), file=f"ui/{_slug(screen)}.json")

    def note(self, text: str) -> None:
        """The playing agent's own observations (confusing, boring, delightful): the fun/UX lens reads them."""
        t = self.last_state.get("t")
        self.notes.append(text)
        self.log("note", text=text, t=t, beat=self.last_state.get("beat"), scene=self.last_state.get("scene"))

    # ------------------------------------------------------------- end
    def end(self) -> Path:
        self.observe()
        if self.link.can("dump_text"):
            strings = self.link.dump_text()
            (self.dir / "text_dump.json").write_text(json.dumps(strings, indent=1, ensure_ascii=False), encoding="utf-8")
        self.record(False) if self.recording else None
        self.log("end")
        self._tl.close()
        self._write_meta(status="ended")
        return self.dir

    def _write_meta(self, **kw: Any) -> None:
        p = self.dir / "session.json"
        meta = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        meta.update({"id": self.id, "game": self.spec.game, "spec": self.spec_path, "build": self.link.info.get("build"),
                     "engine": self.link.info.get("engine"), "coverage": {k: v.model_dump() for k, v in self.coverage.items()},
                     "frames": self.frame_count, **kw})
        p.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")

    def status(self) -> dict:
        self._write_meta()
        return {"dir": str(self.dir), "t": self.last_state.get("t"), "scene": self.last_state.get("scene"),
                "beat": self.last_state.get("beat"), "frames": self.frame_count,
                "coverage": {k: v.mark for k, v in self.coverage.items()}}


def read_timeline(run_dir: Path) -> list[dict]:
    out = []
    with open(run_dir / "timeline.jsonl", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out
