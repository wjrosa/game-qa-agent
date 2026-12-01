"""The report: coverage first, then findings by severity and area, each with evidence and a proposed fix."""
from __future__ import annotations

import html
import json
from collections import Counter
from pathlib import Path

from . import findings as fstore
from . import review
from .models import SEVERITY_ORDER, Finding
from .session import read_timeline


def _mmss(t) -> str:
    return "" if t is None else f"{int(t // 60)}:{int(t % 60):02d}"


def gate(run: Path) -> tuple[str, list[str]]:
    """PASS, FAIL (a blocker or a verified major is open) or INCOMPLETE (something was never looked at or decided)."""
    items = fstore.load(run)
    reasons = []
    for f in items:
        if f.status == "verified" and f.severity in ("blocker", "major"):
            reasons.append(f"{f.id} {f.severity}: {f.title}")
        elif f.status == "lead" and f.severity == "blocker":
            reasons.append(f"{f.id} blocker lead: {f.title}")
    if reasons:
        return "FAIL", reasons
    pending = [f"{r.id} not reviewed: {r.title}" for r in review.load(run) if r.verdict is None]
    pending += [f"{f.id} lead not verified or rejected: {f.title}" for f in items if f.status == "lead"]
    return ("INCOMPLETE", pending) if pending else ("PASS", [])


def build(run: Path, extra: dict | None = None) -> dict:
    meta = json.loads((run / "session.json").read_text(encoding="utf-8"))
    analysis = json.loads((run / "analysis.json").read_text(encoding="utf-8")) if (run / "analysis.json").exists() else {}
    items = sorted(fstore.load(run), key=lambda f: (SEVERITY_ORDER[f.severity], f.area, f.t if f.t is not None else 1e12))
    reviews = review.load(run)
    verdict, reasons = gate(run)
    cmp = fstore.compare(run)
    notes = [r for r in read_timeline(run) if r.get("type") == "note"]
    open_items = [f for f in items if f.status in ("verified", "lead")]

    md = [f"# QA report: {meta.get('game')}", "",
          f"Build `{meta.get('build')}` ({meta.get('engine')}), session `{meta.get('id')}`. **Gate: {verdict}**", ""]
    if reasons:
        md += ["Why:"] + [f"- {r}" for r in reasons[:20]] + ([f"- ... and {len(reasons) - 20} more"] if len(reasons) > 20 else []) + [""]

    md += ["## Coverage", "", "| Beat | How it was covered | Shortcuts used | Route goal not reached |", "|---|---|---|---|"]
    for beat, c in meta.get("coverage", {}).items():
        md.append(f"| {beat} | {c['mark']} | {', '.join(sorted(set(c.get('shortcuts', [])))) or '-'} | "
                  f"{', '.join(c.get('goal_missed', [])) or '-'} |")
    md += ["", "`played` = real input and navigation; `assisted` = cheats or teleports were used, so this beat is NOT "
                "proven to work for players; `skipped` / `not_reached` = not tested.", ""]
    nc = list(analysis.get("not_covered", []))
    unrev = [r for r in reviews if not r.verdict]
    unseen = [r for r in reviews if r.verdict == "not_seen"]
    if unrev:
        nc.append(f"{len(unrev)} review items nobody looked at or listened to yet: "
                  + ", ".join(sorted({r.kind for r in unrev})))
    if unseen:
        nc.append(f"{len(unseen)} review items were too dark, small or far to judge (need a closer take): "
                  + ", ".join(r.id for r in unseen[:12]))
    md += ["### Not looked at or heard", ""] + ([f"- {x}" for x in nc] or ["- everything the lenses cover was examined"]) + [""]
    gl = analysis.get("generic_limits", [])
    if gl:
        md += ["### Limits that were defaults, not the designer's", ""] + [f"- {x}" for x in gl] + [
            "", "Set them in the spec when they do not fit this game.", ""]

    md += ["## Summary", "", "| Area | blocker | major | minor | polish |", "|---|---|---|---|---|"]
    by = Counter((f.area, f.severity) for f in open_items)
    for area in sorted({f.area for f in open_items}):
        md.append(f"| {area} | " + " | ".join(str(by[(area, s)] or "") for s in ("blocker", "major", "minor", "polish")) + " |")
    md += ["", f"{sum(1 for f in open_items if f.status == 'verified')} verified, "
               f"{sum(1 for f in open_items if f.status == 'lead')} leads (not yet confirmed), "
               f"{sum(1 for f in items if f.status == 'rejected')} rejected as false alarms.", ""]

    def block(f: Finding) -> list[str]:
        where = " / ".join(x for x in (f.beat, f.scene, _mmss(f.t)) if x)
        out = [f"### {f.id} [{f.severity}] {f.title}", "",
               f"*{f.area}* · {f.status} · {f.source}{' · ' + where if where else ''}", ""]
        if f.expected:
            out.append(f"- **Expected:** {f.expected}")
        if f.actual:
            out.append(f"- **Actual:** {f.actual}")
        for ev in f.evidence:
            out.append(f"- Evidence: {ev}")
        if f.note:
            out.append(f"- Checked: {f.note}")
        if f.repro:
            out.append(f"- **Reproduce:** {f.repro}")
        if f.fix:
            out.append(f"- **Proposed fix:** {f.fix}")
        return out + [""]

    md += ["## Findings", ""]
    for f in [f for f in open_items if f.status == "verified"]:
        md += block(f)
    leads = [f for f in open_items if f.status == "lead"]
    if leads:
        md += ["## Leads (to verify: a second look, a closer take or a reproduction)", ""]
        for f in leads:
            md += block(f)

    md += ["## Review queue", "", "| Item | What | Verdict | What the reviewer saw |", "|---|---|---|---|"]
    for r in reviews:
        md.append(f"| {r.id} | [{r.title}]({r.file}) | {r.verdict or '**not looked at**'} | {r.note.replace('|', '/')} |")
    md.append("")
    if notes:
        md += ["## Playtester notes", ""] + [f"- {_mmss(n.get('t'))} {n.get('beat') or ''}: {n['text']}" for n in notes] + [""]
    md += ["## Compared with the previous run", ""]
    if not fstore.previous_run(run):
        md += ["First run of this game.", ""]
    else:
        md += [f"- new: {len(cmp['new'])}", f"- still open: {len(cmp['still_open'])}",
               f"- fixed since last run: {len(cmp['fixed'])}" + "".join(f"\n  - {f.title}" for f in cmp["fixed"]), ""]

    (run / "REPORT.md").write_text("\n".join(md), encoding="utf-8")
    _html(run, meta, verdict, reasons, items, reviews, nc)
    return {"verdict": verdict, "reasons": reasons, "report": str(run / "REPORT.md"), "html": str(run / "report.html"),
            "verified": sum(1 for f in open_items if f.status == "verified"), "leads": len(leads),
            "unreviewed": sum(1 for r in reviews if r.verdict is None)}


def _html(run, meta, verdict, reasons, items, reviews, not_covered) -> None:
    e = html.escape
    color = {"PASS": "#2e7d32", "FAIL": "#c62828", "INCOMPLETE": "#ef6c00"}[verdict]
    sev = {"blocker": "#b71c1c", "major": "#e65100", "minor": "#f9a825", "polish": "#607d8b"}
    rows = []
    for f in items:
        if f.status not in ("verified", "lead"):
            continue
        ev = "".join(f"<li>{e(x)}</li>" for x in f.evidence)
        img = next((x for x in f.evidence if x.endswith((".png", ".jpg"))), None)
        rows.append(f"""<article><h3><span class=sev style="background:{sev[f.severity]}">{f.severity}</span> {e(f.id)} {e(f.title)}</h3>
<p class=meta>{e(f.area)} · {e(f.status)} · {e(f.beat or '')} {e(_mmss(f.t))}</p>
<dl>{f'<dt>Expected</dt><dd>{e(f.expected)}</dd>' if f.expected else ''}{f'<dt>Actual</dt><dd>{e(f.actual)}</dd>' if f.actual else ''}
{f'<dt>Proposed fix</dt><dd>{e(f.fix)}</dd>' if f.fix else ''}</dl>{f'<ul>{ev}</ul>' if ev else ''}
{f'<img src="{e(img)}" alt="">' if img else ''}</article>""")
    cov = "".join(f"<tr><td>{e(b)}</td><td>{e(c['mark'])}</td><td>{e(', '.join(sorted(set(c.get('shortcuts', [])))))}</td></tr>"
                  for b, c in meta.get("coverage", {}).items())
    rev = "".join(f"<tr><td>{e(r.id)}</td><td><a href='{e(r.file)}'>{e(r.title)}</a></td><td>{e(r.verdict or 'not looked at')}</td>"
                  f"<td>{e(r.note)}</td></tr>" for r in reviews)
    doc = f"""<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>QA report: {e(meta.get('game', ''))}</title>
<style>body{{font:15px/1.5 system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#222}}
.gate{{display:inline-block;padding:.2rem .8rem;border-radius:4px;color:#fff;background:{color};font-weight:600}}
table{{border-collapse:collapse;width:100%}}td,th{{border-bottom:1px solid #ddd;padding:.3rem;text-align:left;vertical-align:top}}
article{{border:1px solid #ddd;border-radius:6px;padding:.6rem 1rem;margin:.8rem 0}}.sev{{color:#fff;border-radius:3px;padding:0 .4rem;font-size:.8em}}
.meta{{color:#666;margin:.2rem 0}}dt{{font-weight:600}}dd{{margin:0 0 .4rem 0}}img{{max-width:100%}}
@media (prefers-color-scheme:dark){{body{{background:#161616;color:#ddd}}article,td,th{{border-color:#333}}.meta{{color:#999}}}}</style>
<h1>QA report: {e(meta.get('game', ''))}</h1><p>Build {e(str(meta.get('build')))} · session {e(meta.get('id', ''))} · <span class=gate>{verdict}</span></p>
{'<ul>' + ''.join(f'<li>{e(r)}</li>' for r in reasons[:20]) + '</ul>' if reasons else ''}
<h2>Coverage</h2><table><tr><th>Beat</th><th>Covered</th><th>Shortcuts</th></tr>{cov}</table>
<h3>Not looked at or heard</h3><ul>{''.join(f'<li>{e(x)}</li>' for x in not_covered) or '<li>nothing left out</li>'}</ul>
<h2>Findings</h2>{''.join(rows) or '<p>None.</p>'}
<h2>Review queue</h2><table><tr><th>Item</th><th>What</th><th>Verdict</th><th>Seen</th></tr>{rev}</table></html>"""
    (run / "report.html").write_text(doc, encoding="utf-8")
