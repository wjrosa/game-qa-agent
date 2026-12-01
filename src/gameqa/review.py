"""The review queue: things a reviewer must LOOK at or LISTEN to before a run passes, and the questions to ask.

Questions are narrow and describe-first on purpose. Asked only "any bugs?", vision models invent glitches on clean
frames and miss real ones (GlitchBench, CVPR 2024: describe-first raised GPT-4V from 43 % to 65 %). Each question
came from a bug a human found in a run that machines had passed; add yours with the date.
"""
from __future__ import annotations

import json
from pathlib import Path

from .models import ReviewItem

DESCRIBE_FIRST = ("First DESCRIBE the picture: who and what is visible, where the player is, what changes from frame "
                  "to frame along each row. Only then answer the questions. If the picture is too dark, small or far to "
                  "answer a question, answer 'not seen' (that asks for a closer take), never 'ok'.")

QUESTIONS = {
    "sheet": [
        "Is the player visible in every frame, or hidden by a wall, prop, UI or the camera?",
        "Does anything move without animating (sliding in an idle pose), pop in, vanish, or jitter between frames?",
        "Is anything floating, sunk into the floor, clipping through walls, doubled, or drawn at a wrong scale?",
        "Is any placeholder showing: grey boxes, spheres, missing textures, magenta, debug text?",
        "Does the camera show what matters, or does a foreground object or bad angle cover it?",
        "Do lighting, colour and style match the rest of the game (no stray look from another asset pack)?",
        "Is every effect (hit, pickup, magic, dust) readable and placed on its cause?",
        # Bernadette pilot, 1 Dec 2026: fresh reviewers passed these as "ok" until asked by name
        "Read out every prompt and label on screen: are two printed on top of each other, cut off, or hidden by a prop?",
        "Is any surface see-through that should be solid, or a half-faded wall/sheet lying over the floor or the player?",
        "Is part of the frame black void, or two different rooms shown at once (a seam across the picture)?",
        "Is the companion (or anyone who should be with the player) on screen? Who attacks, and is the attacker visible?",
    ],
    "screen": [
        "Is every text fully inside its box, readable at this size, and in the right language?",
        "Is anything misaligned, overlapping, cut off or off-screen?",
        "Is it clear which item is focused/selected, and what the main action is?",
        "Is the style (fonts, colours, icons) consistent with the other screens?",
        "Would a first-time player know what to do on this screen?",
    ],
    "clip": [
        "Listen: is anything too loud, too quiet, clipped, or a constant hiss/hum?",
        "Is there a sound for every action on screen (hits, steps, UI clicks, pickups)?",
        "Does the music fit the mood of this moment and loop without a seam?",
    ],
    "transcript": [
        "Does any line contradict what happened earlier or a fact in the spec?",
        "Does each character keep their voice (the spec's notes), and are names spelled the same everywhere?",
        "Does any prompt or line promise something the game does not do (a mark that is not there, a verb that does nothing)?",
        "Is the tone right for the audience and the moment? Any line that reads as machine-written, stiff or repetitive?",
    ],
}


def path(run: Path) -> Path:
    return run / "review.json"


def load(run: Path) -> list[ReviewItem]:
    p = path(run)
    return [ReviewItem.model_validate(x) for x in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else []


def save(run: Path, items: list[ReviewItem]) -> None:
    path(run).write_text(json.dumps([i.model_dump() for i in items], indent=1, ensure_ascii=False), encoding="utf-8")


def merge(run: Path, new: list[ReviewItem]) -> list[ReviewItem]:
    """Keep verdicts already given when analysis is re-run on the same run."""
    old = {i.id: i for i in load(run)}
    out = []
    for i in new:
        if i.id in old and old[i.id].verdict:
            i.verdict, i.note = old[i.id].verdict, old[i.id].note
        out.append(i)
    save(run, out)
    return out


def mark(run: Path, item_id: str, verdict: str, note: str) -> ReviewItem:
    if verdict not in ("ok", "bug", "not_seen"):
        raise ValueError("verdict must be ok, bug or not_seen")
    if len(note.strip()) < 12:
        raise ValueError("say what you saw in a sentence: the note is the proof the item was looked at")
    items = load(run)
    for i in items:
        if i.id == item_id:
            i.verdict, i.note = verdict, note.strip()
            save(run, items)
            return i
    raise KeyError(item_id)
