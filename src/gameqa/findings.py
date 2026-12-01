"""findings.json: detector findings (rebuilt on every analysis) + agent/review findings (kept), deduplicated."""
from __future__ import annotations

import json
from pathlib import Path

from .models import SEVERITY_ORDER, Finding


def path(run: Path) -> Path:
    return run / "findings.json"


def load(run: Path) -> list[Finding]:
    p = path(run)
    return [Finding.model_validate(x) for x in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else []


def save(run: Path, items: list[Finding]) -> None:
    items.sort(key=lambda f: (SEVERITY_ORDER[f.severity], f.area, f.t if f.t is not None else 1e12))
    for i, f in enumerate(items, 1):
        f.id = f.id or f"F{i:03d}"
    path(run).write_text(json.dumps([f.model_dump() for f in items], indent=1, ensure_ascii=False), encoding="utf-8")


def merge_detected(run: Path, detected: list[Finding]) -> list[Finding]:
    """Replace the detector findings, keep what agents and reviewers added, and keep verdicts already given
    (a lead someone verified or rejected stays that way when analysis is re-run)."""
    old = load(run)
    kept = [f for f in old if f.source != "detector"]
    previous = {f.fingerprint(): f for f in old if f.source == "detector"}
    out: dict[str, Finding] = {}
    for f in detected:
        fp = f.fingerprint()
        if fp in out:
            continue                    # the same bug found twice (two lenses, two moments): keep the first
        was = previous.get(fp)
        # a human or agent decision outranks the detector: rejected/wontfix/fixed stick, and so does a lead verified
        # (a detector's own "verified" is not a decision: it is re-judged, so a fixed lens can lower it to a lead)
        decided = was and was.decided
        if was and (was.status in ("rejected", "wontfix", "fixed") or (was.status == "verified" and f.status == "lead" and decided)):
            f.status, f.note, f.decided = was.status, was.note, was.decided
        if was:
            f.id = was.id               # keep ids stable so notes and cards that cite F007 stay right
        out[fp] = f
    used = {f.id for f in kept if f.id} | {f.id for f in out.values() if f.id}
    n = 0
    for f in out.values():
        while not f.id:
            n += 1
            if f"F{n:03d}" not in used:
                f.id = f"F{n:03d}"
                break
    items = kept + list(out.values())
    save(run, items)
    return items


def add(run: Path, f: Finding) -> Finding:
    items = load(run)
    taken = {x.id for x in items}
    n = len(items) + 1
    while f"F{n:03d}" in taken:
        n += 1
    f.id = f"F{n:03d}"
    items.append(f)
    save(run, items)
    return f


def update(run: Path, fid: str, **changes) -> Finding:
    items = load(run)
    for f in items:
        if f.id == fid:
            for k, v in changes.items():
                if v is not None:
                    setattr(f, k, v)
            if changes.get("status") is not None:
                f.decided = True
            save(run, items)
            return f
    raise KeyError(fid)


def previous_run(run: Path) -> Path | None:
    """The run of the same game just before this one (runs/<game>/<id>, ids sort by time)."""
    sibs = sorted(p for p in run.parent.iterdir() if p.is_dir() and (p / "findings.json").exists() and p.name < run.name)
    return sibs[-1] if sibs else None


def compare(run: Path) -> dict[str, list[Finding]]:
    prev = previous_run(run)
    now = [f for f in load(run) if f.status in ("lead", "verified")]
    if not prev:
        return {"new": now, "still_open": [], "fixed": []}
    before = {f.fingerprint(): f for f in load(prev) if f.status in ("lead", "verified")}
    now_fp = {f.fingerprint() for f in now}
    return {"new": [f for f in now if f.fingerprint() not in before],
            "still_open": [f for f in now if f.fingerprint() in before],
            "fixed": [f for fp, f in before.items() if fp not in now_fp]}
