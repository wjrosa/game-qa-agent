"""A scripted playthrough of the sim game: what an agent does through the MCP tools, as plain code.
Used by `gameqa demo` and the end-to-end test. A real session lets the model choose each step."""
from __future__ import annotations

from pathlib import Path

from .link.sim import SimLink
from .pipeline import full
from .session import Session

EXAMPLE_SPEC = Path(__file__).parent / "playbooks" / "lantern_keep.yaml"


def play(runs_root: Path | None = None, name: str | None = None) -> Session:
    s = Session(SimLink(), str(EXAMPLE_SPEC), runs_root=runs_root, name=name)
    s.record(True)
    s.act({"kind": "press", "control": "options"})           # a curious player tries every button
    s.act({"kind": "pointer", "x": 0.50, "y": 0.53})           # Play
    s.act({"kind": "press", "control": "advance"})
    s.act({"kind": "interact", "target": "hall_door"})
    s.act({"kind": "wait", "seconds": 4})                      # the library load
    # a naive player first: go for the drawer, then the door, ignoring the rat
    s.act({"kind": "interact", "target": "desk_drawer"})
    s.act({"kind": "interact", "target": "library_door"})
    s.note("The rat hits me before I can even see it, and from far away. Died on the way to the door.")
    # then a policy, the way an agent plays: deal with the threat, then the objective
    tries = 0
    for _ in range(20):
        st = s.last_state
        if st.get("scene") == "courtyard":
            break
        ids = {i["id"] for i in st.get("interactables") or []}
        if "rat" in ids:
            s.act({"kind": "interact", "target": "rat"})
        elif "desk_drawer" in ids:
            s.act({"kind": "interact", "target": "desk_drawer"})
        else:
            tries += 1
            s.act({"kind": "interact", "target": "library_door"})
            if tries == 1:
                s.note("Used the key and the door said it was stuck; had to try again. Felt like a bug, not a puzzle.")
    s.act({"kind": "wait", "seconds": 3})
    s.end()
    return s


def run(runs_root: Path | None = None) -> dict:
    s = play(runs_root)
    out = full(s.dir)
    out["run"] = str(s.dir)
    return out
