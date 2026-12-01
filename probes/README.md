# Probes

A probe is the small piece of code inside the game that speaks the [Game QA Protocol](../docs/PROTOCOL.md): it
gives the agent the game's state as text, takes actions through the game's real input path, runs setup cheats,
pushes events (damage, dialogue, sounds, logs, frame times) and takes screenshots. Every probe starts only when the
game is launched for QA (`--gqp`, `GQP=1`, or `?gqp` in a page URL), so it can stay in shipped builds, inert.

| Probe | Path | Transport | Status |
|---|---|---|---|
| Web (HTML5: Construct, Phaser, PixiJS, canvas) | [`web/gqp-probe.js`](web/gqp-probe.js) | reverse: the page connects to `ws://127.0.0.1:47801/gqp-reverse` | **tested**: full demo playthrough in headless Chrome (2026-12-01) |
| Unity 2021.3+ | [`unity/`](unity) (UPM package `com.gameqa.probe`) | `ws://127.0.0.1:47800/gqp` | **tested** in a real build (Bernadette and the Demon Circus, Unity 6000.4, Mono, 1 Dec 2026): hello, state, dumps, screenshots, events, pad input, New Game from the title |
| Godot 4 | [`godot/addons/gameqa_probe/`](godot/addons/gameqa_probe) | `ws://127.0.0.1:47800/gqp` | **DRAFT**: never parsed or run by Godot |

Do not trust a DRAFT probe until `gameqa probe-check` passes against a real game build.

## Web

```html
<script type="module">
  import { startProbe } from "./gqp-probe.js";
  const probe = startProbe({
    canvas: document.querySelector("canvas"), game: "My Game", build: "1.0.3", engine: "phaser",
    controls: { left: "ArrowLeft", right: "ArrowRight", up: "ArrowUp", down: "ArrowDown", jump: " ", interact: "e" },
    hooks: {
      getState: () => ({ scene: "level1", player: { pos: [x, y, 0], health: hp } /* ... */ }),
      act: async (action, input) => undefined,   // goto/interact/choose; undefined = let the probe press keys
      cheat: (name, args) => ({ ok: false }),
      dumpText: () => [], dumpUi: () => ({ screen: "hud", widgets: [] }),
    },
  });
  probe.emit("damage", { target: "player", amount: 10, source: "bat", distance: 1.1, health_after: 90 });
</script>
```

Open the game with `?gqp` (or `?gqp=ws://host:port/path`). Raw `press`/`move`/`type` dispatch `KeyboardEvent`s on
`window` (pass `keyTarget` for another element) and `pointer` dispatches pointer + mouse events at the canvas
position, so a key or button the game does not handle stays visibly dead. WebGL games need
`preserveDrawingBuffer: true` for `screenshot`, and games with HTML menus should pass `hooks.screenshot`, since the
canvas capture does not include DOM overlays. Serve the page over http (ES modules do not load from `file://`)
with `.js` as `text/javascript`.

### Demo game (`web/demo/index.html`)

"Three Rooms": a square walks through three rooms, picks up a key, opens a locked door and reaches the exit past a
slime. It is the end-to-end target for the agent and ships with **deliberate bugs** a good QA run must report:

| # | Bug | Lens that should catch it |
|---|---|---|
| 1 | The door prompt says "Opne door" | text (spelling) |
| 2 | The "Options" button does nothing (`input` event with `consumed: false`) | UI / UX |
| 3 | Opening the door logs `missing sprite: door_open.png` | stability (log) |
| 4 | The slime hurts the player from 70 px (1.75 m) while their bodies touch at 28 px | mechanics / balance (hurt from afar) |
| 5 | Getting hurt plays no sound (pickup and door do) | audio (missing SFX) |
| 6 | The slime moves while its `anim` stays `idle` | animation (sliding) |

Run it: `python -m http.server -d probes 8000`, start an agent listening on 47801, open
`http://127.0.0.1:8000/web/demo/index.html?gqp`. Checkpoints `room1`, `room2`, `room3`; cheats `god`, `teleport`,
`give`, `set_flag`, `time_scale`, `kill`, `skip_beat`.

## Unity

1. Add the package: Package Manager, "Add package from disk", `probes/unity/package.json` (or copy `unity/` into
   `Packages/com.gameqa.probe`).
2. Subclass `GameQA.GameQAHooks`, override what the game can answer (`FillState`, `Act`, `Cheat`, `DumpText`,
   `DumpUi`, `Checkpoints`, `Load`, `ActionKinds`) and call `GameQAProbe.SetHooks(new MyHooks())` at startup.
3. From game code: `GameQAProbe.Emit("damage", new Dictionary<string, object> { ... })` and
   `GameQAProbe.ReportInput("jump", consumed)` where the game handles input.
4. Run the player with `-gqp` (port: `-gqp-port 47800`). Without hooks the agent still gets scenes, frame stats,
   logs and screenshots.

`Act` must drive the real input path: with the Input System, queue device state
(`InputSystem.QueueStateEvent`) rather than calling the method behind a button. Settled on the first real build: Unity's Mono `HttpListener` never upgrades to WebSocket, so the probe runs its own
small RFC 6455 server on a `TcpListener` (loopback only). `-batchmode -nographics` cannot take screenshots (no frame
ends). Games whose keyboard goes through the old Input Manager cannot be driven by virtual keys: drive a virtual
`Gamepad` through the Input System instead (the Bernadette hooks do). `-gqp-audio <file.wav>` records the final mix
from inside the engine (`GqpAudioTap`), so a muted run can still be measured.

## Godot

1. Copy `godot/addons/gameqa_probe` into the project's `addons/` and enable the plugin (it registers the
   `GameQAProbe` autoload).
2. Give it a hooks object: `GameQAProbe.hooks = self` from any node with some of `get_state(radius)`, `act(action)`,
   `action_kinds()`, `cheat(name, args)`, `dump_text()`, `dump_ui()`, `checkpoints()`, `load_checkpoint(id)`.
3. Set `GameQAProbe.move_actions` to the game's InputMap names; push events with `GameQAProbe.emit_event(...)` and
   `GameQAProbe.report_input(...)`.
4. Run with `godot --path . -- --gqp` (port `--gqp-port=47800`). Log events need Godot 4.5+ (the `Logger` class).

Raw actions use `Input.parse_input_event` (`InputEventAction`, mouse and key events), the same path a device
feeds.
