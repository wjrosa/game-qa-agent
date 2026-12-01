"""gameqa MCP server: the eyes, hands, memory and standards of a QA team, for any MCP client to drive."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mcp.server.mcpserver import Image, MCPServer

from . import __version__
from . import findings as fstore
from . import report, review
from . import spec as specmod
from .link import Link, open_link
from .models import AREAS, Finding
from .pipeline import analyze as run_analysis
from .session import Session

PLAYBOOK = (Path(__file__).parent / "playbooks" / "qa_session.md").read_text(encoding="utf-8")

INSTRUCTIONS = """Game QA: play a game start to finish, record it, check it against how it should work, report what
does not fit with proposed fixes.

Loop: spec_get (or spec_template) -> game_connect -> session_start -> session_record -> play with game_act
(real input; cheats only for setup) and session_note -> session_end -> analyze -> review_queue/review_item/review_mark
-> verify leads (finding_update) -> report_build. The prompt `qa_session` has the full method; read it first.
Targets: "sim" (built-in demo game), "ws://127.0.0.1:47800/gqp" (a game with the GQP probe),
"reverse://127.0.0.1:47801" (a browser game whose probe connects to us)."""

mcp = MCPServer("gameqa", instructions=INSTRUCTIONS, version=__version__)

_link: Link | None = None
_session: Session | None = None


def _need_link() -> Link:
    if _link is None:
        raise RuntimeError("no game connected: call game_connect first")
    return _link


def _need_session() -> Session:
    if _session is None:
        raise RuntimeError("no session running: call session_start first")
    return _session


_LAST: dict[str, str] = {}


def _run(run_dir: str | None) -> Path:
    """The run to work on: the one named, else the running session's, else the last one ended here."""
    if run_dir:
        return Path(run_dir)
    if _session is not None:
        return _session.dir
    if "run" in _LAST:
        return Path(_LAST["run"])
    raise RuntimeError("give run_dir (the folder session_end returned)")


# ---------------------------------------------------------------- spec
@mcp.tool()
def spec_template() -> str:
    """A commented Game Spec template (YAML) to fill from the game's design docs, store page, source and data."""
    return specmod.TEMPLATE


@mcp.tool()
def spec_get(path: str) -> dict:
    """Load and validate a Game Spec; returns it with the beats of the route in order."""
    s = specmod.load(path)
    return {"spec": s.model_dump(), "route": [b.id for b in s.beats()]}


# ---------------------------------------------------------------- game link
@mcp.tool()
def game_connect(target: str = "sim") -> dict:
    """Connect to the game: "sim", "ws://host:port/gqp" (in-game probe) or "reverse://host:port" (browser probe
    connects to us; start this, then load the game page). Returns the game's hello (name, build, capabilities)."""
    global _link
    if _link is not None:
        _link.close()
    _link = open_link(target)
    return _link.info


@mcp.tool()
def game_state() -> dict:
    """The game's state as text: scene, beat, player, nearby entities, interactables, objectives, dialogue, UI."""
    if _session:
        return _session.observe()
    return _need_link().state()


@mcp.tool()
def game_act(action: dict) -> dict:
    """Do one thing in the game and get the new state. Prefer semantic actions:
    {"kind":"interact","target":id} {"kind":"goto","target":id,"mode":"walk"} {"kind":"press","control":"confirm"}
    {"kind":"move","x":1,"y":0,"seconds":2} {"kind":"pointer","x":0.5,"y":0.5} {"kind":"choose","index":0}
    {"kind":"wait","seconds":3} {"kind":"autoplay","goal":"win the fight","seconds":30}. Teleports mark the beat as assisted."""
    if _session:
        return _session.act(action)
    return {"reply": _need_link().act(action), "state": _need_link().state()}


@mcp.tool()
def game_cheat(name: str, args: dict | None = None) -> dict:
    """Setup only (god, teleport, give, set_flag, time_scale, skip_beat, seed). Marks the current beat assisted/skipped."""
    if _session:
        return _session.cheat(name, args)
    return _need_link().cheat(name, args)


@mcp.tool()
def game_screenshot(label: str = "") -> Image:
    """What is on screen now. Saved into the session's shots/ when a session runs."""
    if _session:
        return Image(path=str(_session.screenshot(label)))
    return Image(data=_need_link().screenshot(), format="png")


@mcp.tool()
def game_ui() -> dict:
    """The widget tree on screen now (text, rect, font size, overflow, whether buttons have an action)."""
    return _need_link().dump_ui()


# ---------------------------------------------------------------- session
@mcp.tool()
def session_start(spec_path: str | None = None, runs_root: str | None = None, name: str | None = None) -> dict:
    """Start a recorded session on the connected game. Everything is written to runs/<game>/<id>/ as it happens."""
    global _session
    _session = Session(_need_link(), spec_path, Path(runs_root) if runs_root else None, name)
    return _session.status()


@mcp.tool()
def session_record(on: bool = True) -> str:
    """Stream frames into the run (when the link can). Otherwise record the window and use session_attach_video."""
    return _need_session().record(on)


@mcp.tool()
def session_attach_video(path: str, offset_s: float = 0.0, audio_path: str | None = None) -> str:
    """Attach a recording of this run. offset_s = game time at the video's first frame. audio_path: a separate
    sound recording (e.g. the Unity probe's -gqp-audio WAV), measured instead of the video's track."""
    s = _need_session()
    s.attach_video(path)
    s._write_meta(video_offset_s=offset_s)
    if audio_path:
        s.attach_audio(audio_path)
    return f"attached {path}" + (f" and {audio_path}" if audio_path else "")


@mcp.tool()
def session_note(text: str) -> str:
    """A playtester note at this moment: confused, bored, surprised, delighted, cheated, stuck. Feeds fun/UX."""
    _need_session().note(text)
    return "noted"


@mcp.tool()
def session_status() -> dict:
    """Where the session is: time, scene, beat, frames recorded, coverage per beat."""
    return _need_session().status()


@mcp.tool()
def session_end() -> dict:
    """End the session: final state, full string dump, coverage written. Then call analyze."""
    global _session
    s = _need_session()
    d = s.end()
    _session = None
    _LAST["run"] = str(d)
    return {"run": str(d)}


@mcp.tool()
def route_play(path: str, stop_on_fail: bool = False, max_minutes: float | None = None) -> dict:
    """Play a route file (JSON/YAML: do/cheat/wait/until/expect/beat/note/shot steps) on the running session.
    Use it for the long scripted stretches of a full run; take over with game_act wherever judgement is needed."""
    from . import route
    lines: list[str] = []
    res = route.play(_need_session(), route.load(path), stop_on_fail, max_minutes, log=lines.append)
    res["log_tail"] = lines[-30:]
    return res


# ---------------------------------------------------------------- analysis and review
@mcp.tool()
def analyze(run_dir: str | None = None, lenses: list[str] | None = None, spec_path: str | None = None) -> dict:
    """Run the lenses on a run (default: the current/last one). Lenses: stability, progression, mechanics, balance,
    animation, performance, ux, audio, ui, text, visual, narrative. Re-running keeps verdicts already given."""
    return run_analysis(_run(run_dir), lenses, spec_path)


@mcp.tool()
def review_queue(run_dir: str) -> list[dict]:
    """What still has to be looked at or listened to before the run can pass."""
    return [{"id": r.id, "kind": r.kind, "title": r.title, "verdict": r.verdict} for r in review.load(Path(run_dir))]


@mcp.tool(structured_output=False)   # text + picture: not a JSON structure
def review_item(run_dir: str, item_id: str) -> list[Any]:
    """One review item: its picture (sheet/screen) or file, and the describe-first questions to answer."""
    run = Path(run_dir)
    it = next(r for r in review.load(run) if r.id == item_id)
    head = f"{it.title}\n\n{review.DESCRIBE_FIRST}\n\nQuestions:\n" + "\n".join(f"- {q}" for q in it.questions)
    p = run / it.file
    if it.kind in ("sheet", "screen"):
        return [head, Image(path=str(p))]
    if it.kind == "transcript":
        return [head, p.read_text(encoding="utf-8")]
    return [head + f"\n\nAudio file: {p} (a human should listen; you can only judge the measurements)"]


@mcp.tool()
def review_mark(run_dir: str, item_id: str, verdict: str, note: str) -> dict:
    """Verdict on a review item: ok | bug | not_seen, with a sentence saying what was seen (the proof of looking).
    For 'bug', also call finding_add with the details."""
    return review.mark(Path(run_dir), item_id, verdict, note).model_dump()


@mcp.tool()
def findings_list(run_dir: str, status: str | None = None, area: str | None = None) -> list[dict]:
    """Findings of a run, optionally filtered by status (lead, verified, rejected, wontfix, fixed) or area."""
    out = []
    for f in fstore.load(Path(run_dir)):
        if (status and f.status != status) or (area and f.area != area):
            continue
        out.append(f.model_dump(exclude_defaults=True))
    return out


@mcp.tool()
def finding_add(run_dir: str, area: str, title: str, severity: str = "minor", expected: str = "", actual: str = "",
                evidence: list[str] | None = None, repro: str = "", fix: str = "", t: float | None = None,
                status: str = "lead", note: str = "") -> dict:
    """Add a finding from play or review. area is one of: """ + ", ".join(AREAS) + """. Put the proposed fix in fix;
    evidence = sheet/shot paths, timestamps, quotes. status verified only when measured, re-seen or reproduced."""
    if area not in AREAS:
        raise ValueError(f"area must be one of {AREAS}")
    f = Finding(area=area, title=title, severity=severity, expected=expected, actual=actual, evidence=evidence or [],
                repro=repro, fix=fix, t=t, status=status, note=note, source="agent", lens="agent")
    return fstore.add(Path(run_dir), f).model_dump(exclude_defaults=True)


@mcp.tool()
def finding_update(run_dir: str, finding_id: str, status: str | None = None, note: str | None = None,
                   severity: str | None = None, fix: str | None = None, repro: str | None = None) -> dict:
    """Verify (verified), reject as a false alarm (rejected) or accept (wontfix) a finding; say why in note."""
    if status in ("verified", "rejected") and not (note and len(note) >= 12):
        raise ValueError("say what you checked in note (a closer look, a measurement or a reproduction)")
    return fstore.update(Path(run_dir), finding_id, status=status, note=note, severity=severity, fix=fix,
                         repro=repro).model_dump(exclude_defaults=True)


@mcp.tool()
def report_build(run_dir: str) -> dict:
    """Write REPORT.md and report.html and return the gate: PASS, FAIL or INCOMPLETE, with the reasons."""
    return report.build(Path(run_dir))


# ---------------------------------------------------------------- prompts
@mcp.prompt()
def qa_session(game: str = "the game", focus: str = "") -> str:
    """The full QA method: plan the route, play like a player, review with fresh eyes, verify, report."""
    extra = f"\n\nThis session's focus: {focus}" if focus else ""
    return f"Run a full QA session on {game}.{extra}\n\n{PLAYBOOK}"


@mcp.prompt()
def lens_review(run_dir: str, item_id: str) -> str:
    """Instructions for a fresh reviewer of ONE review item (give this to a subagent that did not play)."""
    return (f"You review item {item_id} of the QA run at {run_dir}. You did not play this game and do not know what "
            f"changed. Call review_item, {review.DESCRIBE_FIRST} List everything a player would find wrong or odd. "
            f"Then call review_mark with ok, bug or not_seen and one sentence of what you saw, and finding_add for each bug.")


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
