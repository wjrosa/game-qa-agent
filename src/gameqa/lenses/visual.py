"""Visual lens: cheap checks on every frame, and STRIPS for eyes.

A strip is a row of consecutive frames half a second apart. A contact sheet with one frame every few seconds hides
exactly the bugs players see first (a frozen monster looks fine in every single frame); a strip shows them.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from PIL import Image, ImageDraw, ImageStat

from ..models import ReviewItem
from ..review import QUESTIONS
from . import Context

FPS = 2.0      # frames per second kept for review
W = 480        # width of a frame on a sheet
ROW = 4        # consecutive frames per row (2 s of play); 6 made each frame too small to read
ROWS = 3       # rows per sheet


def frames_of(run: Path) -> list[tuple[float, Path]]:
    """(game seconds, file) for every frame: streamed by the link (frames/f_<n>_<t>.png) or cut from the video."""
    got = []
    for p in sorted((run / "frames").glob("f_*.png")):
        m = re.match(r"f_\d+_([\d.]+)\.png", p.name)
        got.append((float(m.group(1)) if m else len(got) / FPS, p))
    if got:
        return got
    meta = json.loads((run / "session.json").read_text(encoding="utf-8"))
    video = meta.get("video")
    if not video or not Path(video).exists():
        return []
    out = run / "frames"
    if not list(out.glob("v_*.jpg")):
        r = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", video, "-vf",
                            f"fps={FPS},scale={W}:-2", "-q:v", "5", str(out / "v_%06d.jpg")],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError("ffmpeg could not read the video: " + r.stderr[-300:])
    offset = float(meta.get("video_offset_s", 0.0))    # game t at the video's first frame
    return [(offset + i / FPS, p) for i, p in enumerate(sorted(out.glob("v_*.jpg")))]


def _stat(path: Path):
    im = Image.open(path).convert("RGB").resize((64, 36))
    raw = im.tobytes()
    px = [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, len(raw), 3)]
    luma = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b in px) / len(px)
    magenta = sum(1 for r, g, b in px if r > 200 and b > 200 and g < 90) / len(px)
    sd = sum(ImageStat.Stat(im).stddev) / 3
    return luma, magenta, sd, px


def _diff(a, b) -> float:
    return sum(abs(x[0] - y[0]) + abs(x[1] - y[1]) + abs(x[2] - y[2]) for x, y in zip(a, b)) / (3 * len(a))


def _runs(flags, min_len):
    out, s = [], None
    for i, f in enumerate(list(flags) + [False]):
        if f and s is None:
            s = i
        if not f and s is not None:
            if i - s >= min_len:
                out.append((s, i - 1))
            s = None
    return out


def _sheet(frames, starts, title, path: Path) -> None:
    first = Image.open(frames[0][1])
    scale = W / first.width
    h = int(first.height * scale)
    out = Image.new("RGB", (W * ROW, (h + 18) * len(starts) + 20), (16, 16, 16))
    d = ImageDraw.Draw(out)
    d.text((6, 4), title[:200], fill=(255, 255, 255))
    for r, s in enumerate(starts):
        y = 20 + r * (h + 18)
        for c in range(ROW):
            i = min(s + c, len(frames) - 1)
            out.paste(Image.open(frames[i][1]).convert("RGB").resize((W, h)), (c * W, y))
        t = frames[s][0]
        d.text((6, y + h + 2), f"{int(t // 60)}:{t % 60:04.1f}  ->  one frame every {1 / FPS:.1f} s, left to right",
               fill=(200, 200, 120))
    out.save(path, quality=82)


def visual(ctx: Context) -> None:
    frames = frames_of(ctx.run)
    if not frames:
        ctx.not_covered.append("visual/animation/VFX: no frames or video were recorded")
        return
    stats = [_stat(p) for _, p in frames]
    ts = [t for t, _ in frames]
    for s, e in _runs([st[0] < 9 for st in stats], int(3 * FPS)):
        ctx.add("visual", area="visual", title=f"Black screen for {ts[e] - ts[s] + 1 / FPS:.0f} s", severity="minor",
                status="lead", t=ts[s], t_end=ts[e], key=f"black-{ctx.scene_at(ts[s])}",
                actual="the whole frame is black", expected="black only for short fades",
                fix="If it is a load, show a loading screen or shorten it; if not, find what stops rendering.",
                evidence=[frames[s][1].relative_to(ctx.run).as_posix()])
    still = [False] + [_diff(stats[i][3], stats[i - 1][3]) < 0.35 for i in range(1, len(stats))]
    for s, e in _runs(still, int(6 * FPS)):
        if stats[s][0] >= 9:
            ctx.add("visual", area="visual", title=f"Picture frozen for {ts[e] - ts[s]:.0f} s", severity="minor",
                    status="lead", t=ts[s], t_end=ts[e], key=f"frozen-{ctx.scene_at(ts[s])}",
                    actual="no pixel changes", expected="something animates (idle, ambience, UI)",
                    fix="A frozen game, a dead idle or a static menu: check which on the strip.",
                    evidence=[frames[s][1].relative_to(ctx.run).as_posix()])
    for s, e in _runs([st[1] > 0.004 for st in stats], 2):
        ctx.add("visual", area="visual", title="Magenta on screen (missing shader or placeholder)", severity="major",
                status="lead", t=ts[s], t_end=ts[e], key=f"magenta-{ctx.scene_at(ts[s])}",
                actual=f"{max(stats[i][1] for i in range(s, e + 1)) * 100:.1f} % of the frame is pure magenta",
                expected="no missing-material colour",
                fix="Find the object with the missing material/shader in this scene (often a shader not in the build).",
                evidence=[frames[s][1].relative_to(ctx.run).as_posix()])
    for s, e in _runs([st[2] < 5 and st[0] > 40 for st in stats], int(1.5 * FPS)):
        ctx.add("visual", area="visual", title="One flat colour fills the screen", severity="minor", status="lead",
                t=ts[s], t_end=ts[e], key=f"flat-{ctx.scene_at(ts[s])}", actual="a flash or overlay that stays",
                fix="Check fades and full-screen overlays in this scene.", evidence=[frames[s][1].relative_to(ctx.run).as_posix()])

    # strips: one sheet per beat (long beats get several), rows spread across the beat
    groups: list[tuple[str, int, int]] = []
    for i, t in enumerate(ts):
        b = ctx.beat_at(t) or "run"
        if groups and groups[-1][0] == b and i - groups[-1][1] < 90 * FPS:
            groups[-1] = (b, groups[-1][1], i)
        else:
            groups.append((b, i, i))
    (ctx.run / "sheets").mkdir(exist_ok=True)
    n = 0
    for beat, i0, i1 in groups:
        if i1 - i0 + 1 < 2:
            continue
        span = max(0, i1 - i0 - ROW + 1)
        starts = sorted({i0 + round(span * k / max(1, ROWS - 1)) for k in range(ROWS)})
        n += 1
        sid = f"s{n:03d}"
        file = f"sheets/{sid}.jpg"
        _sheet(frames, starts, f"{sid}  {beat}  {ts[i0]:.0f}-{ts[i1]:.0f} s", ctx.run / file)
        ctx.reviews.append(ReviewItem(id=sid, kind="sheet", file=file, lens="visual", title=f"{beat} strips",
                                      t=ts[i0], t_end=ts[i1], questions=QUESTIONS["sheet"]))
    for p in sorted((ctx.run / "ui").glob("*.json")):
        # the LAST capture of a screen is the settled one (the first may still show a card or a loading overlay)
        shot = next((r.get("shot") for r in reversed(ctx.timeline) if r.get("type") == "ui_dump" and r.get("file") == f"ui/{p.name}"), None)
        if shot:
            ctx.reviews.append(ReviewItem(id=f"ui-{p.stem}", kind="screen", file=shot, lens="ui",
                                          title=f"UI screen: {p.stem}", questions=QUESTIONS["screen"]))
