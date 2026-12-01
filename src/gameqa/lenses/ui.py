"""UI lens: the widget trees the probe dumped, one per screen."""
from __future__ import annotations

import json

from . import Context


def ui(ctx: Context) -> None:
    rules = ctx.spec.ui_ux
    min_font = ctx.limit("ui_ux", "min_font_px", rules.min_font_px)
    dumps = sorted((ctx.run / "ui").glob("*.json"))
    if not dumps:
        ctx.not_covered.append("UI: the game link gave no widget dumps (dump_ui); only screenshots can be reviewed")
    for p in dumps:
        tree = json.loads(p.read_text(encoding="utf-8"))
        screen = tree.get("screen", p.stem)
        t = next((r.get("t") for r in ctx.timeline if r.get("type") == "screenshot" and r.get("label") == f"ui-{screen}"), None)
        for w in tree.get("widgets", []):
            if not w.get("visible", True):
                continue
            wid, text = w.get("id"), w.get("text", "")
            common = dict(t=t, evidence=[f"ui/{p.name}: {wid}"])
            if rules.every_button_has_action and w.get("type") == "button" and w.get("has_action") is False:
                ctx.add("ui", area="ui", title=f"Button '{text or wid}' on {screen} does nothing", severity="major",
                        status="verified", key=f"noaction-{screen}-{wid}", expected="every visible button does something",
                        actual="the button is bound to no action", note="has_action=false in the widget dump",
                        fix=f"Bind '{wid}' to its handler, or hide/disable it until the feature exists.", **common)
            if w.get("text_overflow"):
                ctx.add("ui", area="ui", title=f"Text does not fit: '{text[:40]}' on {screen}", severity="minor",
                        status="verified", key=f"overflow-{screen}-{wid}", expected="text fits its box in every locale",
                        actual="the text overflows its box", note="text_overflow=true in the widget dump",
                        fix="Shorten the string, widen the box, or enable auto-size/wrap (check the longest locale).",
                        **common)
            fpx = w.get("font_px")
            if min_font and fpx and text and fpx < min_font:
                ctx.add("ui", area="accessibility", title=f"{fpx} px text on {screen}: '{text[:40]}'", severity="minor",
                        status="verified", key=f"font-{screen}-{wid}", expected=f"text at least {min_font} px",
                        actual=f"{fpx} px", note="font_px in the widget dump",
                        fix=f"Raise the font to {min_font} px or more (TV/handheld players read from further away).", **common)
            r = w.get("rect")
            # a widget wholly outside the screen is parked there (hidden), not cut off: only a partial overlap is a bug
            inside = r and r[0] < 1 and r[1] < 1 and r[0] + r[2] > 0 and r[1] + r[3] > 0
            if inside and (r[0] < 0 or r[1] < 0 or r[0] + r[2] > 1.001 or r[1] + r[3] > 1.001):
                ctx.add("ui", area="ui", title=f"'{text or wid}' is partly off-screen on {screen}", severity="minor",
                        status="verified", key=f"offscreen-{screen}-{wid}", expected="widgets inside the safe area",
                        actual=f"rect {r}", fix="Anchor it to the safe area.", note="rect in the widget dump", **common)
