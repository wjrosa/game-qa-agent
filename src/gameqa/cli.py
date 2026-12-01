"""gameqa command line: serve the MCP server, run the demo, analyze/report/gate a run, check a probe."""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path


def _probe_check(target: str) -> int:
    from PIL import Image

    from .link import LinkError, open_link
    rows: list[tuple[str, str, str]] = []

    def check(name, fn, required):
        try:
            detail = fn()
            rows.append((name, "ok", detail or ""))
        except Exception as e:      # every failure is a row in the table, not a crash of the checker
            rows.append((name, "FAIL" if required else "missing", str(e)[:120]))

    print(f"connecting to {target} ..." + (" (start the game page now)" if target.startswith("reverse://") else ""))
    try:
        link = open_link(target)
    except LinkError as e:
        print(e)
        return 1
    info = link.info
    rows.append(("hello", "ok", f"{info.get('game')} {info.get('build')} {info.get('engine')} {info.get('protocol')}"))

    def state():
        s = link.state()
        miss = [k for k in ("t", "frame", "scene", "input_mode") if k not in s]
        if miss:
            raise ValueError(f"state lacks {miss}")
        extra = [k for k in ("player", "entities", "interactables", "objectives", "dialogue", "ui") if k in s]
        return "has " + ", ".join(extra) if extra else "only the required fields"

    def act():
        r = link.act({"kind": "wait", "seconds": 1})
        if "accepted" not in r:
            raise ValueError(f"act reply lacks 'accepted': {r}")
        return json.dumps(r)

    def shot():
        im = Image.open(io.BytesIO(link.screenshot()))
        return f"{im.width}x{im.height} {im.mode}"

    check("state", state, True)
    check("act wait", act, True)
    check("screenshot", shot, True)
    caps = link.capabilities
    if "dump_text" in caps:
        check("dump_text", lambda: f"{len(link.dump_text())} strings", False)
    if "dump_ui" in caps:
        check("dump_ui", lambda: f"screen {link.dump_ui().get('screen')}", False)
    if "checkpoints" in caps:
        check("checkpoints", lambda: f"{len(link.call('checkpoints').get('items', []))} checkpoints", False)
    time.sleep(1.5)
    kinds = sorted({e.get("event") for e in link.drain_events()})
    rows.append(("events", "ok" if kinds else "none", ", ".join(kinds) or "no events in the last seconds"))
    link.close()
    w = max(len(r[0]) for r in rows)
    for name, st, detail in rows:
        print(f"  {name:<{w}}  {st:<7}  {detail}")
    bad = [r for r in rows if r[1] == "FAIL"]
    print("conformant (gqp/0 required methods pass)" if not bad else f"NOT conformant: {len(bad)} required check(s) failed")
    return 1 if bad else 0


def _run_headless(a) -> int:
    """Experimental: one unattended session driven by Claude Code headless (claude -p) through this MCP server."""
    claude = shutil.which("claude")
    if not claude:
        print("claude (Claude Code) is not on PATH; use any MCP client with `gameqa serve` instead")
        return 1
    cfg = {"mcpServers": {"gameqa": {"command": sys.executable, "args": ["-m", "gameqa.cli", "serve"]}}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(cfg, f)
    from .server import PLAYBOOK
    prompt = (f"Run a full QA session. Game target: {a.target}. Spec: {Path(a.spec).resolve()}. "
              f"Runs folder: {Path(a.runs).resolve()}. {('Focus: ' + a.focus + '. ') if a.focus else ''}"
              f"Follow this playbook exactly, end with report_build and print the gate and the report path.\n\n{PLAYBOOK}")
    cmd = [claude, "-p", prompt, "--mcp-config", f.name, "--allowedTools", "mcp__gameqa"]
    if a.model:
        cmd += ["--model", a.model]
    try:
        return subprocess.call(cmd)
    finally:
        os.unlink(f.name)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="gameqa", description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the MCP server on stdio (what MCP clients launch)")
    p = sub.add_parser("demo", help="play the built-in sim game, analyze it and write a report")
    p.add_argument("--runs", default="runs")
    p = sub.add_parser("analyze", help="run the lenses on a run folder")
    p.add_argument("run"); p.add_argument("--lenses"); p.add_argument("--spec")
    p = sub.add_parser("report", help="write REPORT.md + report.html for a run")
    p.add_argument("run")
    p = sub.add_parser("gate", help="exit 0 PASS, 1 FAIL, 2 INCOMPLETE")
    p.add_argument("run")
    p = sub.add_parser("probe-check", help="check a game's GQP probe (ws://... or reverse://host:port)")
    p.add_argument("target")
    sub.add_parser("spec-template", help="print a Game Spec template")
    p = sub.add_parser("play", help="connect, record, play a route, end, analyze and report in one go")
    p.add_argument("--target", default="sim"); p.add_argument("--spec"); p.add_argument("--route", required=True)
    p.add_argument("--runs", default="runs"); p.add_argument("--name"); p.add_argument("--video", help="recording to attach"); p.add_argument("--audio", help="sound recording to attach")
    p.add_argument("--video-offset", type=float, default=0.0); p.add_argument("--max-minutes", type=float)
    p = sub.add_parser("run", help="EXPERIMENTAL: unattended session through Claude Code headless")
    p.add_argument("--target", default="sim"); p.add_argument("--spec", required=True)
    p.add_argument("--runs", default="runs"); p.add_argument("--focus", default=""); p.add_argument("--model")
    a = ap.parse_args(argv)

    if a.cmd == "serve":
        from .server import main as serve
        serve()
        return 0
    if a.cmd == "demo":
        from .demo import run
        out = run(Path(a.runs))
        r = out["report"]
        print(f"{r['verdict']}: {r['verified']} verified, {r['leads']} leads, {r['unreviewed']} items to look at")
        print(f"report: {r['report']}")
        return 0
    if a.cmd == "analyze":
        from .pipeline import analyze
        print(json.dumps(analyze(Path(a.run), a.lenses.split(",") if a.lenses else None, a.spec), indent=1))
        return 0
    if a.cmd in ("report", "gate"):
        from .report import build
        r = build(Path(a.run))
        print(r["verdict"])
        for x in r["reasons"]:
            print("  " + x)
        if a.cmd == "report":
            print(r["report"])
            return 0
        return {"PASS": 0, "FAIL": 1, "INCOMPLETE": 2}[r["verdict"]]
    if a.cmd == "probe-check":
        return _probe_check(a.target)
    if a.cmd == "spec-template":
        from .spec import TEMPLATE
        sys.stdout.write(TEMPLATE)
        return 0
    if a.cmd == "play":
        from . import route
        from .link import open_link
        from .pipeline import full
        from .session import Session
        link = open_link(a.target)
        s = Session(link, a.spec, Path(a.runs), a.name)
        print(s.record(True))
        res = route.play(s, route.load(a.route), max_minutes=a.max_minutes)
        print(json.dumps({k: v for k, v in res.items() if k != "steps"}, indent=1)[:3000])
        if a.video:
            s.attach_video(a.video)
            s._write_meta(video_offset_s=a.video_offset)
        if a.audio:
            s.attach_audio(a.audio)
        run = s.end()
        link.close()
        r = full(run)["report"]
        print(f"{r['verdict']}: {r['verified']} verified, {r['leads']} leads, {r['unreviewed']} to look at -> {r['report']}")
        return 0
    if a.cmd == "run":
        return _run_headless(a)
    return 2


if __name__ == "__main__":
    sys.exit(main())
