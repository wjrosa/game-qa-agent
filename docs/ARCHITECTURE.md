# Architecture

## The shape, in one paragraph

game-qa-agent is an **MCP server** that gives any AI agent (Claude Code, Claude Desktop, any MCP client, or the
headless `gameqa run`) the eyes, hands, memory and standards of a QA team for ONE game. The game connects through a
small in-game **probe** (state as text, semantic actions, events), or through pixels and synthetic input when it has
no probe. A **Game Spec** says how the game should work. A **session** plays the game from the first screen to the
credits, recording video, audio and a timeline of everything that happened. **Lenses** (visual, audio, mechanics,
balance, UX, UI, text, narrative, performance, ...) turn the recording into candidate findings, each **verified**
before it counts. The **report** groups the findings by area, proposes a fix for each, and always says what was not
looked at.

```
            any MCP client (the brain)                       gameqa run (headless: claude -p + playbook)
                       |                                                 |
                       +--------------------- MCP ------------------------+
                                             |
  +------------------------------------- gameqa ---------------------------------------------+
  |  game link          session            spec              lenses            report         |
  |  probe (GQP/ws)     route + coverage   how it SHOULD be  detectors (code)  findings       |
  |  web reverse        recorder           budgets, glossary review packets    dedupe, fixes  |
  |  desktop (pixels)   timeline.jsonl     progression graph verifier          gate, regress. |
  +-------------------------------------------------------------------------------------------+
                                             |
                        the game (+ probe: Unity / Godot / Web / your engine)
```

### Why an MCP server and not a monolithic bot

- **The brain changes every few months; the eyes and hands do not.** Keeping the model outside means the tool gets
  better when models do, and users pick their own (and pay for their own) model.
- **Interactive and unattended are the same tools.** A developer can sit in Claude Code and say "play chapter 2 and
  look at the UI"; CI can run `gameqa run --spec game.yaml` overnight with the same tools and playbook.
- **It composes.** A studio already running engine MCP servers (Unity MCP, Godot MCP, construct2-mcp) or a tracker
  MCP (Trello, Jira, Discord) can let the same agent open the source behind a finding and file the card.

### Why a probe and not only pixels

Pixels alone cannot tell you hits-to-die, whether a button has an action, which string overflowed its box, whether a
monster slides in its idle pose, or where 40 ms frames came from. Research agrees: vision models find about three in
four obvious visual glitches, miss subtle clipping and poses, and invent glitches on clean frames when asked only
"any bug?" (VideoGameQA-Bench, NeurIPS 2025; GlitchBench, CVPR 2024). So: measure what can be measured through the
probe, and use vision for what only eyes can judge (look, readability, mood, animation quality), with narrow
questions, describe-first, and every hit re-checked.

## Components

### 1. Game link (`gameqa.link`)

| Adapter | How it connects | What you get |
|---|---|---|
| `probe` | WebSocket to the probe inside the game (see `PROTOCOL.md`) | full state, semantic actions, events, cheats |
| `web` | the browser game's probe connects out to us (reverse mode) | same as probe, for HTML5 games |
| `sim` | an in-process scripted game | for tests and demos of the pipeline |
| `desktop` | window capture + OS input (planned) | pixels and raw input only: the fallback |

### 2. Session (`gameqa.session`)

A session is one run of the game against one spec. On disk:

```
runs/<game>/<session-id>/
  session.json        spec hash, build, adapter, start/end, route, coverage
  timeline.jsonl      every action, state sample and event, with t / frame / wall time
  video.mp4           the recording (game recorder or ffmpeg capture), when recorded
  shots/              screenshots taken by actions and per UI screen
  frames/, sheets/    extracted frames and strips for review
  findings.json       candidates and verified findings
  REPORT.md, report.html
```

Coverage is first-class: every beat of the progression graph is `played` (real input, real navigation),
`assisted` (cheats or teleports used), `skipped` or `not reached`. The report leads with it. A playthrough that
teleported through chapter 3 is not evidence that chapter 3 works, and the report says so.

**How a full run stays affordable.** The model decides at the level of beats and intentions ("go to the library,
search the desk"), not frames. The probe's `goto` / `interact` / `autoplay` turn one decision into seconds of real
play. Checkpoints let a run resume after a crash and let a lens re-check a finding without replaying the game.

### 3. Game Spec (`gameqa.spec`, `game.yaml`)

The oracle: what "fitting correctly" means for THIS game. Nobody writes it from scratch: `spec_draft` produces a
first version from what exists (design docs, the store page, data tables, the source, an exploratory run), and a
human corrects it. Every section is optional; a lens with no spec section falls back to genre-generic rules and says
so in the report.

| Section | Feeds |
|---|---|
| `identity`: genre, audience, tone, platforms, session length | fun, narrative, UX lenses |
| `progression`: chapters -> beats, objectives, expected minutes, what unlocks what | route, coverage, softlock lens |
| `mechanics`: verbs, rules, expected outcomes ("a locked door needs a key") | mechanics lens |
| `balance`: hits to die, time to first hit, deaths per beat, economy curves | balance lens |
| `visual`: style notes, golden screenshots, forbidden looks | visual lens |
| `audio`: loudness target, music per area, sounds per event | audio lens |
| `ui_ux`: min font, max clicks to play, every button must do something | UI/UX lenses |
| `text`: locales, glossary (names, terms), style guide, extra dictionary | text lens |
| `narrative`: characters, facts that must stay true, tone per chapter | narrative lens |
| `performance`: fps target, frame time p99, memory ceiling, load time | performance lens |

### 4. Lenses (`gameqa.lenses`)

A lens = **detectors** (code over the timeline, frames and audio; deterministic, cheap, run on every session) +
**review questions** (for the brain, on strips and clips, describe-first, narrow) + the **spec section** it judges
against. Detectors produce leads; nothing is a finding until verified.

| Lens | Detectors (code) | Review questions (vision/LLM) |
|---|---|---|
| stability | exceptions/errors in `log`, crashes, hangs (no frames) | - |
| progression | beats not reached, no objective progress for N min while acting (softlock), death loops | is the next step discoverable from the screen? |
| mechanics | spec rules checked against events (key used -> door opened), `input` not consumed | does what happened match what the prompt promised? |
| balance | hits to die, time to first hit, deaths and time per beat against targets | - |
| visual | black, frozen, magenta, flat-colour frames; screenshot diff vs golden | describe the strip; is anything hidden, floating, clipping, placeholder? |
| animation/VFX | moving in idle pose, frozen enemy, facing vs velocity, jitter | strips read ALONG the row: does motion read? |
| audio/SFX/music | loudness vs target, long silences in gameplay, clipping, events with no sound | (the owner's ear: short clips listed for listening) |
| UI | text overflow, buttons without action, tiny fonts, off-screen widgets | is it readable, aligned, consistent? |
| UX | time to first control, clicks to play, dead presses per screen, unclear prompts | would a new player know what to do here? |
| text | spelling, glossary drift ("Tamsin"/"Tamsen"), placeholders (`{0}`, `TODO`, `MISSING_KEY`), double spaces | tone and grammar of dialogue |
| narrative/consistency | facts in the spec vs dialogue, names vs glossary | does this line contradict what happened earlier? |
| performance | fps below target, p99 frame time, hitches, memory growth, load time | - |
| fun/pacing/challenge | time per beat vs expected, death clusters, idle stretches | the playtester's notes: boring, unfair, confusing, delightful |

### 5. Verification

Each candidate needs one of: (a) a measurement from the probe that crosses a stated limit, (b) a second,
independent look at a closer take (a fresh reviewer who was not told what to find), or (c) a reproduction from a
checkpoint. Unverified candidates go to the report as **leads**, not bugs. This is what keeps the report trusted:
one invented bug costs more credibility than ten missed polish issues.

### 6. Report (`gameqa.report`)

- Coverage first: what was played, assisted, skipped; what was not looked at or heard (always named).
- Findings by area and severity (`blocker`, `major`, `minor`, `polish`), each with evidence (timestamp, frame,
  strip, event lines), expected (from the spec), actual, how to reproduce, and a proposed fix. With source access the
  fix points at the file/table/asset.
- Fingerprints make findings stable across runs: the next report says `new`, `still open`, `fixed`, `regressed`.
- `gate`: exit 1 while a blocker is open or a review sheet was never looked at.

## What came from real misses

The method behind the lenses was paid for by real sessions on shipped games (see the IndigoWare player's-eye pass):

- A bot that teleports and calls `Kill()` proves a level can be finished, not that it works. Coverage says which.
- Contact sheets (one frame every few seconds) hide a frozen monster; strips of consecutive frames show it.
- Press the real button. A menu test that called the function behind it passed while the button did nothing.
- A dev start point is not a new game: one true New Game and one true Continue per release.
- "Not seen" is an answer: a picture too dark or small to judge means a closer take, never "ok".
- Every bug a human finds in a passed run becomes a new detector or checklist question, dated.

## Roadmap

- v0 (this): protocol, sim adapter, probe adapter, web demo, detectors for stability/progression/mechanics/balance/
  visual/audio/UI/text/performance, review queue, report, MCP server, playbook.
- v0.2: `gameqa run` headless runner; `spec_draft` from a repo; golden-screenshot diff; desktop adapter.
- v0.3: Unity and Godot probes tested in sample projects; Unreal probe; regression dashboard across runs.
- Later: localization pass per locale; accessibility lens (colour-blind sims, subtitle timing); multiplayer sessions.
