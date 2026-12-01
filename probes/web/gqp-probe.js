// Game QA Protocol (GQP v0) probe for browser games: Construct, Phaser, PixiJS, plain canvas.
//
// A page cannot listen on a socket, so this probe runs in REVERSE MODE: it connects OUT to the agent
// (default ws://127.0.0.1:47801/gqp-reverse) and then answers the agent's requests over that socket with the
// exact message shapes of docs/PROTOCOL.md. It keeps retrying, so the game may start before the agent.
//
//   import { startProbe } from "./gqp-probe.js";
//   const probe = startProbe({ canvas, game: "My Game", build: "1.2.0", engine: "phaser",
//                              controls: { left: "ArrowLeft", jump: { key: " ", code: "Space" } },
//                              hooks: { getState, act, cheat, dumpText, dumpUi, checkpoints, load } });
//   probe.emit("damage", { target: "player", amount: 10, source: "rat", distance: 1.2, health_after: 90 });
//
// It only starts when the page URL has ?gqp (or ?gqp=<ws url>) or `force: true` is passed: a shipped build
// that includes the file stays inert for players.

const PROTOCOL = "gqp/0";
const DEFAULT_URL = "ws://127.0.0.1:47801/gqp-reverse";

export function startProbe(opts = {}) {
  const params = new URLSearchParams(location.search);
  if (!opts.force && !params.has("gqp")) return inertProbe();

  const hooks = opts.hooks || {};
  const canvas = opts.canvas || document.querySelector("canvas");
  const url = opts.url || params.get("gqp") || DEFAULT_URL;
  const controls = normalizeControls(opts.controls || {});
  const keyTarget = opts.keyTarget || window;
  const t0 = performance.now();
  let frame = 0;
  let ws = null;
  let retryMs = 500;
  const outbox = [];

  const now = () => +((performance.now() - t0) / 1000).toFixed(3);

  // ---- transport ---------------------------------------------------------------------------------------
  function send(msg) {
    const text = JSON.stringify(msg);
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(text);
    // Events raised while the agent is away are kept (bounded): a crash log from the first second matters.
    else if (!("id" in msg)) { outbox.push(text); if (outbox.length > 2000) outbox.shift(); }
  }

  function connect() {
    try { ws = new WebSocket(url); } catch (e) { return schedule(); }
    ws.onopen = () => { retryMs = 500; while (outbox.length) ws.send(outbox.shift()); };
    ws.onmessage = (m) => onRequest(m.data);
    ws.onclose = schedule;
    ws.onerror = () => {};
  }
  function schedule() { ws = null; setTimeout(connect, retryMs); retryMs = Math.min(retryMs * 2, 5000); }

  async function onRequest(raw) {
    let req;
    try { req = JSON.parse(raw); } catch { return; }
    if (req.id === undefined) return;
    try {
      const fn = METHODS[req.method];
      if (!fn) throw gqpError("unknown_method", `no method '${req.method}'`);
      const result = await fn(req.params || {});
      send({ id: req.id, result });
    } catch (e) {
      send({ id: req.id, error: { code: e.code || "internal", message: String(e.message || e) } });
    }
  }

  function emit(event, data = {}) { send({ event, t: now(), frame, data }); }

  // ---- methods -----------------------------------------------------------------------------------------
  const capabilities = () => {
    const c = ["act:press", "act:move", "act:pointer", "act:type", "act:wait", "event:frame_stats", "event:log"];
    if (hooks.act) c.push("act:goto", "act:interact", "act:choose", "act:look", "act:autoplay");
    for (const [hook, cap] of [["cheat", "cheat"], ["dumpText", "dump_text"], ["dumpUi", "dump_ui"],
                               ["checkpoints", "checkpoints"], ["load", "load"]]) if (hooks[hook]) c.push(cap);
    return c.concat(opts.extraCapabilities || []);
  };

  const METHODS = {
    hello: () => ({ game: opts.game || document.title, build: opts.build || "", engine: opts.engine || "web",
                    protocol: PROTOCOL, capabilities: capabilities() }),
    state: async (p) => {
      const base = { t: now(), frame, scene: document.title || "page", paused: false, input_mode: "gameplay" };
      const extra = hooks.getState ? await hooks.getState(p.radius) : {};
      return Object.assign(base, extra, { t: base.t, frame });
    },
    act: (p) => act(p),
    cheat: async (p) => {
      if (!hooks.cheat) throw gqpError("unsupported", "the game supplied no cheat hook");
      return await hooks.cheat(p.name, p.args || {});
    },
    screenshot: (p) => screenshot(p.max_width),
    dump_text: async () => { need("dumpText"); return { strings: await hooks.dumpText() }; },
    dump_ui: async () => { need("dumpUi"); return await hooks.dumpUi(); },
    checkpoints: async () => { need("checkpoints"); return { items: await hooks.checkpoints() }; },
    load: async (p) => { need("load"); return await hooks.load(p.checkpoint); },
    quit: () => { setTimeout(() => window.close(), 50); return { ok: true }; },
  };

  function need(hook) { if (!hooks[hook]) throw gqpError("unsupported", `the game supplied no ${hook} hook`); }

  // The reply comes when the action has FINISHED (a 2 s move replies after 2 s), so the agent's next `state`
  // shows its result. The game's own act hook is asked first; it returns undefined to fall back to raw input.
  async function act(a) {
    const started = performance.now();
    let res;
    if (hooks.act) res = await hooks.act(a, rawInput);
    if (res === undefined) res = await rawAct(a);
    return Object.assign({ elapsed_s: +((performance.now() - started) / 1000).toFixed(3) }, res);
  }

  async function rawAct(a) {
    switch (a.kind) {
      case "press": {
        const c = controls[a.control];
        if (!c) return { accepted: false, reason: `no key mapped for control '${a.control}'` };
        await rawInput.hold([c], a.hold_s ?? 0.08);
        return { accepted: true };
      }
      case "move": {
        const keys = [];
        if (a.x < -0.3 && controls.left) keys.push(controls.left);
        if (a.x > 0.3 && controls.right) keys.push(controls.right);
        if (a.y < -0.3 && controls.up) keys.push(controls.up);
        if (a.y > 0.3 && controls.down) keys.push(controls.down);
        if (!keys.length) return { accepted: false, reason: "no left/right/up/down controls mapped for move" };
        await rawInput.hold(keys, a.seconds ?? 0.5);
        return { accepted: true };
      }
      case "pointer": rawInput.click(a.x, a.y, a.button ?? 0); return { accepted: true };
      case "type":
        for (const ch of String(a.text || "")) await rawInput.hold([{ key: ch, code: "" }], 0.02);
        return { accepted: true };
      case "wait": await sleep((a.seconds ?? 1) * 1000); return { accepted: true };
      default: return { accepted: false, reason: `action '${a.kind}' needs the game's act hook` };
    }
  }

  // Real input path: synthetic DOM events on the same targets the game listens to, so a key bound to nothing
  // stays visibly dead (the game never sees a function call it would not get from a player).
  const rawInput = {
    key(type, c) {
      const ev = new KeyboardEvent(type, { key: c.key, code: c.code, keyCode: c.keyCode || 0, which: c.keyCode || 0,
                                           bubbles: true, cancelable: true });
      keyTarget.dispatchEvent(ev);
    },
    async hold(keys, seconds) {
      keys.forEach((c) => rawInput.key("keydown", c));
      await sleep(seconds * 1000);
      keys.forEach((c) => rawInput.key("keyup", c));
    },
    click(x, y, button = 0) {
      if (!canvas) return;
      const r = canvas.getBoundingClientRect();
      const clientX = r.left + x * r.width, clientY = r.top + y * r.height;
      const el = document.elementFromPoint(clientX, clientY) || canvas;
      const init = { clientX, clientY, button, bubbles: true, cancelable: true, pointerId: 1, isPrimary: true };
      el.dispatchEvent(new PointerEvent("pointerdown", init));
      el.dispatchEvent(new MouseEvent("mousedown", init));
      el.dispatchEvent(new PointerEvent("pointerup", init));
      el.dispatchEvent(new MouseEvent("mouseup", init));
      el.dispatchEvent(new MouseEvent("click", init));
    },
  };

  // Canvas pixels only: DOM overlays (HTML menus) are not in it, so games with DOM UI should pass
  // hooks.screenshot. A WebGL canvas needs preserveDrawingBuffer: true, or this returns a blank image.
  async function screenshot(maxWidth) {
    if (hooks.screenshot) return await hooks.screenshot(maxWidth);
    if (!canvas) throw gqpError("unsupported", "no canvas to capture");
    let src = canvas;
    if (maxWidth && canvas.width > maxWidth) {
      src = document.createElement("canvas");
      src.width = maxWidth;
      src.height = Math.round(canvas.height * maxWidth / canvas.width);
      src.getContext("2d").drawImage(canvas, 0, 0, src.width, src.height);
    }
    const url = src.toDataURL("image/png");
    return { png_base64: url.slice(url.indexOf(",") + 1), width: src.width, height: src.height };
  }

  // ---- frame_stats: one event a second from requestAnimationFrame deltas ----------------------------------
  let last = performance.now(), windowStart = last;
  let deltas = [];
  function tick(ts) {
    frame++;
    deltas.push(ts - last);
    last = ts;
    if (ts - windowStart >= 1000) {
      const s = deltas.slice().sort((a, b) => a - b);
      const pick = (q) => +s[Math.min(s.length - 1, Math.floor(q * s.length))].toFixed(2);
      const mem = performance.memory ? +(performance.memory.usedJSHeapSize / 1048576).toFixed(1) : null;
      emit("frame_stats", { fps: +(deltas.length * 1000 / (ts - windowStart)).toFixed(1), frame_ms_p50: pick(0.5),
                            frame_ms_p99: pick(0.99), frame_ms_max: +s[s.length - 1].toFixed(2), mem_mb: mem });
      deltas = [];
      windowStart = ts;
    }
    requestAnimationFrame(tick);
  }
  requestAnimationFrame(tick);

  // ---- log events --------------------------------------------------------------------------------------
  window.addEventListener("error", (e) =>
    emit("log", { level: "exception", message: String(e.message), stack: e.error && e.error.stack || "" }));
  window.addEventListener("unhandledrejection", (e) =>
    emit("log", { level: "exception", message: "unhandled rejection: " + String(e.reason && e.reason.message || e.reason),
                  stack: e.reason && e.reason.stack || "" }));
  for (const [name, level] of [["error", "error"], ["warn", "warning"]]) {
    const orig = console[name].bind(console);
    console[name] = (...args) => { emit("log", { level, message: args.map(String).join(" ") }); orig(...args); };
  }

  connect();
  return { emit, input: rawInput, get connected() { return !!ws && ws.readyState === WebSocket.OPEN; } };
}

function inertProbe() {
  const noop = () => {};
  return { emit: noop, input: { key: noop, hold: async () => {}, click: noop }, connected: false };
}

function normalizeControls(map) {
  const out = {};
  for (const [name, v] of Object.entries(map)) {
    out[name] = typeof v === "string" ? { key: v, code: guessCode(v) } : v;
  }
  return out;
}

function guessCode(key) {
  if (key.length === 1 && /[a-z]/i.test(key)) return "Key" + key.toUpperCase();
  if (key.length === 1 && /[0-9]/.test(key)) return "Digit" + key;
  if (key === " ") return "Space";
  return key; // ArrowLeft, Enter, Escape... share their name with their code
}

function gqpError(code, message) { const e = new Error(message); e.code = code; return e; }
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
