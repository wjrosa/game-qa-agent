# Game QA Protocol (GQP) v0

The small contract between a running game and the QA agent. A game that speaks it gets the full agent: state as
text, semantic actions, cheats for setup, and a stream of events the lenses measure. A game that cannot speak it is
still testable through the black-box adapter (pixels + synthetic input), with far less coverage.

Why a probe at all: agents that read the game's state as text find many more bugs than agents that only look at
pixels (TITAN, 2025: state given as text, 15 bugs found against 3 by humans), and every number a balance, movement
or performance lens needs (hits to die, speed against animation state, frame time) is invisible in a video.

## Transport

- WebSocket, JSON text frames, UTF-8. The game is the server, default `ws://127.0.0.1:47800/gqp`.
- The probe only listens when the game was started with `--gqp` (or `GQP=1`), never in a release build by default.
- Requests carry an `id`; the reply echoes it. Events have no `id`.

```json
{"id": 7, "method": "state", "params": {}}
{"id": 7, "result": {...}}
{"id": 8, "error": {"code": "unknown_target", "message": "no entity 'door_3'"}}
{"event": "damage", "t": 812.4, "frame": 48744, "data": {"target": "player", "amount": 12, "source": "rat_2", "distance": 1.1}}
```

`t` is game time in seconds since the probe started (unscaled real time, not affected by time scale), `frame` is
the rendered frame number. Both appear on every event and every `state` reply so the recorder can line them up with
the video.

## Methods

| Method | Params | Result | Required |
|---|---|---|---|
| `hello` | `{client, version}` | `{game, build, engine, protocol: "gqp/0", capabilities: [...]}` | yes |
| `state` | `{radius?}` | the State object below | yes |
| `act` | an Action below | `{accepted: bool, reason?}` | yes |
| `cheat` | `{name, args}` | `{ok, detail?}` | no |
| `screenshot` | `{max_width?}` | `{png_base64, width, height}` | yes |
| `dump_text` | `{}` | `{strings: [{key, text, locale, context}]}`: every player-visible string the game ships | no |
| `dump_ui` | `{}` | `{screen, widgets: [UiWidget]}`: the widget tree on screen now | no |
| `checkpoints` | `{}` | `{items: [{id, name, beat}]}`: start points the game can load | no |
| `load` | `{checkpoint}` | `{ok}` | no |
| `quit` | `{}` | `{ok}` | no |

`capabilities` lists the optional methods and the action kinds the probe supports, e.g.
`["cheat", "dump_text", "dump_ui", "checkpoints", "act:goto", "act:interact", "event:frame_stats"]`.

### State

Everything a player could know from the screen, plus what QA needs to judge it, as plain data:

```json
{
  "t": 812.4, "frame": 48744,
  "scene": "chapter2/library", "beat": "find_the_key",
  "paused": false, "input_mode": "gameplay",
  "player": {"pos": [3.2, 0.0, -7.9], "facing": [0, 0, 1], "health": 64, "health_max": 100,
             "anim": "walk", "speed": 1.1, "grounded": true, "stats": {"stamina": 40}},
  "entities": [{"id": "rat_2", "kind": "enemy", "name": "Rat", "pos": [4.0, 0, -6.0], "distance": 2.1,
                "anim": "idle", "speed": 0.9, "visible_on_screen": true, "state": "chase", "health": 10}],
  "interactables": [{"id": "desk_drawer", "name": "Drawer", "prompt": "Open", "distance": 1.4, "reachable": true}],
  "objectives": [{"id": "find_the_key", "text": "Find the library key", "done": false}],
  "dialogue": {"speaker": "Tamsin", "text": "It's locked.", "choices": []},
  "ui": {"screen": "hud", "focused": null},
  "inventory": [{"id": "lamp", "name": "Lamp", "count": 1}],
  "flags": {"door_library_open": false}
}
```

Only `t`, `frame`, `scene` and `input_mode` are required; send what the game has. `anim` and `speed` together let
the movement lens catch sliding (moving in an idle pose) and frozen enemies, which strips of frames show badly.

### Actions

Two levels. The agent prefers semantic actions (one decision, many frames) and falls back to raw input.

| `kind` | Fields | Meaning |
|---|---|---|
| `press` | `control`, `hold_s?` | a named control from the game's input map: `"jump"`, `"confirm"`, `"pause"` |
| `move` | `x`, `y`, `seconds` | the move stick / WASD for a time |
| `look` | `x`, `y`, `seconds` | the camera stick / mouse |
| `pointer` | `x`, `y`, `button?` | click at a screen position (0..1 normalized) |
| `type` | `text` | text entry |
| `goto` | `target` or `pos`, `mode: "walk"\|"teleport"` | walk there with the game's own navigation, or teleport |
| `interact` | `target` | walk up to and use an interactable |
| `choose` | `index` | pick a dialogue or menu choice |
| `wait` | `seconds` | let the game run |
| `autoplay` | `goal`, `seconds`, `policy?` | let an in-game bot play toward a goal (combat, a puzzle) |

Every action must go through the game's real input path when it can (the real button press, the real navigation),
not call the function behind it: a menu test that called the function passed for weeks while the button did nothing.
When the probe has to shortcut, it says so in the reply (`{"accepted": true, "shortcut": "teleport"}`) and the
session marks that stretch as not walked.

### UiWidget

```json
{"id": "btn_play", "type": "button", "text": "PLAY", "rect": [0.42, 0.61, 0.16, 0.06],
 "visible": true, "enabled": true, "focused": false, "font_px": 22,
 "text_overflow": false, "has_action": true}
```

`text_overflow` (the text does not fit its box) and `has_action` (a button bound to something) are the two fields
the UI lens leans on most.

### Cheats

Names are free, these are the ones the agent knows how to use: `god` (on/off), `teleport` (`target`/`pos`),
`give` (`item`, `count`), `set_flag`, `time_scale` (`value`), `kill` (`target`), `skip_beat`, `seed` (`value`).
Cheats are for SETUP (reach the beat under test); a beat finished with cheats is reported as not played.

## Events

| `event` | `data` |
|---|---|
| `scene_changed` | `{from, to, load_s}` |
| `beat_changed` | `{from, to}`: a progression step (chapter, level, quest stage) |
| `objective` | `{id, text, done}` |
| `dialogue` | `{speaker, text, choices?}` |
| `text_shown` | `{text, where, key?}`: any other text put on screen (prompts, tooltips, toasts) |
| `sound` | `{name, bus: "sfx"\|"music"\|"voice"\|"ui", source?, volume}` |
| `music` | `{track}` |
| `damage` | `{target, amount, source, distance, health_after}` |
| `death` | `{target, cause}` |
| `item` | `{id, count, how}` |
| `input` | `{control, consumed: bool}`: `consumed: false` = the game ignored a press (dead button) |
| `log` | `{level: "warning"\|"error"\|"exception", message, stack?}` |
| `frame_stats` | `{fps, frame_ms_p50, frame_ms_p99, frame_ms_max, mem_mb, draw_calls?}` once a second |
| `anim` | `{target, clip, speed}`: animation state changes, optional |
| `custom` | `{name, ...}`: anything the game wants a lens or the report to see |

## Conformance

`gameqa probe-check ws://127.0.0.1:47800/gqp` connects, calls every method the probe claims, validates the shapes
and prints what is missing. A probe is v0-conformant when `hello`, `state`, `act` (`press`, `wait`) and `screenshot`
pass.

## Reverse mode (browser games)

A web page cannot listen on a socket, so the web probe (`probes/web/gqp-probe.js`) turns the connection around:
the AGENT listens, by default on `ws://127.0.0.1:47801/gqp-reverse`, and the page connects out to it when it was
opened with `?gqp` (or `?gqp=<ws url>`). Once connected nothing else changes: the agent sends the same requests
(`hello` first), the page answers with the same `id`/`result`/`error` frames and pushes the same events.

- The page retries every 0.5 to 5 s, so the game may be opened before the agent starts listening.
- Events raised while no agent is connected are kept (up to 2000) and sent on connect, so a log error from the
  first second of the page is not lost.
- One page per connection; an agent that wants several tabs accepts several connections.
- `screenshot` captures the game canvas only (DOM menus are not in it unless the game supplies its own capture),
  and a WebGL canvas must be created with `preserveDrawingBuffer: true`.

## Decisions taken while writing the probes

- `act` replies when the action has FINISHED, not when it starts (a `move` of 2 s replies after 2 s), and adds
  `elapsed_s`; so the agent's next `state` shows the result. A failed semantic action may add `blocked_at` (a pos).
- `pointer` coordinates are normalized to the game's view (canvas / viewport), not the desktop.
- 2D games send `pos` as `[x, y, 0]` in their own world unit, and say which unit in `hello.engine` docs or `custom`.
- `scene_changed.load_s` is `null` when the probe cannot time the load (better no number than a wrong one).
- Error codes in use: `unknown_method`, `bad_params`, `unsupported` (the game gave no hook), `unknown_target`,
  `internal`.
