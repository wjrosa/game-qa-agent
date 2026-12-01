@tool
extends EditorPlugin

# Enabling the plugin registers the probe as an autoload named GameQAProbe. It stays inert in every run that was
# not started with --gqp (or GQP=1), so it can stay enabled in shipped builds.

func _enable_plugin() -> void:
	add_autoload_singleton("GameQAProbe", "res://addons/gameqa_probe/probe.gd")


func _disable_plugin() -> void:
	remove_autoload_singleton("GameQAProbe")
