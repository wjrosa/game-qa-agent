"""Lantern Keep: a tiny scripted game that speaks GQP in-process, with bugs planted on purpose.

It exists so the whole pipeline (play -> record -> lenses -> report) runs in tests and demos without an engine.
Every planted bug is listed in PLANTED so a test can prove each lens catches its kind.
"""
from __future__ import annotations

import base64
import io
import math
from typing import Any

from PIL import Image, ImageDraw

from .base import Link, LinkError

DT = 0.5   # one simulation step, and one recorded frame, every half second

PLANTED = {
    "options_button_no_action": "ui",       # Options button is drawn but bound to nothing
    "credits_text_overflow": "ui",          # Credits label does not fit its box
    "tiny_footnote_font": "ui",             # 11 px legal footnote
    "prompt_typo_opne": "text",             # prompt "Opne door"
    "glossary_drift_tamsen": "text",          # "Tamsen" instead of "Tamsin" in one line
    "placeholder_coins": "text",            # "{0} coins" shipped unformatted
    "rat_hits_from_far": "balance",         # rat lands hits from 3.5 m
    "dies_in_three_hits": "balance",        # 34 damage vs 100 health
    "first_hit_too_soon": "balance",        # rat reaches the player ~2 s after the library loads
    "rat_slides_in_idle": "animation",      # rat moves at 1.2 m/s in its idle pose
    "key_first_use_does_nothing": "mechanics",
    "no_hurt_sound": "audio",               # damage events play no sound
    "library_hitch": "performance",         # p99 80 ms in the library
    "library_memory_leak": "performance",   # +2 MB per second in the library
    "drawer_exception": "stability",        # NullReferenceException when the drawer opens
    "long_black_load": "visual",            # 4 s black screen loading the library
    "magenta_tree": "visual",               # missing-shader magenta in the courtyard
}

SCENES = {
    "title": {"beat": "title", "length": 0},
    "hall": {"beat": "hall", "length": 10, "load_s": 1.0},
    "library": {"beat": "library", "length": 12, "load_s": 4.0},
    "courtyard": {"beat": "exit", "length": 8, "load_s": 1.0},
}

STRINGS = [
    {"key": "title.play", "text": "Play", "context": "title button"},
    {"key": "title.options", "text": "Options", "context": "title button"},
    {"key": "title.credits", "text": "Credits and acknowledgements", "context": "title button"},
    {"key": "title.legal", "text": "Lantern Keep is a demo game for gameqa.", "context": "title footnote"},
    {"key": "hall.welcome", "text": "Welcome to Lantern Keep, Mira.", "context": "dialogue Tamsin"},
    {"key": "hall.hint", "text": "The library is through the far door.", "context": "dialogue Tamsin"},
    {"key": "library.warn", "text": "Tamsen, careful! Something moves between the shelves.", "context": "dialogue Mira"},
    {"key": "library.drawer", "text": "Search drawer", "context": "prompt"},
    {"key": "library.door", "text": "Opne door", "context": "prompt"},
    {"key": "library.key_found", "text": "You found the library key.", "context": "toast"},
    {"key": "library.stuck", "text": "The door is stuck.", "context": "toast"},
    {"key": "hud.coins", "text": "{0} coins", "context": "hud"},
    {"key": "courtyard.end", "text": "Fresh air at last. Thanks for playing!", "context": "dialogue Tamsin"},
]
TEXT = {s["key"]: s["text"] for s in STRINGS}


class SimGame:
    def __init__(self) -> None:
        self.t = 0.0
        self.frame = 0
        self.scene = "title"
        self.loading = 0.0
        self.x = 0.0
        self.health = 100
        self.has_key = False
        self.key_tries = 0
        self.rat = {"x": 8.0, "health": 10, "alive": True, "cooldown": 0.0}
        self.dialogue: dict | None = None
        self.objectives = [{"id": "start", "text": "Start a new game", "done": False}]
        self.events: list[dict] = []
        self.mem = 410.0
        self.since_stats = 0.0
        self.coins = 0
        self.ended = False
        self.deaths = 0
        self.on_frame = None   # callable(png bytes, t)

    # ------------------------------------------------------------- events and time
    def emit(self, _event: str, **data: Any) -> None:
        self.events.append({"event": _event, "t": round(self.t, 2), "frame": self.frame, "data": data})

    def step(self, seconds: float) -> None:
        n = max(1, int(round(seconds / DT)))
        for _ in range(n):
            self._tick()

    def _tick(self) -> None:
        self.t += DT
        self.frame += 30
        self.since_stats += DT
        if self.loading > 0:
            self.loading = max(0.0, self.loading - DT)
        elif self.scene == "library":
            self._rat()
            self.mem += 2.0 * DT
        if self.since_stats >= 1.0:
            self.since_stats = 0.0
            hitch = self.scene == "library" and self.loading == 0
            self.emit("frame_stats", fps=38.0 if hitch else 60.0, frame_ms_p50=16.6 if not hitch else 24.0,
                      frame_ms_p99=80.0 if hitch else 18.0, frame_ms_max=140.0 if hitch else 22.0, mem_mb=round(self.mem, 1))
        if self.on_frame:
            self.on_frame(self.render(), self.t)

    def _rat(self) -> None:
        r = self.rat
        if not r["alive"]:
            return
        d = abs(r["x"] - self.x)
        if d > 0.8:
            r["x"] += math.copysign(min(1.2 * DT, d - 0.8), self.x - r["x"])
        r["cooldown"] = max(0.0, r["cooldown"] - DT)
        if abs(r["x"] - self.x) < 4.0 and r["cooldown"] == 0:
            r["cooldown"] = 1.5
            self.health -= 34
            self.emit("damage", target="player", amount=34, source="rat", distance=round(abs(r["x"] - self.x), 2),
                      health_after=max(0, self.health))
            if self.health <= 0:
                self.deaths += 1
                self.emit("death", target="player", cause="rat")
                self.emit("sound", name="death", bus="sfx", volume=1.0)
                self.health, self.x = 100, 0.0
                r.update(x=8.0, cooldown=0.0)

    # ------------------------------------------------------------- scenes
    def enter(self, scene: str) -> None:
        prev = self.scene
        self.scene, self.x = scene, 0.0
        self.loading = SCENES[scene].get("load_s", 0.0)
        self.emit("scene_changed", **{"from": prev, "to": scene, "load_s": self.loading})
        self.emit("beat_changed", **{"from": SCENES[prev]["beat"], "to": SCENES[scene]["beat"]})
        if scene == "hall":
            self.objectives = [{"id": "reach_library", "text": "Go to the library", "done": False}]
            self.emit("objective", **self.objectives[0])
            self.say("Tamsin", TEXT["hall.welcome"])
        elif scene == "library":
            self.objectives = [{"id": "find_key", "text": "Find the library key", "done": False},
                               {"id": "leave", "text": "Leave through the library door", "done": False}]
            for o in self.objectives:
                self.emit("objective", **o)
            self.say("Mira", TEXT["library.warn"])
        elif scene == "courtyard":
            self.say("Tamsin", TEXT["courtyard.end"])
            self.ended = True

    def say(self, speaker: str, text: str) -> None:
        self.dialogue = {"speaker": speaker, "text": text, "choices": []}
        self.emit("dialogue", speaker=speaker, text=text)
        self.emit("sound", name="voice_blip", bus="voice", volume=0.6)

    # ------------------------------------------------------------- what is on screen
    def interactables(self) -> list[dict]:
        if self.scene == "hall":
            return [{"id": "hall_door", "name": "Door", "prompt": "Enter", "x": 10.0}]
        if self.scene == "library":
            items = [{"id": "library_door", "name": "Library door", "prompt": TEXT["library.door"], "x": 12.0}]
            if not self.has_key:
                items.insert(0, {"id": "desk_drawer", "name": "Drawer", "prompt": TEXT["library.drawer"], "x": 6.0})
            if self.rat["alive"]:
                items.append({"id": "rat", "name": "Rat", "prompt": "Attack", "x": self.rat["x"]})
            return items
        return []

    def ui(self) -> dict:
        if self.scene == "title":
            return {"screen": "title", "widgets": [
                {"id": "btn_play", "type": "button", "text": "Play", "rect": [0.42, 0.50, 0.16, 0.06], "visible": True,
                 "enabled": True, "focused": True, "font_px": 22, "text_overflow": False, "has_action": True},
                {"id": "btn_options", "type": "button", "text": "Options", "rect": [0.42, 0.58, 0.16, 0.06], "visible": True,
                 "enabled": True, "focused": False, "font_px": 22, "text_overflow": False, "has_action": False},
                {"id": "btn_credits", "type": "button", "text": TEXT["title.credits"], "rect": [0.42, 0.66, 0.16, 0.06],
                 "visible": True, "enabled": True, "focused": False, "font_px": 22, "text_overflow": True, "has_action": True},
                {"id": "lbl_legal", "type": "label", "text": TEXT["title.legal"], "rect": [0.30, 0.94, 0.40, 0.03],
                 "visible": True, "enabled": True, "focused": False, "font_px": 11, "text_overflow": False, "has_action": False},
            ]}
        return {"screen": "hud", "widgets": [
            {"id": "lbl_coins", "type": "label", "text": TEXT["hud.coins"], "rect": [0.02, 0.02, 0.12, 0.04], "visible": True,
             "enabled": True, "focused": False, "font_px": 18, "text_overflow": False, "has_action": False}]}

    def state(self) -> dict:
        s: dict[str, Any] = {
            "t": round(self.t, 2), "frame": self.frame, "scene": self.scene, "beat": SCENES[self.scene]["beat"],
            "paused": False, "input_mode": "menu" if self.scene == "title" else ("loading" if self.loading else "gameplay"),
            "objectives": self.objectives, "dialogue": self.dialogue, "ui": {"screen": self.ui()["screen"], "focused": None},
            "inventory": [{"id": "key", "name": "Library key", "count": 1}] if self.has_key else [],
            "flags": {"ended": self.ended},
        }
        if self.scene != "title":
            s["player"] = {"pos": [round(self.x, 2), 0, 0], "facing": [1, 0, 0], "health": self.health, "health_max": 100,
                           "anim": "idle", "speed": 0.0, "grounded": True}
            s["interactables"] = [{**{k: v for k, v in i.items() if k != "x"}, "distance": round(abs(i["x"] - self.x), 2),
                                   "reachable": True} for i in self.interactables()]
            if self.scene == "library" and self.rat["alive"]:
                moving = abs(self.rat["x"] - self.x) > 0.8
                s["entities"] = [{"id": "rat", "kind": "enemy", "name": "Rat", "pos": [round(self.rat["x"], 2), 0, 0],
                                  "distance": round(abs(self.rat["x"] - self.x), 2), "anim": "idle",
                                  "speed": 1.2 if moving else 0.0, "visible_on_screen": True, "state": "chase",
                                  "health": self.rat["health"]}]
        return s

    def render(self) -> bytes:
        im = Image.new("RGB", (320, 180), (0, 0, 0))
        d = ImageDraw.Draw(im)
        if self.loading > 0:
            pass                                    # black while loading (the 4 s library load is a planted bug)
        elif self.scene == "title":
            im.paste((30, 34, 60), (0, 0, 320, 180))
            d.text((110, 40), "LANTERN KEEP", fill=(250, 220, 140))
            for i, w in enumerate(self.ui()["widgets"][:3]):
                d.rectangle((130, 85 + i * 22, 190, 101 + i * 22), outline=(200, 200, 200))
                d.text((134, 88 + i * 22), w["text"], fill=(255, 255, 255))
        else:
            bg = {"hall": (70, 60, 50), "library": (50, 45, 70), "courtyard": (60, 110, 70)}[self.scene]
            im.paste(bg, (0, 0, 320, 180))
            d.rectangle((0, 140, 320, 180), fill=(40, 35, 30))
            length = SCENES[self.scene]["length"]
            px = lambda x: int(20 + 280 * x / max(1, length))
            for it in self.interactables():
                if it["id"] != "rat":
                    d.rectangle((px(it["x"]) - 6, 110, px(it["x"]) + 6, 140), fill=(140, 100, 60))
            if self.scene == "library" and self.rat["alive"]:
                d.ellipse((px(self.rat["x"]) - 6, 130, px(self.rat["x"]) + 6, 140), fill=(120, 120, 120))
            if self.scene == "courtyard":
                d.rectangle((240, 60, 270, 140), fill=(255, 0, 255))      # the magenta tree
            d.rectangle((px(self.x) - 5, 112, px(self.x) + 5, 140), fill=(230, 200, 120))
            d.text((6, 6), f"HP {self.health}   " + TEXT["hud.coins"], fill=(255, 255, 255))
            if self.dialogue:
                d.rectangle((10, 150, 310, 176), fill=(0, 0, 0))
                d.text((14, 156), f"{self.dialogue['speaker']}: {self.dialogue['text']}"[:60], fill=(255, 255, 255))
        buf = io.BytesIO()
        im.save(buf, "PNG")
        return buf.getvalue()

    # ------------------------------------------------------------- actions
    def act(self, a: dict) -> dict:
        kind = a.get("kind")
        if kind == "wait":
            self.step(float(a.get("seconds", 1)))
            return {"accepted": True}
        if kind in ("press", "pointer"):
            return self._press(a)
        if self.scene == "title":
            self.emit("input", control=kind, consumed=False)
            return {"accepted": False, "reason": "title screen: press confirm or click a button"}
        if self.loading:
            self.step(self.loading)
        if kind == "move":
            self._walk_to(self.x + float(a.get("x", 0)) * 1.5 * float(a.get("seconds", 1)))
            return {"accepted": True}
        if kind == "goto":
            target = self._find(a.get("target"))
            if a.get("mode") == "teleport":
                self.x = target["x"]
                self.step(DT)
                return {"accepted": True, "shortcut": "teleport"}
            self._walk_to(target["x"])
            return {"accepted": True}
        if kind == "interact":
            # approach a target that may move (the rat), re-aiming every step like the game's own navigation would
            deaths = self.deaths
            while True:
                target = self._find(a.get("target"))
                if abs(self.x - target["x"]) <= 1.0:
                    return self._use(target["id"])
                if self.deaths != deaths:
                    return {"accepted": False, "reason": "interrupted on the way (died)"}
                self.x += math.copysign(min(1.5 * DT, abs(target["x"] - self.x)), target["x"] - self.x)
                self._tick()
        if kind == "choose":
            self.dialogue = None
            self.step(DT)
            return {"accepted": True}
        raise LinkError(f"bad_action: {kind}")

    def _press(self, a: dict) -> dict:
        control = a.get("control")
        if a.get("kind") == "pointer":
            hit = [w for w in self.ui()["widgets"] if w["type"] == "button" and
                   w["rect"][0] <= a["x"] <= w["rect"][0] + w["rect"][2] and w["rect"][1] <= a["y"] <= w["rect"][1] + w["rect"][3]]
            control = hit[0]["id"] if hit else None
        if self.scene == "title" and control in ("confirm", "btn_play"):
            self.emit("input", control=control, consumed=True)
            self.emit("sound", name="ui_click", bus="ui", volume=0.8)
            self.objectives[0]["done"] = True
            self.emit("objective", **self.objectives[0])
            self.enter("hall")
            self.step(DT)
            return {"accepted": True}
        if control == "advance" and self.dialogue:
            self.emit("input", control=control, consumed=True)
            self.dialogue = None
            self.step(DT)
            return {"accepted": True}
        self.emit("input", control=control or "pointer", consumed=False)
        self.step(DT)
        return {"accepted": False, "reason": "nothing happened"}

    def _find(self, target_id: str | None) -> dict:
        for it in self.interactables():
            if it["id"] == target_id:
                return it
        raise LinkError(f"unknown_target: {target_id!r} is not here (scene {self.scene})")

    def _walk_to(self, x: float) -> None:
        x = max(0.0, min(SCENES[self.scene]["length"], x))
        deaths = self.deaths
        while abs(self.x - x) > 1e-6:
            self.x += math.copysign(min(1.5 * DT, abs(x - self.x)), x - self.x)
            self._tick()
            if self.deaths != deaths:
                return      # died and respawned on the way: the agent must decide again

    def _use(self, target: str) -> dict:
        if target == "hall_door":
            self.objectives[0]["done"] = True
            self.emit("objective", **self.objectives[0])
            self.enter("library")
            self.step(DT)
        elif target == "desk_drawer":
            self.emit("log", level="exception", message="NullReferenceException: DrawerAnim.Play()",
                      stack="DrawerAnim.Play () at Drawer.cs:41")
            self.has_key = True
            self.emit("item", id="key", count=1, how="found")
            self.emit("sound", name="pickup", bus="sfx", volume=0.9)
            self.emit("text_shown", text=TEXT["library.key_found"], where="toast", key="library.key_found")
            self.objectives[0]["done"] = True
            self.emit("objective", **self.objectives[0])
            self.step(DT)
        elif target == "library_door":
            if not self.has_key:
                self.emit("text_shown", text="It's locked.", where="toast")
                self.step(DT)
                return {"accepted": True}
            self.key_tries += 1
            self.emit("item", id="key", count=1, how="used")
            if self.key_tries == 1:
                self.emit("text_shown", text=TEXT["library.stuck"], where="toast", key="library.stuck")
                self.step(DT * 8)
                return {"accepted": True}
            self.emit("custom", name="door_opened", door="library_door")
            self.objectives[1]["done"] = True
            self.emit("objective", **self.objectives[1])
            self.enter("courtyard")
            self.step(DT * 4)
        elif target == "rat":
            self.rat["health"] -= 5
            self.emit("damage", target="rat", amount=5, source="player", distance=round(abs(self.rat["x"] - self.x), 2),
                      health_after=max(0, self.rat["health"]))
            self.emit("sound", name="hit", bus="sfx", volume=0.9)
            if self.rat["health"] <= 0:
                self.rat["alive"] = False
                self.emit("death", target="rat", cause="player")
            self.step(DT)
        return {"accepted": True}

    def cheat(self, name: str, args: dict) -> dict:
        if name == "teleport":
            self.x = self._find(args.get("target"))["x"]
        elif name == "god":
            self.health = 10**6
        elif name == "skip_beat":
            nxt = {"title": "hall", "hall": "library", "library": "courtyard"}.get(self.scene)
            if nxt:
                self.enter(nxt)
        else:
            raise LinkError(f"unknown_cheat: {name}")
        self.step(DT)
        return {"ok": True}


class SimLink(Link):
    def __init__(self) -> None:
        self.game = SimGame()
        self.info = {"game": "Lantern Keep (gameqa sim)", "build": "sim-1", "engine": "gameqa-sim", "protocol": "gqp/0",
                     "capabilities": ["cheat", "dump_text", "dump_ui", "act:goto", "act:interact", "event:frame_stats",
                                      "frames"]}

    def __setattr__(self, name, value):
        if name == "frame_sink" and "game" in self.__dict__:
            self.game.on_frame = value
        object.__setattr__(self, name, value)

    def call(self, method: str, params: dict | None = None, timeout: float = 30.0) -> Any:
        p = params or {}
        g = self.game
        if method == "hello":
            return self.info
        if method == "state":
            return g.state()
        if method == "act":
            return g.act(p)
        if method == "cheat":
            return g.cheat(p.get("name", ""), p.get("args", {}))
        if method == "screenshot":
            return {"png_base64": base64.b64encode(g.render()).decode(), "width": 320, "height": 180}
        if method == "dump_text":
            return {"strings": [{**s, "locale": "en"} for s in STRINGS]}
        if method == "dump_ui":
            return g.ui()
        if method == "quit":
            return {"ok": True}
        raise LinkError(f"unknown_method: {method}")

    def drain_events(self) -> list[dict]:
        out, self.game.events = self.game.events, []
        return out
