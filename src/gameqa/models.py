"""The records every part of gameqa shares: findings, review items, coverage."""
from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import BaseModel, Field

AREAS = (
    "stability", "progression", "mechanics", "challenge", "balance", "fun", "ux", "ui", "visual", "animation",
    "vfx", "audio", "sfx", "music", "performance", "narrative", "text", "consistency", "accessibility",
)
Severity = Literal["blocker", "major", "minor", "polish"]
SEVERITY_ORDER = {"blocker": 0, "major": 1, "minor": 2, "polish": 3}
# lead: a detector or reviewer thinks so; verified: measured past a limit, re-seen on a closer take or reproduced.
Status = Literal["lead", "verified", "rejected", "wontfix", "fixed"]
CoverageMark = Literal["played", "assisted", "skipped", "not_reached"]


class Finding(BaseModel):
    id: str = ""
    area: str
    title: str
    severity: Severity = "minor"
    status: Status = "lead"
    source: Literal["detector", "review", "agent"] = "detector"
    lens: str = ""
    t: float | None = None            # game seconds where it starts (timeline / video time)
    t_end: float | None = None
    scene: str | None = None
    beat: str | None = None
    expected: str = ""                # what the spec (or the genre norm) says should happen
    actual: str = ""                  # what happened
    evidence: list[str] = Field(default_factory=list)   # file paths, timeline lines, measured numbers
    repro: str = ""
    fix: str = ""                     # the proposed fix
    confidence: float = 0.5
    decided: bool = False                                  # a person or agent set the status (not the detector)
    key: str = ""                     # stable part of the fingerprint (e.g. the string, the widget id)
    note: str = ""                    # the verifier's sentence: what was seen or measured

    def fingerprint(self) -> str:
        """Same bug in the next run -> same fingerprint, so reports can say new / still open / fixed / regressed.
        Built from what identifies the bug, never from times or counts that move between runs."""
        basis = self.key or re.sub(r"\d+(\.\d+)?", "#", self.title.lower())
        raw = "|".join([self.area, self.lens, self.scene or "", self.beat or "", basis])
        return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


class ReviewItem(BaseModel):
    """Something a reviewer must LOOK at (a strip sheet, a UI screenshot, a clip to listen to) before the run passes."""
    id: str
    kind: Literal["sheet", "screen", "clip", "transcript"]
    file: str
    lens: str
    title: str
    t: float | None = None
    t_end: float | None = None
    questions: list[str] = Field(default_factory=list)
    verdict: Literal["ok", "bug", "not_seen"] | None = None
    note: str = ""


class BeatCoverage(BaseModel):
    beat: str
    mark: CoverageMark = "not_reached"
    first_t: float | None = None
    last_t: float | None = None
    shortcuts: list[str] = Field(default_factory=list)   # cheats and teleports used while in this beat
    goal_missed: list[str] = Field(default_factory=list) # route expectations for this beat that never came true
