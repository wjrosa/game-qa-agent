"""The Game Spec: how THIS game should work. The oracle every lens judges against.

Every section is optional. A lens whose section is missing falls back to genre-generic limits and the report says
which limits were generic, so nobody mistakes a default for the designer's intent.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow")


class Beat(_Loose):
    id: str
    name: str = ""
    objective: str = ""
    expected_minutes: float | None = None
    requires: list[str] = Field(default_factory=list)     # beats that must come first
    checkpoint: str | None = None                          # the probe checkpoint that starts here
    notes: str = ""


class Chapter(_Loose):
    id: str
    name: str = ""
    beats: list[Beat] = Field(default_factory=list)


class Rule(_Loose):
    """A mechanic stated as cause -> effect, checkable on the event stream.
    when: an event name and optional field matches; then: an event that must follow within `within_s`."""
    id: str
    text: str
    when: dict[str, Any]
    then: dict[str, Any]
    within_s: float = 3.0


class Balance(_Loose):
    min_hits_to_die: int | None = 4
    min_seconds_to_first_hit: float | None = 4.0
    max_deaths_per_beat: int | None = 3
    max_beat_time_factor: float | None = 2.5       # a beat taking 2.5x its expected minutes is a pacing lead


class Audio(_Loose):
    target_lufs: float | None = -16.0
    lufs_tolerance: float = 4.0
    max_gameplay_silence_s: float | None = 20.0
    sounds_for_events: dict[str, str] = Field(default_factory=dict)   # event name -> sound expected after it


class UiUx(_Loose):
    min_font_px: int | None = 14
    every_button_has_action: bool = True
    max_seconds_to_first_control: float | None = 60.0
    max_dead_presses_per_screen: int | None = 2


class Text(_Loose):
    locales: list[str] = Field(default_factory=lambda: ["en"])
    glossary: list[str] = Field(default_factory=list)   # names and terms, exact spelling and case
    dictionary: list[str] = Field(default_factory=list) # extra words the spellchecker must accept
    forbidden: list[str] = Field(default_factory=list)  # words that must never reach players


class Performance(_Loose):
    target_fps: float | None = 60.0
    min_fps: float | None = 30.0
    max_frame_ms_p99: float | None = 50.0
    max_memory_mb: float | None = None
    max_memory_growth_mb_per_min: float | None = 20.0
    max_load_s: float | None = 15.0


class Narrative(_Loose):
    characters: list[dict[str, Any]] = Field(default_factory=list)
    facts: list[str] = Field(default_factory=list)       # things that must stay true in every line


class GameSpec(_Loose):
    game: str
    identity: dict[str, Any] = Field(default_factory=dict)
    progression: list[Chapter] = Field(default_factory=list)
    mechanics: list[Rule] = Field(default_factory=list)
    balance: Balance = Field(default_factory=Balance)
    visual: dict[str, Any] = Field(default_factory=dict)
    audio: Audio = Field(default_factory=Audio)
    ui_ux: UiUx = Field(default_factory=UiUx)
    text: Text = Field(default_factory=Text)
    narrative: Narrative = Field(default_factory=Narrative)
    performance: Performance = Field(default_factory=Performance)

    def beats(self) -> list[Beat]:
        return [b for c in self.progression for b in c.beats]

    def beat(self, beat_id: str | None) -> Beat | None:
        return next((b for b in self.beats() if b.id == beat_id), None)

    def given(self, section: str) -> bool:
        """True when the spec file wrote this section (not a default), so the report can say which limits are generic."""
        return section in (self.model_extra or {}) or section in self.model_fields_set


def load(path: str | Path) -> GameSpec:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
    return GameSpec.model_validate(data)


def digest(path: str | Path) -> str:
    return hashlib.sha1(Path(path).read_bytes()).hexdigest()[:12]


TEMPLATE = """\
# Game Spec for gameqa. Every section is optional; fill what you know, the lenses use defaults for the rest.
game: My Game
identity:
  genre: action-adventure
  audience: teens and adults, new to the genre
  tone: cozy mystery, light humour
  platforms: [windows]
  session_minutes: 30

progression:            # the route a full run follows, in order
  - id: ch1
    name: Chapter 1
    beats:
      - {id: title, name: Title screen, objective: start a new game, expected_minutes: 1}
      - {id: tutorial, name: Tutorial, objective: learn to move and interact, expected_minutes: 5, checkpoint: ch1_start}

mechanics:              # cause -> effect, checked on the event stream
  - id: key_opens_door
    text: Using the key on the locked door opens it
    when: {event: item, id: key, how: used}
    then: {event: custom, name: door_opened}
    within_s: 3

balance: {min_hits_to_die: 4, min_seconds_to_first_hit: 4, max_deaths_per_beat: 3}
audio: {target_lufs: -16, max_gameplay_silence_s: 20, sounds_for_events: {damage: hurt, death: death}}
ui_ux: {min_font_px: 14, every_button_has_action: true, max_seconds_to_first_control: 60}
text:
  locales: [en]
  glossary: [Tamsin, Mira]
  dictionary: []
  forbidden: [TODO, lorem]
narrative:
  characters: [{name: Tamsin, role: companion, notes: speaks in short sentences}]
  facts: [The library key is in the desk drawer]
performance: {target_fps: 60, min_fps: 30, max_frame_ms_p99: 50, max_load_s: 15}
"""
