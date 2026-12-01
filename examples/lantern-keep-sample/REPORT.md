# QA report: Lantern Keep

Build `sim-1` (gameqa-sim), session `20261201-170244`. **Gate: FAIL**

Why:
- F007 major: rat moves in its 'idle' pose (sliding)
- F004 major: Player dies in 3 hits in library
- F002 major: Rule broken: Using the library key on the library door opens it
- F010 major: Memory grows 109 MB/min in library
- F008 major: FPS under 45 in library
- F001 major: Exception: NullReferenceException: DrawerAnim.Play()
- F018 major: Unfilled placeholder or raw key: "{0} coins"
- F013 major: Button 'Options' on title does nothing

## Coverage

| Beat | How it was covered | Shortcuts used |
|---|---|---|
| title | played | - |
| hall | played | - |
| library | played | - |
| exit | played | - |

`played` = real input and navigation; `assisted` = cheats or teleports were used, so this beat is NOT proven to work for players; `skipped` / `not_reached` = not tested.

### Not looked at or heard

- audio/SFX/music: no recording with sound was attached, so nothing was heard or measured (only sound EVENTS from the probe were checked)

## Summary

| Area | blocker | major | minor | polish |
|---|---|---|---|---|
| accessibility |  |  | 1 |  |
| animation |  | 1 |  |  |
| balance |  | 1 |  |  |
| challenge |  |  | 1 |  |
| consistency |  |  | 1 |  |
| mechanics |  | 2 |  |  |
| performance |  | 2 | 2 |  |
| sfx |  |  | 1 |  |
| stability |  | 1 |  |  |
| text |  | 1 | 1 |  |
| ui |  | 1 | 1 |  |
| ux |  |  | 1 |  |
| visual |  | 1 | 1 |  |

14 verified, 6 leads (not yet confirmed), 0 rejected as false alarms.

## Findings

### F007 [major] rat moves in its 'idle' pose (sliding)

*animation* · verified · detector · library / library / 0:08

- **Expected:** a moving character plays a walk/run animation
- **Actual:** speed 1.2 m/s with animation 'idle'
- Checked: state sample from the probe
- **Proposed fix:** Drive the animator's speed parameter from the real velocity, or check the locomotion state transition.

### F004 [major] Player dies in 3 hits in library

*balance* · verified · detector · library

- **Expected:** at least 4 hits to die
- **Actual:** died after 3 hits
- Checked: counted from damage and death events
- **Proposed fix:** Lower enemy damage, raise player health, or add healing/invulnerability frames before this beat.

### F002 [major] Rule broken: Using the library key on the library door opens it

*mechanics* · verified · detector · library / library / 0:25

- **Expected:** {'event': 'custom', 'name': 'door_opened'} within 3 s of {'event': 'item', 'id': 'key', 'how': 'used'}
- **Actual:** at 0:25 the cause happened and the effect did not follow
- Evidence: cause event: {'type': 'event', 'wall': 0.345, 'event': 'item', 't': 25.0, 'frame': 1500, 'data': {'id': 'key', 'count': 1, 'how': 'used'}}
- Checked: measured on the event stream
- **Proposed fix:** Trace the handler that should produce custom {'name': 'door_opened'} after the cause.

### F010 [major] Memory grows 109 MB/min in library

*performance* · verified · detector · library / library / 0:08

- **Expected:** <= 20 MB/min while playing
- **Actual:** 410 -> 443 MB in 20 s
- Checked: linear fit of frame_stats.mem_mb
- **Proposed fix:** Take two memory snapshots a minute apart in this scene and diff them (leaked objects, textures or pooled items never returned).

### F008 [major] FPS under 45 in library

*performance* · verified · detector · library / library / 0:12

- **Expected:** >= 45 fps
- **Actual:** 38 fps for 17 s
- Checked: frame_stats
- **Proposed fix:** Profile this scene (draw calls, scripts per frame, physics).

### F001 [major] Exception: NullReferenceException: DrawerAnim.Play()

*stability* · verified · detector · library / library / 0:15

- **Expected:** no errors or exceptions during normal play
- **Actual:** logged 1 time(s), first at 0:15
- Evidence: stack: DrawerAnim.Play () at Drawer.cs:41
- Checked: logged by the game itself
- **Proposed fix:** Fix the code at the top of the stack; an exception during play often leaves an animation, a sound or a state change undone even when the game seems to continue.

### F018 [major] Unfilled placeholder or raw key: "{0} coins"

*text* · verified · detector

- **Expected:** players see finished text
- **Actual:** a format token or string key reaches the screen
- Evidence: hud: "{0} coins"
- Evidence: key hud.coins
- Checked: pattern match
- **Proposed fix:** Format the string before display (pass the value) or add the missing translation.

### F013 [major] Button 'Options' on title does nothing

*ui* · verified · detector · title / title / 0:00

- **Expected:** every visible button does something
- **Actual:** the button is bound to no action
- Evidence: ui/title.json: btn_options
- Checked: has_action=false in the widget dump
- **Proposed fix:** Bind 'btn_options' to its handler, or hide/disable it until the feature exists.

### F015 [minor] 11 px text on title: 'Lantern Keep is a demo game for gameqa.'

*accessibility* · verified · detector · title / title / 0:00

- **Expected:** text at least 14 px
- **Actual:** 11 px
- Evidence: ui/title.json: lbl_legal
- Checked: font_px in the widget dump
- **Proposed fix:** Raise the font to 14 px or more (TV/handheld players read from further away).

### F005 [minor] Hit 2.0 s after arriving in library

*challenge* · verified · detector · library / library / 0:13

- **Expected:** at least 4 s to see the room before the first hit
- **Actual:** rat hit 2.0 s after the load
- Checked: measured
- **Proposed fix:** Move the enemy's spawn or delay its aggro until the player has seen it.

### F011 [minor] Loading library takes 4 s

*performance* · verified · detector · library / library / 0:07

- **Expected:** <= 3 s
- **Actual:** 4.0 s
- **Proposed fix:** Stream or preload the scene.

### F009 [minor] Frame-time spikes in library

*performance* · verified · detector · library / library / 0:12

- **Expected:** p99 frame time <= 33 ms
- **Actual:** p99 up to 80 ms, max 140 ms, over 17 s
- Checked: frame_stats
- **Proposed fix:** Look for per-frame allocations (GC), synchronous loading or a spike-y script in this scene.

### F012 [minor] No 'hurt' sound on damage

*sfx* · verified · detector · library / library / 0:13

- **Expected:** a 'hurt' sound within 1 s of every damage
- **Actual:** 5 of 5 damage events had none
- Checked: sound events from the probe
- **Proposed fix:** Hook the damage handler to play 'hurt' (and check the mixer bus is not muted).

### F014 [minor] Text does not fit: 'Credits and acknowledgements' on title

*ui* · verified · detector · title / title / 0:00

- **Expected:** text fits its box in every locale
- **Actual:** the text overflows its box
- Evidence: ui/title.json: btn_credits
- Checked: text_overflow=true in the widget dump
- **Proposed fix:** Shorten the string, widen the box, or enable auto-size/wrap (check the longest locale).

## Leads (to verify: a second look, a closer take or a reproduction)

### F006 [major] rat hits the player from 4.0 m

*mechanics* · lead · detector · library / library / 0:13

- **Expected:** melee hits land within 1.5 m (unless rat is ranged)
- **Actual:** 2 hit(s) at up to 4.0 m
- **Proposed fix:** Check rat's attack range against its reach and animation; feels like being hit by nothing.

### F020 [major] Magenta on screen (missing shader or placeholder)

*visual* · lead · detector · exit / courtyard / 0:30

- **Expected:** no missing-material colour
- **Actual:** 4.2 % of the frame is pure magenta
- Evidence: frames/f_000060_000030.00.png
- **Proposed fix:** Find the object with the missing material/shader in this scene (often a shader not in the build).

### F016 [minor] 'Tamsen' looks like a misspelling of 'Tamsin'

*consistency* · lead · detector

- **Expected:** glossary spelling 'Tamsin'
- **Actual:** 'Tamsen' in "Tamsen, careful! Something moves between the shelves."
- Evidence: dialogue Mira: "Tamsen, careful! Something moves between the shelves."
- Evidence: key library.warn
- **Proposed fix:** Replace 'Tamsen' with 'Tamsin'.

### F017 [minor] Spelling: 'Opne' (did you mean one, open, ope?)

*text* · lead · detector

- **Actual:** 'Opne' in "Opne door"
- Evidence: prompt: "Opne door"
- Evidence: key library.door
- **Proposed fix:** Correct the word, or add it to text.dictionary in the spec if it is intended.

### F003 [minor] Input 'options' did nothing in title (1x)

*ux* · lead · detector · title / title / 0:00

- **Expected:** every press a player is invited to make has a visible response
- **Actual:** the game reported the press as not consumed 1 time(s)
- **Proposed fix:** Either respond (sound, animation, message) or stop inviting the press here.

### F019 [minor] Black screen for 4 s

*visual* · lead · detector · library / library / 0:08

- **Expected:** black only for short fades
- **Actual:** the whole frame is black
- Evidence: frames/f_000016_000008.00.png
- **Proposed fix:** If it is a load, show a loading screen or shorten it; if not, find what stops rendering.

## Review queue

| Item | What | Verdict | What the reviewer saw |
|---|---|---|---|
| s001 | [hall strips](sheets/s001.jpg) | **not looked at** |  |
| s002 | [library strips](sheets/s002.jpg) | **not looked at** |  |
| s003 | [exit strips](sheets/s003.jpg) | **not looked at** |  |
| ui-hud | [UI screen: hud](shots/000001.00_ui-hud.png) | **not looked at** |  |
| ui-title | [UI screen: title](shots/000000.00_ui-title.png) | **not looked at** |  |
| script | [Script as played (5 lines)](transcript.md) | **not looked at** |  |

## Playtester notes

- 0:16 library: The rat hits me before I can even see it, and from far away. Died on the way to the door.
- 0:29 library: Used the key and the door said it was stuck; had to try again. Felt like a bug, not a puzzle.

## Compared with the previous run

First run of this game.
