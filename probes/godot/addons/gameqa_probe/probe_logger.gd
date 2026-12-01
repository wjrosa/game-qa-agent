extends Logger

# Loaded only on Godot 4.5+, where the Logger class exists (older versions cannot parse this file, so probe.gd
# load()s it behind a ClassDB check). Called from any thread: it only queues, probe.gd sends in _process.

var _probe: Node


func _init(probe: Node) -> void:
	_probe = probe


func _log_error(function: String, file: String, line: int, code: String, rationale: String,
		_editor_notify: bool, error_type: int, _script_backtraces: Array[ScriptBacktrace]) -> void:
	var level := "error"
	if error_type == ERROR_TYPE_WARNING:
		level = "warning"
	elif error_type == ERROR_TYPE_SCRIPT:
		level = "exception"   # a GDScript runtime error is the closest thing to an exception
	var message := rationale if rationale != "" else code
	_probe.queue_log(level, message, "%s:%d in %s()" % [file, line, function])


func _log_message(message: String, error: bool) -> void:
	if error:
		_probe.queue_log("error", message.strip_edges(), "")
