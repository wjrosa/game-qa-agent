import json
import threading
from pathlib import Path

import pytest

from gameqa import demo, findings, report, review
from gameqa.link import open_link
from gameqa.link.sim import PLANTED, SimLink
from gameqa.pipeline import analyze, full
from gameqa.probe_server import serve
from gameqa.session import Session

# which finding title shows each planted bug was caught
CAUGHT_BY = {
    "options_button_no_action": "Button 'Options'",
    "credits_text_overflow": "Text does not fit",
    "tiny_footnote_font": "11 px text",
    "prompt_typo_opne": "Spelling (en): 'Opne'",
    "glossary_drift_tamsen": "'Tamsen' looks like a misspelling of 'Tamsin'",
    "placeholder_coins": "{0} coins",
    "rat_hits_from_far": "hits the player from",
    "dies_in_three_hits": "dies in 3 hits",
    "first_hit_too_soon": "after arriving in library",
    "rat_slides_in_idle": "(sliding)",
    "key_first_use_does_nothing": "Rule broken",
    "no_hurt_sound": "No 'hurt' sound",
    "library_hitch": "Frame-time spikes",
    "library_memory_leak": "Memory grows",
    "drawer_exception": "NullReferenceException",
    "long_black_load": "Black screen",
    "magenta_tree": "Magenta",
}


@pytest.fixture(scope="module")
def run(tmp_path_factory) -> Path:
    s = demo.play(tmp_path_factory.mktemp("runs"), name="r1")
    full(s.dir)
    return s.dir


def test_every_planted_bug_is_caught(run):
    titles = [f.title for f in findings.load(run)]
    assert set(CAUGHT_BY) == set(PLANTED)
    missed = [bug for bug, needle in CAUGHT_BY.items() if not any(needle.lower() in t.lower() for t in titles)]
    assert not missed, f"missed: {missed}\nfound: {titles}"


def test_full_route_was_played_without_shortcuts(run):
    cov = json.loads((run / "session.json").read_text(encoding="utf-8"))["coverage"]
    assert {k: v["mark"] for k, v in cov.items()} == {"title": "played", "hall": "played", "library": "played", "exit": "played"}


def test_review_queue_has_strips_screens_and_script(run):
    kinds = {r.kind for r in review.load(run)}
    assert {"sheet", "screen", "transcript"} <= kinds
    assert all((run / r.file).exists() for r in review.load(run))


def test_gate_fails_then_passes_when_everything_is_decided(run):
    assert report.gate(run)[0] == "FAIL"
    for f in findings.load(run):
        findings.update(run, f.id, status="wontfix" if f.status == "verified" else "rejected",
                        note="accepted for the test of the gate")
    assert report.gate(run)[0] == "INCOMPLETE"          # sheets nobody looked at keep it from passing
    for r in review.load(run):
        review.mark(run, r.id, "ok", "described the frames: player visible, nothing odd")
    assert report.gate(run)[0] == "PASS"


def test_verdicts_survive_reanalysis(run):
    before = {f.fingerprint(): f.status for f in findings.load(run)}
    analyze(run)
    after = {f.fingerprint(): f.status for f in findings.load(run)}
    assert before == after


def test_mark_requires_a_sentence(run):
    with pytest.raises(ValueError):
        review.mark(run, review.load(run)[0].id, "ok", "fine")


def test_second_run_compares_with_first(tmp_path):
    s1 = demo.play(tmp_path, name="a")
    full(s1.dir)
    s2 = demo.play(tmp_path, name="b")
    full(s2.dir)
    cmp = findings.compare(s2.dir)
    assert not cmp["new"] and not cmp["fixed"] and cmp["still_open"]


def test_teleport_marks_beat_assisted(tmp_path):
    s = Session(SimLink(), str(demo.EXAMPLE_SPEC), runs_root=tmp_path, name="tp")
    s.act({"kind": "press", "control": "confirm"})
    s.act({"kind": "goto", "target": "hall_door", "mode": "teleport"})
    assert s.coverage["hall"].mark == "assisted"
    s.cheat("skip_beat")
    s.cheat("skip_beat")
    assert s.coverage["library"].mark == "skipped"


def test_probe_link_over_websocket():
    game, ready, stop = SimLink(), threading.Event(), threading.Event()
    t = threading.Thread(target=serve, args=(game,), kwargs={"port": 47899, "ready": ready, "stop": stop}, daemon=True)
    t.start()
    assert ready.wait(5)
    link = open_link("ws://127.0.0.1:47899/gqp")
    try:
        assert link.info["protocol"] == "gqp/0"
        assert link.state()["scene"] == "title"
        assert link.act({"kind": "press", "control": "confirm"})["accepted"]
        assert link.screenshot()[:8] == b"\x89PNG\r\n\x1a\n"
        with pytest.raises(Exception, match="unknown_target"):
            link.act({"kind": "interact", "target": "nope"})
        import time
        time.sleep(0.3)
        assert any(e["event"] == "scene_changed" for e in link.drain_events())
    finally:
        link.close()
        stop.set()


def test_route_plays_the_sim_and_flags_a_missed_expectation(tmp_path):
    from gameqa import route
    r = {"name": "sim", "steps": [
        {"beat": "title"}, {"do": [{"kind": "press", "control": "confirm"}]},
        {"until": {"input_mode": "gameplay"}, "timeout": 10},
        {"beat": "hall"}, {"do": [{"kind": "interact", "target": "hall_door"}]}, {"wait": 4},
        {"beat": "library"}, {"do": [{"kind": "interact", "target": "rat"}, {"kind": "interact", "target": "rat"}]},
        {"do": [{"kind": "interact", "target": "desk_drawer"}]},
        {"expect": {"items": ["key"]}},
        {"expect": {"flags": ["never_set"]}},
        {"shot": "library"}]}
    s = Session(SimLink(), str(demo.EXAMPLE_SPEC), runs_root=tmp_path, name="route")
    res = route.play(s, r, log=lambda *_: None)
    assert [f["missing"] for f in res["failed"]] == [["flag never_set"]]
    s.end()
    analyze(s.dir)
    titles = [f.title for f in findings.load(s.dir)]
    assert any("never_set" in t for t in titles), titles
