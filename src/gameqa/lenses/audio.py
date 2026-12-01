"""Audio lens: measures the recorded mix with ffmpeg. It can say loud, quiet, silent or clipped; it cannot say good.
Whether it sounds right stays with a human ear, so this lens also queues short clips to listen to."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from ..models import ReviewItem
from ..review import QUESTIONS
from . import Context


def _media(ctx: Context) -> str | None:
    meta = json.loads((ctx.run / "session.json").read_text(encoding="utf-8"))
    for k in ("audio", "video"):
        if meta.get(k) and Path(meta[k]).exists():
            return meta[k]
    return None


def _has_audio(path: str) -> bool:
    r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of", "csv=p=0", path],
                       capture_output=True, text=True)
    return bool(r.stdout.strip())


def measure(path: str, silence_s: float) -> dict:
    """Integrated loudness (LUFS), true peak (dBFS) and long silences, in one ffmpeg pass."""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-vn", "-af",
                        f"ebur128=peak=true,silencedetect=noise=-50dB:d={silence_s}", "-f", "null", "-"],
                       capture_output=True, text=True)
    err = r.stderr
    lufs = re.findall(r"I:\s+(-?[\d.]+) LUFS", err)
    peak = re.findall(r"Peak:\s+(-?[\d.]+) dBFS", err)
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [(float(a), float(b)) for a, b in re.findall(r"silence_end: (-?[\d.]+) \| silence_duration: ([\d.]+)", err)]
    return {"lufs": float(lufs[-1]) if lufs else None, "peak": float(peak[-1]) if peak else None,
            "silences": [(s, d) for s, (_, d) in zip(starts, ends)]}


def audio(ctx: Context) -> None:
    media = _media(ctx)
    if not media or not _has_audio(media):
        ctx.not_covered.append("audio/SFX/music: no recording with sound was attached, so nothing was heard or measured "
                               "(only sound EVENTS from the probe were checked)")
        return
    a = ctx.spec.audio
    target = ctx.limit("audio", "target_lufs", a.target_lufs)
    silence = ctx.limit("audio", "max_gameplay_silence_s", a.max_gameplay_silence_s) or 20.0
    m = measure(media, silence)
    meta = json.loads((ctx.run / "session.json").read_text(encoding="utf-8"))
    off = float(meta.get("video_offset_s", 0.0))
    if target is not None and m["lufs"] is not None and abs(m["lufs"] - target) > a.lufs_tolerance:
        ctx.add("audio", area="audio", title=f"Mix is {m['lufs']:.1f} LUFS", severity="minor", status="verified",
                key="loudness", expected=f"{target:g} ± {a.lufs_tolerance:g} LUFS integrated",
                actual=f"{m['lufs']:.1f} LUFS", note="ffmpeg ebur128",
                fix="Adjust the master bus; players should not have to change their volume between games.")
    if m["peak"] is not None and m["peak"] > -0.5:
        ctx.add("audio", area="audio", title=f"Audio peaks at {m['peak']:.1f} dBFS (clipping)", severity="minor",
                status="verified", key="clipping", expected="true peak below -1 dBFS", actual=f"{m['peak']:.1f} dBFS",
                note="ffmpeg ebur128 true peak", fix="Add a limiter on the master bus or lower the loudest sounds.")
    for s, d in m["silences"]:
        t = off + s
        if ctx.scene_at(t) not in (None, "title") and d >= silence:
            ctx.add("audio", area="music", title=f"{d:.0f} s of silence during play", severity="minor", status="lead",
                    t=t, t_end=t + d, key=f"silence-{ctx.scene_at(t)}", expected=f"ambience or music; silence under {silence:g} s",
                    actual=f"below -50 dB for {d:.0f} s", fix="Check the music/ambience for this scene is assigned and looping.")
    # a few clips for the human ear: the first minute of each scene
    clips = ctx.run / "clips"
    clips.mkdir(exist_ok=True)
    for i, sc in enumerate(ctx.ev("scene_changed")[:8], 1):
        start = max(0.0, sc["t"] - off + float(sc["data"].get("load_s") or 0))
        out = clips / f"c{i:02d}_{sc['data'].get('to')}.m4a"
        subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-ss", f"{start:.2f}", "-t", "30", "-i", media,
                        "-vn", "-c:a", "aac", str(out)], capture_output=True)
        if out.exists():
            ctx.reviews.append(ReviewItem(id=f"c{i:02d}", kind="clip", file=f"clips/{out.name}", lens="audio",
                                          title=f"Listen: {sc['data'].get('to')}", t=sc["t"], questions=QUESTIONS["clip"]))
