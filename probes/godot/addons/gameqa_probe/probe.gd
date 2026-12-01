extends Node
## Game QA Protocol (GQP v0) probe for Godot 4. DRAFT: written against docs/PROTOCOL.md, not yet run in a project.
##
## Runs only when the game was started with --gqp (e.g. `godot --path . -- --gqp`) or env GQP=1.
## Port: --gqp-port=N or env GQP_PORT (default 47800). Endpoint: ws://127.0.0.1:47800/gqp (any path is accepted).
##
## The game supplies a hooks object; every method is optional and each one present adds a capability:
##   GameQAProbe.hooks = my_hooks
##     get_state(radius: float) -> Dictionary     player, entities, interactables, objectives, dialogue, ui...
##     act(action: Dictionary) -> Variant         a Dictionary reply ({accepted, reason?, shortcut?}) or null to let
##                                                the probe do press/move/pointer/type itself; may be a coroutine
##     action_kinds() -> Array                    e.g. ["goto", "interact", "choose"]
##     cheat(name: String, args: Dictionary) -> Dictionary
##     dump_text() -> Array, dump_ui() -> Dictionary, checkpoints() -> Array
##     load_checkpoint(id: String) -> Dictionary  ({ok, detail?}); may be a coroutine
## and pushes events with GameQAProbe.emit_event("damage", {...}) / GameQAProbe.report_input("jump", true).

const PROTOCOL := "gqp/0"

var hooks: Object = null
## Input actions the raw `move` uses; override to match the game's InputMap.
var move_actions := {"left": "move_left", "right": "move_right", "up": "move_up", "down": "move_down"}

var _enabled := false
var _port := 47800
var _server := TCPServer.new()
var _peers: Array[WebSocketPeer] = []
var _t0_us := 0
var _last_us := 0
var _window_start_us := 0
var _frame_ms := PackedFloat32Array()
var _last_scene := ""
var _log_mutex := Mutex.new()
var _log_queue: Array = []


func _ready() -> void:
	if not _requested():
		set_process(false)
		return
	# Keep answering while the game is paused: a pause menu is part of what QA looks at.
	process_mode = Node.PROCESS_MODE_ALWAYS
	var err := _server.listen(_port, "127.0.0.1")
	if err != OK:
		push_warning("[GQP] could not listen on 127.0.0.1:%d (error %d)" % [_port, err])
		set_process(false)
		return
	_enabled = true
	_t0_us = Time.get_ticks_usec()
	_last_us = _t0_us
	_window_start_us = _t0_us
	if ClassDB.class_exists("Logger"):
		var logger_script = load("res://addons/gameqa_probe/probe_logger.gd")
		if logger_script:
			OS.add_logger(logger_script.new(self))
	print("[GQP] probe listening on ws://127.0.0.1:%d/gqp" % _port)


func _requested() -> bool:
	var args := OS.get_cmdline_args() + OS.get_cmdline_user_args()
	var on := OS.get_environment("GQP") == "1"
	if OS.get_environment("GQP_PORT").is_valid_int():
		_port = OS.get_environment("GQP_PORT").to_int()
	for i in args.size():
		var a: String = args[i]
		if a == "--gqp" or a == "-gqp":
			on = true
		elif a.begins_with("--gqp-port="):
			_port = a.get_slice("=", 1).to_int()
		elif a == "--gqp-port" and i + 1 < args.size():
			_port = String(args[i + 1]).to_int()
	return on


# ---- public API for the game ---------------------------------------------------------------------------------
func emit_event(event: String, data: Dictionary = {}) -> void:
	if not _enabled:
		return
	_broadcast({"event": event, "t": _now(), "frame": Engine.get_process_frames(), "data": data})


## Extension point for the input lens: consumed = false on a pressed button is a dead button.
func report_input(control: String, consumed: bool) -> void:
	emit_event("input", {"control": control, "consumed": consumed})


## Called by probe_logger.gd from any thread.
func queue_log(level: String, message: String, stack: String) -> void:
	if message.begins_with("[GQP]"):
		return
	_log_mutex.lock()
	if _log_queue.size() < 1000:
		_log_queue.append({"level": level, "message": message, "stack": stack})
	_log_mutex.unlock()


# ---- loop ----------------------------------------------------------------------------------------------------
func _process(_delta: float) -> void:
	if _server.is_connection_available():
		var ws := WebSocketPeer.new()
		ws.accept_stream(_server.take_connection())
		_peers.append(ws)
	for ws in _peers.duplicate():
		ws.poll()
		match ws.get_ready_state():
			WebSocketPeer.STATE_OPEN:
				while ws.get_available_packet_count() > 0:
					_handle(ws, ws.get_packet().get_string_from_utf8())
			WebSocketPeer.STATE_CLOSED:
				_peers.erase(ws)
	_frame_stats()
	_scene_watch()
	_flush_logs()


func _now() -> float:
	return snappedf((Time.get_ticks_usec() - _t0_us) / 1000000.0, 0.001)


func _send(ws: WebSocketPeer, msg: Dictionary) -> void:
	if ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
		ws.send_text(JSON.stringify(msg))


func _broadcast(msg: Dictionary) -> void:
	var text := JSON.stringify(msg)
	for ws in _peers:
		if ws.get_ready_state() == WebSocketPeer.STATE_OPEN:
			ws.send_text(text)


func _reply(ws: WebSocketPeer, id: Variant, result: Variant) -> void:
	_send(ws, {"id": id, "result": result})


func _fail(ws: WebSocketPeer, id: Variant, code: String, message: String) -> void:
	_send(ws, {"id": id, "error": {"code": code, "message": message}})


func _has(method: String) -> bool:
	return hooks != null and hooks.has_method(method)


# ---- requests ------------------------------------------------------------------------------------------------
func _handle(ws: WebSocketPeer, text: String) -> void:
	var req = JSON.parse_string(text)
	if typeof(req) != TYPE_DICTIONARY:
		_fail(ws, null, "bad_params", "invalid JSON")
		return
	var id = req.get("id")
	# JSON numbers come back as floats; send the id back as the integer the agent sent.
	if typeof(id) == TYPE_FLOAT and id == floor(id):
		id = int(id)
	var p: Dictionary = req.get("params", {}) if typeof(req.get("params")) == TYPE_DICTIONARY else {}
	match String(req.get("method", "")):
		"hello":
			_reply(ws, id, {"game": ProjectSettings.get_setting("application/config/name", ""),
				"build": ProjectSettings.get_setting("application/config/version", ""),
				"engine": "godot " + Engine.get_version_info().string, "protocol": PROTOCOL,
				"capabilities": _capabilities()})
		"state":
			_reply(ws, id, _state(float(p.get("radius", 30.0))))
		"act":
			var started := Time.get_ticks_usec()
			var res: Dictionary = await _act(p)
			res["elapsed_s"] = snappedf((Time.get_ticks_usec() - started) / 1000000.0, 0.001)
			_reply(ws, id, res)
		"cheat":
			if not _has("cheat"):
				_fail(ws, id, "unsupported", "the game supplied no cheat hook")
			else:
				_reply(ws, id, hooks.cheat(String(p.get("name", "")), p.get("args", {})))
		"screenshot":
			_reply(ws, id, await _screenshot(int(p.get("max_width", 0))))
		"dump_text":
			if _has("dump_text"): _reply(ws, id, {"strings": hooks.dump_text()})
			else: _fail(ws, id, "unsupported", "the game supplied no dump_text hook")
		"dump_ui":
			if _has("dump_ui"): _reply(ws, id, hooks.dump_ui())
			else: _fail(ws, id, "unsupported", "the game supplied no dump_ui hook")
		"checkpoints":
			if _has("checkpoints"): _reply(ws, id, {"items": hooks.checkpoints()})
			else: _fail(ws, id, "unsupported", "the game supplied no checkpoints hook")
		"load":
			if _has("load_checkpoint"): _reply(ws, id, await hooks.load_checkpoint(String(p.get("checkpoint", ""))))
			else: _fail(ws, id, "unsupported", "the game supplied no load_checkpoint hook")
		"quit":
			_reply(ws, id, {"ok": true})
			get_tree().quit()
		var other:
			_fail(ws, id, "unknown_method", "no method '%s'" % other)


func _capabilities() -> Array:
	var caps := ["act:press", "act:move", "act:pointer", "act:type", "act:wait",
		"event:frame_stats", "event:scene_changed"]
	if ClassDB.class_exists("Logger"):
		caps.append("event:log")
	if _has("action_kinds"):
		for k in hooks.action_kinds():
			caps.append("act:" + String(k))
	for pair in [["cheat", "cheat"], ["dump_text", "dump_text"], ["dump_ui", "dump_ui"],
			["checkpoints", "checkpoints"], ["load_checkpoint", "load"]]:
		if _has(pair[0]):
			caps.append(pair[1])
	return caps


func _state(radius: float) -> Dictionary:
	var s := {"t": _now(), "frame": Engine.get_process_frames(), "scene": _scene_name(),
		"paused": get_tree().paused, "input_mode": "gameplay"}
	if _has("get_state"):
		s.merge(hooks.get_state(radius), true)
	s["t"] = _now()
	s["frame"] = Engine.get_process_frames()
	return s


# The reply goes out when the action has finished. Raw actions use Input.parse_input_event: the same path a
# real device feeds, so _input/_unhandled_input and Input.is_action_pressed all see it.
func _act(a: Dictionary) -> Dictionary:
	if _has("act"):
		var r = await hooks.act(a)
		if typeof(r) == TYPE_DICTIONARY:
			return r
	match String(a.get("kind", "")):
		"press":
			var action := String(a.get("control", ""))
			if not InputMap.has_action(action):
				return {"accepted": false, "reason": "no input action '%s'" % action}
			await _hold([action], float(a.get("hold_s", 0.08)))
			return {"accepted": true}
		"move":
			var actions := []
			var x := float(a.get("x", 0)); var y := float(a.get("y", 0))
			if x < -0.3: actions.append(move_actions.left)
			if x > 0.3: actions.append(move_actions.right)
			if y < -0.3: actions.append(move_actions.up)
			if y > 0.3: actions.append(move_actions.down)
			actions = actions.filter(func(n): return InputMap.has_action(n))
			if actions.is_empty():
				return {"accepted": false, "reason": "no move actions mapped (set GameQAProbe.move_actions)"}
			await _hold(actions, float(a.get("seconds", 0.5)))
			return {"accepted": true}
		"pointer":
			var size := get_viewport().get_visible_rect().size
			var pos := Vector2(float(a.get("x", 0.5)) * size.x, float(a.get("y", 0.5)) * size.y)
			var motion := InputEventMouseMotion.new()
			motion.position = pos
			Input.parse_input_event(motion)
			for pressed in [true, false]:
				var click := InputEventMouseButton.new()
				click.position = pos
				click.button_index = MOUSE_BUTTON_LEFT if int(a.get("button", 0)) == 0 else MOUSE_BUTTON_RIGHT
				click.pressed = pressed
				Input.parse_input_event(click)
				await get_tree().process_frame
			return {"accepted": true}
		"type":
			for ch in String(a.get("text", "")):
				for pressed in [true, false]:
					var key := InputEventKey.new()
					key.unicode = ch.unicode_at(0)
					key.pressed = pressed
					Input.parse_input_event(key)
				await get_tree().process_frame
			return {"accepted": true}
		"wait":
			await get_tree().create_timer(float(a.get("seconds", 1.0)), true, false, true).timeout
			return {"accepted": true}
	return {"accepted": false, "reason": "action '%s' needs the game's act hook" % a.get("kind", "")}


func _hold(actions: Array, seconds: float) -> void:
	for n in actions:
		var down := InputEventAction.new()
		down.action = n
		down.pressed = true
		Input.parse_input_event(down)
	await get_tree().create_timer(seconds, true, false, true).timeout
	for n in actions:
		var up := InputEventAction.new()
		up.action = n
		up.pressed = false
		Input.parse_input_event(up)


# After the frame is drawn, so the picture holds the finished frame with UI.
func _screenshot(max_width: int) -> Dictionary:
	await RenderingServer.frame_post_draw
	var img := get_viewport().get_texture().get_image()
	if max_width > 0 and img.get_width() > max_width:
		img.resize(max_width, int(round(img.get_height() * float(max_width) / img.get_width())))
	return {"png_base64": Marshalls.raw_to_base64(img.save_png_to_buffer()),
		"width": img.get_width(), "height": img.get_height()}


# Real elapsed time, not _process delta: delta follows Engine.time_scale and a slow-motion cheat would read as lag.
func _frame_stats() -> void:
	var now := Time.get_ticks_usec()
	_frame_ms.append((now - _last_us) / 1000.0)
	_last_us = now
	var window := (now - _window_start_us) / 1000000.0
	if window < 1.0:
		return
	var sorted := _frame_ms.duplicate()
	sorted.sort()
	var pick := func(q: float) -> float: return snappedf(sorted[mini(sorted.size() - 1, int(q * sorted.size()))], 0.01)
	emit_event("frame_stats", {"fps": snappedf(_frame_ms.size() / window, 0.1),
		"frame_ms_p50": pick.call(0.5), "frame_ms_p99": pick.call(0.99),
		"frame_ms_max": snappedf(sorted[sorted.size() - 1], 0.01),
		"mem_mb": snappedf(OS.get_static_memory_usage() / 1048576.0, 0.1),
		"draw_calls": int(Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))})
	_frame_ms.clear()
	_window_start_us = now


# Godot does not time scene loads for us; load_s stays null unless the game emits its own scene_changed.
func _scene_watch() -> void:
	var name := _scene_name()
	if name != _last_scene:
		if _last_scene != "":
			emit_event("scene_changed", {"from": _last_scene, "to": name, "load_s": null})
		_last_scene = name


func _scene_name() -> String:
	var scene := get_tree().current_scene
	if scene == null:
		return ""
	return scene.scene_file_path if scene.scene_file_path != "" else String(scene.name)


func _flush_logs() -> void:
	_log_mutex.lock()
	var batch := _log_queue
	_log_queue = []
	_log_mutex.unlock()
	for entry in batch:
		emit_event("log", entry)
