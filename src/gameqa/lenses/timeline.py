"""Lenses that judge the event stream and state samples: numbers, not pictures."""
from __future__ import annotations

import re

from collections import Counter, defaultdict

from . import Context


def _mmss(t: float | None) -> str:
    if t is None:
        return "?"
    return f"{int(t // 60)}:{int(t % 60):02d}"


# ----------------------------------------------------------------- stability
def stability(ctx: Context) -> None:
    groups: dict[str, list[dict]] = defaultdict(list)
    for e in ctx.ev("log"):
        if e["data"].get("level") in ("error", "exception"):
            groups[e["data"].get("message", "")].append(e)
    for msg, evs in groups.items():
        first = evs[0]
        exc = first["data"].get("level") == "exception"
        ctx.add("stability", area="stability", title=f"{'Exception' if exc else 'Error'}: {msg[:90]}",
                severity="major" if exc else "minor", status="verified", t=first["t"], key=msg,
                actual=f"logged {len(evs)} time(s), first at {_mmss(first['t'])}",
                expected="no errors or exceptions during normal play",
                evidence=[f"stack: {first['data'].get('stack', '(none)')}"],
                fix="Fix the code at the top of the stack; an exception during play often leaves an animation, a sound "
                    "or a state change undone even when the game seems to continue.",
                note="logged by the game itself")
    if ctx.timeline and ctx.timeline[-1].get("type") != "end":
        ctx.add("stability", area="stability", title="Session did not end cleanly (crash, hang or lost connection)",
                severity="blocker", status="lead", key="no-clean-end",
                actual="the timeline stops without an end record", fix="Check the game's crash log at the last timestamp.")


# ----------------------------------------------------------------- progression
def progression(ctx: Context) -> None:
    import json
    meta = json.loads((ctx.run / "session.json").read_text(encoding="utf-8"))
    cov = meta.get("coverage", {})
    for beat in ctx.spec.beats():
        mark = cov.get(beat.id, {}).get("mark", "not_reached")
        if mark == "not_reached":
            ctx.add("progression", area="progression", title=f"Beat not reached: {beat.name or beat.id}",
                    severity="major", status="lead", beat=beat.id, key=beat.id,
                    expected=f"the run reaches '{beat.objective or beat.id}'",
                    actual="the session ended before this beat",
                    fix="Find out whether the game blocked progress (softlock, missing trigger) or the run stopped; "
                        "replay from the previous beat's checkpoint.")
    softlock_min = float(getattr(ctx.spec, "progression_softlock_minutes", 5.0))
    progress = sorted(e["t"] for e in ctx.events if e.get("event") in ("objective", "beat_changed", "scene_changed", "item"))
    acts = [r for r in ctx.timeline if r.get("type") == "action"]
    if progress and acts:
        times = [s.get("t") for s in ctx.states if s.get("t") is not None]
        end = max(times) if times else progress[-1]
        for a, b in zip(progress, progress[1:] + [end]):
            if b - a >= softlock_min * 60:
                ctx.add("progression", area="progression", title=f"No progress for {(b - a) / 60:.0f} min",
                        severity="major", status="lead", t=a, t_end=b, key=f"stall-{ctx.beat_at(a)}",
                        actual=f"no objective, item or scene change between {_mmss(a)} and {_mmss(b)} while playing",
                        expected=f"progress at least every {softlock_min:.0f} min",
                        fix="Check whether the next step is discoverable (signposting) or blocked (softlock).")


# ----------------------------------------------------------------- mechanics
def _match(e: dict, pat: dict) -> bool:
    if e.get("event") != pat.get("event"):
        return False
    return all(e["data"].get(k) == v for k, v in pat.items() if k != "event")


def mechanics(ctx: Context) -> None:
    for rule in ctx.spec.mechanics:
        for e in ctx.events:
            if not _match(e, rule.when):
                continue
            ok = any(_match(f, rule.then) and e["t"] <= f["t"] <= e["t"] + rule.within_s for f in ctx.events)
            if not ok:
                ctx.add("mechanics", area="mechanics", title=f"Rule broken: {rule.text}", severity="major",
                        status="verified", t=e["t"], key=rule.id,
                        expected=f"{rule.then} within {rule.within_s:g} s of {rule.when}",
                        actual=f"at {_mmss(e['t'])} the cause happened and the effect did not follow",
                        evidence=[f"cause event: {e}"],
                        fix=f"Trace the handler that should produce {rule.then.get('event')} "
                            f"{ {k: v for k, v in rule.then.items() if k != 'event'} } after the cause.",
                        note="measured on the event stream")
    # presses the game ignored: dead buttons, unclear prompts or input eaten by a state
    dead = Counter()
    first: dict = {}
    for e in ctx.ev("input"):
        if not e["data"].get("consumed", True):
            k = (ctx.scene_at(e["t"]), e["data"].get("control"))
            dead[k] += 1
            first.setdefault(k, e["t"])
    for (scene, control), n in dead.items():
        ctx.add("mechanics", area="ux", title=f"Input '{control}' did nothing in {scene} ({n}x)", severity="minor",
                status="lead", t=first[(scene, control)], key=f"dead-{scene}-{control}",
                actual=f"the game reported the press as not consumed {n} time(s)",
                expected="every press a player is invited to make has a visible response",
                fix="Either respond (sound, animation, message) or stop inviting the press here.")


# ----------------------------------------------------------------- balance and challenge
def balance(ctx: Context) -> None:
    b = ctx.spec.balance
    hits_min = ctx.limit("balance", "min_hits_to_die", b.min_hits_to_die)
    first_min = ctx.limit("balance", "min_seconds_to_first_hit", b.min_seconds_to_first_hit)
    deaths_max = ctx.limit("balance", "max_deaths_per_beat", b.max_deaths_per_beat)
    far = float(getattr(b, "max_hit_distance", 2.0))
    if not ctx.spec.given("balance"):
        ctx.generic_limits.append(f"balance.max_hit_distance = {far} (default, melee)")

    hits_since = 0
    worst: dict[str, int] = {}
    deaths_by_beat: Counter = Counter()
    for e in ctx.events:
        if e.get("event") == "damage" and e["data"].get("target") == "player":
            hits_since += 1
        elif e.get("event") == "death" and e["data"].get("target") == "player":
            beat = ctx.beat_at(e["t"]) or "?"
            deaths_by_beat[beat] += 1
            worst[beat] = min(worst.get(beat, 10**6), hits_since)
            hits_since = 0
    for beat, hits in worst.items():
        if hits_min and hits < hits_min:
            ctx.add("balance", area="balance", title=f"Player dies in {hits} hits in {beat}", severity="major",
                    status="verified", beat=beat, key=f"hits-{beat}",
                    expected=f"at least {hits_min} hits to die", actual=f"died after {hits} hits",
                    fix="Lower enemy damage, raise player health, or add healing/invulnerability frames before this beat.",
                    note="counted from damage and death events")
    for beat, n in deaths_by_beat.items():
        if deaths_max and n > deaths_max:
            ctx.add("balance", area="challenge", title=f"{n} deaths in {beat}", severity="major", status="verified",
                    beat=beat, key=f"deaths-{beat}", expected=f"at most {deaths_max} deaths for a first-time player",
                    actual=f"{n} deaths", fix="Ease the beat or teach the threat before it (telegraph, safe first encounter).",
                    note="counted from death events")

    # time from arriving (scene loaded) to the first hit taken
    for sc in ctx.ev("scene_changed"):
        arrive = sc["t"] + float(sc["data"].get("load_s") or 0)
        nxt = [e for e in ctx.events if e.get("event") == "scene_changed" and e["t"] > sc["t"]]
        leave = nxt[0]["t"] if nxt else float("inf")
        hit = next((e for e in ctx.ev("damage") if e["data"].get("target") == "player" and arrive <= e["t"] < leave), None)
        if hit and first_min and hit["t"] - arrive < first_min:
            ctx.add("balance", area="challenge", title=f"Hit {hit['t'] - arrive:.1f} s after arriving in {sc['data'].get('to')}",
                    severity="minor", status="verified", t=hit["t"], key=f"firsthit-{sc['data'].get('to')}",
                    expected=f"at least {first_min:g} s to see the room before the first hit",
                    actual=f"{hit['data'].get('source')} hit {hit['t'] - arrive:.1f} s after the load",
                    fix="Move the enemy's spawn or delay its aggro until the player has seen it.", note="measured")

    farhits = [e for e in ctx.ev("damage") if e["data"].get("target") == "player" and (e["data"].get("distance") or 0) > far]
    by_src = defaultdict(list)
    for e in farhits:
        by_src[e["data"].get("source")].append(e)
    for src, evs in by_src.items():
        d = max(e["data"]["distance"] for e in evs)
        ctx.add("balance", area="mechanics", title=f"{src} hits the player from {d:.1f} m", severity="major",
                status="lead", t=evs[0]["t"], key=f"farhit-{src}",
                expected=f"melee hits land within {far:g} m (unless {src} is ranged)",
                actual=f"{len(evs)} hit(s) at up to {d:.1f} m",
                fix=f"Check {src}'s attack range against its reach and animation; feels like being hit by nothing.")

    # pacing: time in each beat against its expected minutes
    factor = b.max_beat_time_factor
    spans = defaultdict(float)
    marks = [(e["t"], e["data"].get("to")) for e in ctx.ev("beat_changed")]
    times = [s.get("t") for s in ctx.states if s.get("t") is not None]
    if marks and times:
        bounds = marks + [(max(times), None)]
        for (t0, beat), (t1, _) in zip(bounds, bounds[1:]):
            spans[beat] += t1 - t0
    for beat in ctx.spec.beats():
        if beat.expected_minutes and factor and spans.get(beat.id, 0) > beat.expected_minutes * 60 * factor:
            ctx.add("balance", area="fun", title=f"{beat.name or beat.id} took {spans[beat.id] / 60:.1f} min",
                    severity="minor", status="lead", beat=beat.id, key=f"pace-{beat.id}",
                    expected=f"about {beat.expected_minutes:g} min", actual=f"{spans[beat.id] / 60:.1f} min",
                    fix="Look for where the time went (deaths, backtracking, unclear goal) in the timeline.")


# ----------------------------------------------------------------- animation (from state samples)
def animation(ctx: Context) -> None:
    """Sliding: moving while the pose is an idle clip. A pose the probe could not name (None) is unknown, not idle:
    projectiles and pooled props have no animator (Bernadette pilot, 1 Dec 2026: 21 false 'None pose' majors)."""
    run_s: dict = {}
    seen: dict = {}
    unnamed: set = set()
    for s in ctx.states:
        moving_now = set()
        for ent in (s.get("entities") or []) + ([dict(s["player"], id="player")] if s.get("player") else []):
            anim = ent.get("anim")
            if not 0.3 < (ent.get("speed") or 0) <= 15:      # standing, or a teleport/respawn jump between samples
                continue
            if not anim:
                unnamed.add(ent.get("id"))
                continue
            if re.search(r"idle|stand", str(anim), re.I):
                eid = ent.get("id")
                moving_now.add(eid)
                run_s[eid] = run_s.get(eid, 0) + 1
                if run_s[eid] >= 2:                           # two samples in a row, not a blend frame
                    seen.setdefault(eid, (s.get("t"), ent))
        for eid in list(run_s):
            if eid not in moving_now:
                run_s[eid] = 0
    for eid, (t, ent) in seen.items():
        # the player and companions are moved by the QA bot (goto), which may bypass the game's own locomotion
        botty = eid == "player" or ent.get("kind") == "companion"
        ctx.add("animation", area="animation", title=f"{eid} moves in its '{ent.get('anim')}' pose (sliding)",
                severity="major", status="lead" if botty else "verified", t=t, key=f"slide-{eid}",
                expected="a moving character plays a walk/run animation",
                actual=f"speed {ent.get('speed')} m/s with animation '{ent.get('anim')}'",
                fix="Drive the animator's speed parameter from the real velocity, or check the locomotion state transition.",
                note="state samples from the probe, two in a row")
    if unnamed:
        ctx.not_covered.append(f"animation: {len(unnamed)} moving entities had no readable pose (anim missing in the "
                               f"probe state), so sliding was not checked for them: {', '.join(sorted(map(str, unnamed))[:6])}")


# ----------------------------------------------------------------- performance
def performance(ctx: Context) -> None:
    p = ctx.spec.performance
    min_fps = ctx.limit("performance", "min_fps", p.min_fps)
    p99_max = ctx.limit("performance", "max_frame_ms_p99", p.max_frame_ms_p99)
    load_max = ctx.limit("performance", "max_load_s", p.max_load_s)
    growth_max = ctx.limit("performance", "max_memory_growth_mb_per_min", p.max_memory_growth_mb_per_min)
    stats = ctx.ev("frame_stats")
    if not stats:
        ctx.not_covered.append("performance: the game sent no frame_stats events")
    by_scene = defaultdict(list)
    for e in stats:
        by_scene[ctx.scene_at(e["t"])].append(e)
    import json
    meta = json.loads((ctx.run / "session.json").read_text(encoding="utf-8")) if (ctx.run / "session.json").exists() else {}
    # a run that recorded video measured the recorder too: its numbers point the way but prove nothing
    recorded = bool(meta.get("video"))
    perf_status = "lead" if recorded else "verified"
    perf_note = "; the run was recording video, so measure again without it" if recorded else ""
    loading_t = [(s.get("t") or 0) for s in ctx.states if s.get("input_mode") == "loading"]

    def loading_near(t, pad=5.0):
        return any(abs(t - lt) <= pad for lt in loading_t)

    for scene, evs in by_scene.items():
        low = [e for e in evs if min_fps and e["data"].get("fps", 999) < min_fps]
        slow = [e for e in evs if p99_max and e["data"].get("frame_ms_p99", 0) > p99_max]
        if len(low) >= 3:
            fps = sorted(e["data"]["fps"] for e in evs if e["data"].get("fps") is not None)
            share = len(low) / max(1, len(evs))
            ctx.add("performance", area="performance", title=f"FPS under {min_fps:g} in {scene} {share:.0%} of the time",
                    severity="major" if share >= 0.25 else "minor", status=perf_status, t=low[0]["t"], key=f"fps-{scene}",
                    expected=f">= {min_fps:g} fps",
                    actual=f"median {fps[len(fps) // 2]:g} fps, 5th percentile {fps[len(fps) // 20]:g} fps; "
                           f"{len(low)} of {len(evs)} one-second samples under the limit",
                    fix="Profile this scene (draw calls, scripts per frame, physics).", note="frame_stats" + perf_note)
        if len(slow) >= 3:
            ctx.add("performance", area="performance", title=f"Frame-time spikes in {scene}", severity="minor",
                    status=perf_status, t=slow[0]["t"], key=f"p99-{scene}",
                    expected=f"p99 frame time <= {p99_max:g} ms",
                    actual=f"p99 up to {max(e['data']['frame_ms_p99'] for e in slow):g} ms, max "
                           f"{max(e['data'].get('frame_ms_max', 0) for e in slow):g} ms, over {len(slow)} s",
                    fix="Look for per-frame allocations (GC), synchronous loading or a spike-y script in this scene.",
                    note="frame_stats")
        # loading fills memory on purpose: fit only play time, away from any loading overlay
        mem = [(e["t"], e["data"]["mem_mb"]) for e in evs if e["data"].get("mem_mb") is not None
               and not loading_near(e["t"]) and "load" not in str(scene).lower()]
        if growth_max and len(mem) >= 10 and mem[-1][0] - mem[0][0] >= 10:
            n = len(mem)
            mt = sum(t for t, _ in mem) / n
            mm = sum(m for _, m in mem) / n
            slope = sum((t - mt) * (m - mm) for t, m in mem) / max(1e-9, sum((t - mt) ** 2 for t, _ in mem))
            if slope * 60 > growth_max:
                ctx.add("performance", area="performance", title=f"Memory grows {slope * 60:.0f} MB/min in {scene}",
                        severity="major", status=perf_status, t=mem[0][0], key=f"mem-{scene}",
                        expected=f"<= {growth_max:g} MB/min while playing",
                        actual=f"{mem[0][1]:.0f} -> {mem[-1][1]:.0f} MB in {mem[-1][0] - mem[0][0]:.0f} s",
                        fix="Take two memory snapshots a minute apart in this scene and diff them (leaked objects, "
                            "textures or pooled items never returned).", note="linear fit of frame_stats.mem_mb")
    for sc in ctx.ev("scene_changed"):
        ls = sc["data"].get("load_s")
        if load_max and ls and ls > load_max:
            ctx.add("performance", area="performance", title=f"Loading {sc['data'].get('to')} takes {ls:.0f} s",
                    severity="minor", status="verified", t=sc["t"], key=f"load-{sc['data'].get('to')}",
                    expected=f"<= {load_max:g} s", actual=f"{ls:.1f} s", fix="Stream or preload the scene.")


# ----------------------------------------------------------------- UX
WHAT = {"damage": "is hurt", "death": "dies", "item": "picks something up"}


def ux(ctx: Context) -> None:
    lim = ctx.limit("ui_ux", "max_seconds_to_first_control", ctx.spec.ui_ux.max_seconds_to_first_control)
    t0 = next((s.get("t") for s in ctx.states if s.get("t") is not None), None)
    tg = next((s.get("t") for s in ctx.states if s.get("input_mode") == "gameplay"), None)
    if t0 is not None and tg is not None and lim and tg - t0 > lim:
        ctx.add("ux", area="ux", title=f"{tg - t0:.0f} s from start to first gameplay", severity="minor",
                status="verified", t=tg, key="time-to-play", expected=f"<= {lim:g} s", actual=f"{tg - t0:.0f} s",
                fix="Shorten logos/intro, let the player skip, or put control in their hands earlier.")
    # without a spec mapping, still expect SOME sound when the player is hurt, dies or picks something up
    if not ctx.spec.audio.sounds_for_events and ctx.ev("sound"):
        ctx.generic_limits.append("audio: any sfx within 1 s of player damage/death/item (default)")
        sfx = [s for s in ctx.ev("sound") if s["data"].get("bus") in ("sfx", "voice", None)]
        for ev_name in ("damage", "death", "item"):
            evs = [e for e in ctx.ev(ev_name) if ev_name == "item" or e["data"].get("target") == "player"]
            silent = [e for e in evs if not any(e["t"] - 0.05 <= s["t"] <= e["t"] + 1.0 for s in sfx)]
            if evs and len(silent) / len(evs) > 0.5:
                ctx.add("ux", area="sfx", title=f"No sound when the player {WHAT[ev_name]}", severity="minor",
                        status="lead", t=silent[0]["t"], key=f"nosound-any-{ev_name}",
                        expected=f"a sound effect within 1 s of every player {ev_name}",
                        actual=f"{len(silent)} of {len(evs)} had no sound event at all",
                        fix=f"Play a sound in the {ev_name} handler (or map it in spec audio.sounds_for_events).")
    # sounds the spec expects after an event (a hit with no hurt sound reads as a bug to players)
    for ev_name, sound in ctx.spec.audio.sounds_for_events.items():
        evs = [e for e in ctx.ev(ev_name) if ev_name != "damage" or e["data"].get("target") == "player"]
        missing = [e for e in evs if not any(s["data"].get("name", "").startswith(sound) and e["t"] <= s["t"] <= e["t"] + 1.0
                                             for s in ctx.ev("sound"))]
        if evs and len(missing) / len(evs) > 0.5:
            ctx.add("ux", area="sfx", title=f"No '{sound}' sound on {ev_name}", severity="minor", status="verified",
                    t=missing[0]["t"], key=f"nosound-{ev_name}",
                    expected=f"a '{sound}' sound within 1 s of every {ev_name}",
                    actual=f"{len(missing)} of {len(evs)} {ev_name} events had none",
                    fix=f"Hook the {ev_name} handler to play '{sound}' (and check the mixer bus is not muted).",
                    note="sound events from the probe")
