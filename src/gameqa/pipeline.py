"""analyze -> findings.json + review.json + analysis.json; then report."""
from __future__ import annotations

import json
from pathlib import Path

from . import findings as fstore
from . import report, review
from .lenses import analyze as run_lenses


def analyze(run: Path, lenses: list[str] | None = None, spec_path: str | None = None) -> dict:
    ctx = run_lenses(run, lenses, spec_path)
    items = fstore.merge_detected(run, ctx.findings)
    reviews = review.merge(run, ctx.reviews)
    summary = {"findings": len(ctx.findings), "verified": sum(1 for f in ctx.findings if f.status == "verified"),
               "leads": sum(1 for f in ctx.findings if f.status == "lead"), "review_items": len(reviews),
               "not_covered": sorted(set(ctx.not_covered)), "generic_limits": ctx.generic_limits,
               "lenses": lenses or "all"}
    (run / "analysis.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False), encoding="utf-8")
    summary["total_in_store"] = len(items)
    return summary


def full(run: Path, lenses: list[str] | None = None, spec_path: str | None = None) -> dict:
    a = analyze(run, lenses, spec_path)
    return {"analysis": a, "report": report.build(run)}
