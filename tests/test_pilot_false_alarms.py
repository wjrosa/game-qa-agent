"""False alarms the Bernadette pilot (1 Dec 2026) raised as verified majors: each must stay quiet now."""
import json

from gameqa.lenses import analyze

SPEC = """game: Pilot
text:
  locales: [pt-BR, en]
  forbidden: [TODO, lorem]
"""


def _run(tmp_path, states, dump):
    (tmp_path / "spec.yaml").write_text(SPEC, encoding="utf-8")
    (tmp_path / "session.json").write_text(json.dumps({"game": "Pilot", "spec": str(tmp_path / "spec.yaml"),
                                                       "video": "v.mp4"}), encoding="utf-8")
    rows = [{"type": "state", "state": s} for s in states]
    (tmp_path / "timeline.jsonl").write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
    (tmp_path / "text_dump.json").write_text(json.dumps(dump), encoding="utf-8")
    return analyze(tmp_path, ["text", "animation", "performance"])


def test_pilot_false_alarms_stay_quiet(tmp_path):
    fireball = {"id": "Fireball-0", "kind": "object", "speed": 7, "anim": None}
    sliding = {"id": "Equiliscala", "kind": "enemy", "speed": 5.3, "anim": "Goalkeeper Idle"}
    states = [{"t": t, "scene": "Main", "language": "pt-BR", "entities": [fireball, sliding]} for t in (1, 2, 3)]
    dump = [{"key": "a", "text": "por todo o corredor", "locale": "pt-BR"},          # Portuguese "all", not a marker
            {"key": "b", "text": "TODO write this", "locale": "en"},               # a real marker
            {"key": "c", "text": "Press {0} to open the map.", "locale": "en"},   # a template in the string table
            {"key": "d", "text": "v0.9.0", "locale": "en"},
            {"key": "e", "text": "So much blood, looks like that day again", "locale": "pt-BR"},   # English in pt-BR
            {"key": "f", "text": "Mestre de Cerimônias, igualzinho pra ela", "locale": "pt-BR"}]  # pt-BR, NFD
    ctx = _run(tmp_path, states, dump)
    titles = [f.title for f in ctx.findings]
    assert not any("'TODO'" in t and "todo o" in t for t in titles), titles
    assert any("'TODO'" in t and "TODO write" in t for t in titles), titles
    assert not any("Unfilled placeholder" in t for t in titles), titles
    assert not any("Fireball-0" in t for t in titles), titles                    # no pose name: unknown, not idle
    assert any("Equiliscala" in t and "sliding" in t for t in titles), titles    # an idle clip while moving: real
    assert any("no readable pose" in x for x in ctx.not_covered)
    assert any(t.startswith("Untranslated (en in a pt run)") for t in titles), titles
    assert not any(w in t for t in titles for w in ("'much'", "Cerim", "igualzinho", "'pra'")), titles
