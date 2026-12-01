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
                if hasattr(session, "route_beat"):
                    session.route_beat(label)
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
                    if hasattr(session, "goal_missed"):
                        session.goal_missed(miss)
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
    """Lens: what the route expected in each beat and did not find. One lead per beat (an 'until' timeout and the
    beat's 'expect' name the same flags). A flag that came true later in the run is a route checked too early, not
    a broken game (Bernadette pilot, 1 Dec 2026: 145 leads, most of them the bot failing a puzzle)."""
    first_seen: dict[str, float] = {}
    for s in ctx.states:
        fl = s.get("flags") or {}
        for k, v in (fl.items() if isinstance(fl, dict) else ((k, True) for k in fl)):
            if v and f"flag {k}" not in first_seen:
                first_seen[f"flag {k}"] = s.get("t") or 0
        for it in s.get("inventory") or []:
            name = it if isinstance(it, str) else (it.get("id") or it.get("name"))
            if f"item {name}" not in first_seen:
                first_seen[f"item {name}"] = s.get("t") or 0
    beats: dict[str, dict] = {}
    for r in ctx.timeline:
        if r.get("type") != "route" or r.get("status") not in ("fail", "timeout"):
            continue
        b = beats.setdefault(r.get("beat") or "route", {"missing": [], "t": r.get("t"), "steps": [], "waited": 0.0})
        b["missing"] += [m for m in r.get("missing") or [] if m not in b["missing"]]
        b["steps"].append(r.get("step"))
        b["waited"] += r.get("after_s") or 0
    for beat, b in beats.items():
        late = {m: first_seen[m] for m in b["missing"] if m in first_seen and first_seen[m] > (b["t"] or 0)}
        never = [m for m in b["missing"] if m not in late]
        if late:
            ctx.add("progression", area="progression", title=f"{beat}: route checked too early for {', '.join(late)[:70]}",
                    severity="polish", status="lead", beat=beat, key=f"route-late-{beat}", t=b["t"],
                    expected="the route's expectation holds when it is checked",
                    actual="; ".join(f"{m} came true at {_mmss(t)}" for m, t in late.items()),
                    fix="Move the expectation later in the route (or wait on it with 'until').",
                    evidence=[f"route steps {b['steps']}"])
        if never:
            ctx.add("progression", area="progression", title=f"{beat}: {', '.join(never)[:80]} never happened",
                    severity="major", status="lead", beat=beat, key=f"route-{beat}",
                    t=b["t"], expected=f"in this beat: {', '.join(never)}",
                    actual=(f"waited {b['waited']:.0f} s; " if b["waited"] else "checked at the end of the beat; ")
                    + "never in the game state for the rest of the run",
                    fix="Replay the beat from its checkpoint by hand first: if a player can do it, the route step is "
                        "wrong (a puzzle the bot cannot solve, a trigger it never reaches); if not, the game blocks it.",
                    evidence=[f"route steps {b['steps']}"])


def _mmss(t) -> str:
    return "?" if t is None else f"{int(t // 60)}:{int(t % 60):02d}"


def coverage_from_timeline(run, spec) -> bool:
    """Rebuild the spec beats' coverage from the route records of a run (runs recorded before route beats counted
    as coverage). Changes session.json only when a spec beat named by the route still reads 'not_reached'."""
    import json
    from pathlib import Path

    run = Path(run)
    meta_p = run / "session.json"
    meta = json.loads(meta_p.read_text(encoding="utf-8"))
    cov = meta.setdefault("coverage", {})
    by_label = {}
    for b in spec.beats():
        by_label[b.id] = by_label[b.name] = b.id
    cur, changed = None, False
    with open(run / "timeline.jsonl", encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            r = json.loads(line)
            typ = r.get("type")
            if typ == "route" and r.get("status") == "beat":
                cur = by_label.get(r.get("beat"))
                if cur:
                    c = cov.setdefault(cur, {"beat": cur, "mark": "not_reached", "first_t": None, "last_t": None,
                                             "shortcuts": [], "goal_missed": []})
                    if c["mark"] == "not_reached":
                        c["mark"], c["first_t"], changed = "played", r.get("t"), True
                    c["last_t"] = r.get("t")
                continue
            if not cur:
                continue
            c = cov[cur]
            what = None
            if typ == "cheat":
                what = f"cheat:{r.get('name')}"
            elif typ == "action" and (r.get("action") or {}).get("kind") == "goto" and r["action"].get("mode") == "teleport":
                what = "act:teleport"
            elif typ == "route" and r.get("status") == "fail":
                c.setdefault("goal_missed", [])
                c["goal_missed"] += [m for m in r.get("missing") or [] if m not in c["goal_missed"]]
                changed = True
            if what:
                if what not in c["shortcuts"]:
                    c["shortcuts"].append(what)
                if c["mark"] == "played":
                    c["mark"] = "assisted"
                changed = True
    if changed:
        meta_p.write_text(json.dumps(meta, indent=1, ensure_ascii=False), encoding="utf-8")
    return changed
