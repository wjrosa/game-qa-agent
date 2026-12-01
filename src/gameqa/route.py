"""Routes: a scripted path through the whole game, played through the probe with real input where the game allows.

A route is how a full run stays affordable and repeatable: the agent (or a converter from the game's own test
files) writes the path once; every session replays it, records everything, and the lenses judge what happened.
The agent can still take over at any step (the MCP tools work mid-route), and coverage stays honest: a step that
needed a cheat or a teleport marks its beat `assisted`.

    {
      "name": "Full game",
      "steps": [
        {"beat": "title"},
        {"do": [{"kind": "press", "control": "confirm"}]},
        {"until": {"input_mode": "gameplay"}, "timeout": 60},
        {"beat": "Room 04 - Elevator lobby"},
        {"do": [{"kind": "goto", "pos": [-41, 0.8, -2], "mode": "walk"}]},
        {"cheat": "kill", "args": {"target": "Pagliasombro"}},
        {"wait": 2},
        {"expect": {"flags": ["lobby_enemy_defeated"]}},
        {"note": "the lobby clown reaches her before the room is visible"}
      ]
    }

Step kinds: do (list of GQP actions), click (a menu button by its text), cheat, wait (game seconds), until ({flags, items, scene, beat, input_mode},
timeout, optional cycle: [actions] + every: s to nudge the game while waiting), expect ({flags, items, scene}), beat (label the next steps, for the report), note, shot (screenshot).
"""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import yaml

from .session import Session


def load(path: str | Path) -> dict:
    text = Path(path).read_text(encoding="utf-8")
    return yaml.safe_load(text) if str(path).endswith((".yaml", ".yml")) else json.loads(text)


def _has(state: dict, cond: dict) -> list[str]:
    """What in cond is NOT true in state (empty list = all true)."""
    miss = []
    flags = state.get("flags") or {}
    have_flags = {k for k, v in flags.items() if v} if isinstance(flags, dict) else set(flags)
    for f in cond.get("flags", []):
        if f not in have_flags:
            miss.append(f"flag {f}")
    items = {i.get("id") for i in state.get("inventory") or []} | {i.get("name") for i in state.get("inventory") or []}
    for it in cond.get("items", []):
        if it not in items:
            miss.append(f"item {it}")
    for key in ("scene", "beat", "input_mode"):
        if key in cond and state.get(key) != cond[key]:
            miss.append(f"{key} {cond[key]!r} (is {state.get(key)!r})")
    return miss


def play(session: Session, route: dict, stop_on_fail: bool = False, max_minutes: float | None = None,
         log=print) -> dict:
    started = time.time()
    label = None

    def rlog(**kw):
        session.log("route", t=session.last_state.get("t"), **kw)

    results = {"steps": 0, "failed": [], "timeouts": []}
    for n, step in enumerate(route.get("steps", []), 1):
        if max_minutes and time.time() - started > max_minutes * 60:
            rlog(step=n, status="stopped", reason=f"max {max_minutes} min")
            break
        results["steps"] = n
        try:
            if "beat" in step:
                label = step["beat"]
                rlog(step=n, beat=label, status="beat")
                log(f"[{n}] -- {label}")
            if "do" in step:
                for a in step["do"]:
                    r = session.act(a)["reply"]
                    if not r.get("accepted", True):
                        rlog(step=n, beat=label, status="refused", action=a, reply=r)
                        log(f"[{n}] refused {a.get('kind')} {a.get('target', '')}: {r.get('reason')}")
            if "click" in step:
                # press a menu button by its text, through the pointer (the real input path)
                want = str(step["click"]).strip().lower()
                ui = session.link.dump_ui()
                w = next((w for w in ui.get("widgets", []) if w.get("visible", True)
                          and (w.get("text") or "").strip().lower() == want), None)
                if w is None:
                    rlog(step=n, beat=label, status="refused", reason=f"no widget with text {step['click']!r}")
                    log(f"[{n}] no widget {step['click']!r} on {ui.get('screen')}")
                else:
                    r = w["rect"]
                    session.act({"kind": "pointer", "x": r[0] + r[2] / 2, "y": r[1] + r[3] / 2})
            if "cheat" in step:
                session.cheat(step["cheat"], step.get("args") or {})
            if "wait" in step:
                session.act({"kind": "wait", "seconds": float(step["wait"])})
            if "until" in step:
                limit = float(step.get("timeout", 30))
                waited, miss = 0.0, _has(session.last_state, step["until"])
                cycle, every, k = step.get("cycle") or [], float(step.get("every", 10)), 0
                while miss and waited < limit:
                    if cycle and waited % every < 1.0:      # nudge the game (walk between spots) while waiting
                        session.act(cycle[k % len(cycle)])
                        k += 1
                    session.act({"kind": "wait", "seconds": 1.0})
                    waited += 1.0
                    miss = _has(session.last_state, step["until"])
                if miss:
                    results["timeouts"].append({"step": n, "beat": label, "missing": miss})
                    rlog(step=n, beat=label, status="timeout", missing=miss, after_s=waited)
                    log(f"[{n}] until timed out after {waited:.0f} s: {miss}")
                    if stop_on_fail:
                        break
            if "expect" in step:
                miss = _has(session.last_state, step["expect"])
                status = "fail" if miss else "pass"
                rlog(step=n, beat=label, status=status, missing=miss, expect=step["expect"])
                if miss:
                    results["failed"].append({"step": n, "beat": label, "missing": miss})
                    log(f"[{n}] expect failed in {label}: {miss}")
                    if stop_on_fail:
                        break
            if "note" in step:
                session.note(step["note"])
            if "shot" in step:
                session.screenshot(str(step["shot"]))
        except Exception as e:     # a dead link or a refused cheat: record it, keep the run going if we can
            rlog(step=n, beat=label, status="error", error=str(e)[:300])
            results["failed"].append({"step": n, "beat": label, "error": str(e)[:300]})
            log(f"[{n}] error: {e}")
            if "not connected" in str(e) or stop_on_fail:
                break
    results["minutes"] = round((time.time() - started) / 60, 1)
    return results


def route_findings(ctx) -> None:
    """Lens: what the route expected at the end of each beat and did not find (the game blocked or broke)."""
    for r in ctx.timeline:
        if r.get("type") != "route" or r.get("status") not in ("fail", "timeout"):
            continue
        what = ", ".join(r.get("missing") or [])
        ctx.add("progression", area="progression", title=f"{r.get('beat') or 'route'}: {what[:80]} never happened",
                severity="major", status="lead", beat=r.get("beat"), key=f"route-{r.get('beat')}-{what}",
                t=r.get("t"), expected=f"after this beat: {what}",
                actual=(f"waited {r['after_s']:.0f} s; " if r.get("after_s") else "checked at the end of the beat; ")
                + "not in the game state",
                fix="Replay the beat from its checkpoint and watch the step before: a trigger that did not fire, a "
                    "prompt that did not take the press, or a route step that no longer matches the room.",
                evidence=[f"route step {r.get('step')}"])
