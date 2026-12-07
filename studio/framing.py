"""Framing on the menu: cutting a clip into stretches where the picture changes.

A game opens a panel, a menu slides in, the streamer switches to another window: each of those is a moment when
the part of the screen worth looking at moves. This file finds those moments, so a later step can show one frame
of each stretch to an AI and ask where to look.

It does not reuse the camera-cut finder of studio/split.py: that one is tuned for podcast footage and only fires on
a very big change. A panel opening is a much smaller one, so this file has its own, lower bar.

Runs on the processor with plain arithmetic: free, no service, no AI."""
import math
import subprocess

from . import brain, config, render
from .split import MIN_ASPECT

JUMP = 8.0            # how big a change from the frame before starts a new stretch (a camera cut is over 14)
MAX_HOLD = 6.0        # seconds: a calm stretch longer than this is cut into pieces, so the AI gets more than one look
MIN_HOLD = 1.0        # seconds: a stretch shorter than this is too brief to look at and joins its neighbour
MAX_LOOKS = 12        # most stretches one clip is cut into; past this the shortest ones join their neighbours,
                      # so on a long clip a stretch can end up longer than MAX_HOLD
GAP = 4               # frames: two changes closer than this are one change
MIN_BOX = 0.08        # a box narrower or shorter than this share of the frame is too small to be a panel
MAX_BOX = 0.92        # a box wider or taller than this share of the frame is the whole picture, nothing to zoom into
SAME = 0.04           # two boxes whose edges are all within this share of the frame are the same box


def _jumps(diffs) -> list:
    """The frames where the picture changes: a jump from the frame before that is large, and far larger than the
    movement around it. diffs[i] is how much frame i differs from frame i - 1 (diffs[0] is 0)."""
    out = []
    for i in range(1, len(diffs)):
        near = sorted(diffs[max(1, i - 12):i] + diffs[i + 1:i + 13])
        usual = near[len(near) // 2] if near else 0.0
        if diffs[i] > JUMP and diffs[i] > 3 * usual + 6 and (not out or i - out[-1] >= GAP):
            out.append(i)
    return out


def _join_shortest(parts) -> None:
    """Join the shortest stretch to its longer neighbour."""
    i = min(range(len(parts)), key=lambda k: parts[k][1] - parts[k][0])
    side = [k for k in (i - 1, i + 1) if 0 <= k < len(parts)]
    k = max(side, key=lambda k: parts[k][1] - parts[k][0])
    lo, hi = sorted((i, k))
    parts[lo:hi + 1] = [(parts[lo][0], parts[hi][1])]


def stretches(diffs, fps) -> list:
    """The clip as stretches [(first frame, end frame)], the end not included, covering every frame. A stretch
    starts where the picture changes, and a calm one longer than MAX_HOLD seconds is cut into equal pieces. A clip
    with more than MAX_LOOKS stretches (very choppy, or simply long) has its shortest ones joined to a neighbour."""
    total = len(diffs)
    if total == 0:
        return []
    edges = [0, *_jumps(diffs), total]
    parts = list(zip(edges, edges[1:]))
    while len(parts) > 1 and min(b - a for a, b in parts) < MIN_HOLD * fps:     # too brief to look at
        _join_shortest(parts)
    longest = max(1, int(MAX_HOLD * fps))
    cut = []
    for a, b in parts:                      # a long calm stretch is cut into equal pieces
        n = -(-(b - a) // longest)
        cut += [(a + (b - a) * k // n, a + (b - a) * (k + 1) // n) for k in range(n)]
    parts = cut
    while len(parts) > MAX_LOOKS:           # too many stretches: the shortest ones join their neighbours
        _join_shortest(parts)
    return parts


def _fit(box, src_w):
    """The box the AI pointed at, made fit to use: None if it is too small to be a panel or is the whole picture.
    A box the source is too small to show sharply is widened about its own middle (and kept inside the frame, as is any box), so
    it still holds the panel and nothing is enlarged past render.SLACK."""
    if not box:
        return None
    try:
        x, y, w, h = (float(box[k]) for k in ("x", "y", "w", "h"))
    except (KeyError, TypeError, ValueError, OverflowError):                  # the AI's answer is not to be trusted: a broken box is no box
        return None
    if not all(math.isfinite(v) for v in (x, y, w, h)):
        return None
    if w < MIN_BOX or h < MIN_BOX or w > MAX_BOX or h > MAX_BOX:
        return None
    if render.W / (w * src_w) > render.SLACK:                  # enlarged too much: take in more of the picture
        grow = render.W / (render.SLACK * src_w) / w
        cx, cy = x + w / 2, y + h / 2
        w, h = min(1.0, w * grow), min(1.0, h * grow)
        if w > MAX_BOX or h > MAX_BOX:                         # it ends up the whole picture: nothing to zoom into
            return None
        x, y = cx - w / 2, cy - h / 2
    x, y = min(max(x, 0.0), 1.0 - w), min(max(y, 0.0), 1.0 - h)     # a box hanging off the picture is slid back in
    return {"x": x, "y": y, "w": w, "h": h}


def _same(p, q) -> bool:
    if p is None or q is None:
        return p is q
    return all(abs(p[k] - q[k]) < SAME for k in ("x", "y", "w", "h"))


def build(ranges, boxes, src_w, src_h, fps) -> dict:
    """The plan from what the AI saw: one box (or None) for each stretch in `ranges`. A box of None shows the
    whole frame, and so is any stretch the AI gave no box for. Neighbouring stretches with the same box become one."""
    boxes = list(boxes)[:len(ranges)]
    boxes += [None] * (len(ranges) - len(boxes))
    segs = []
    for (a, b), box in zip(ranges, boxes):
        box = _fit(box, src_w)
        if segs and _same(segs[-1]["box"], box):
            segs[-1]["b"] = b
        else:
            segs.append({"a": a, "b": b, "box": box})
    return {"fps": fps, "frames": ranges[-1][1] if ranges else 0, "w": src_w, "h": src_h, "segments": segs}


LOOK_W = 1024         # pixels: the widest picture shown to the AI (a smaller source is shown as it is)


def _gray_frames(src, start, dur, prefilter, fps, nice):
    """The clip's frames as tiny greyscale pictures (64 x 36), numbers only, to see when the picture changes.
    Same seek, same crop and same frame rate as the render, so frame number n here is frame number n there.
    This asks ffmpeg for grey frames itself instead of using OpenCV as studio/split.py does: this layout has to work
    on a machine that has no OpenCV."""
    import numpy as np
    from .media import NO_WINDOW
    cmd = [*nice, "ffmpeg", "-v", "error", "-ss", f"{start:.2f}", "-t", f"{dur:.2f}", "-i", str(src), "-an",
           "-vf", f"{prefilter}fps={fps},scale=64:36:flags=area,format=gray", "-f", "rawvideo", "-pix_fmt", "gray", "pipe:1"]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        raw = p.stdout.read()
    finally:
        p.stdout.close()
        if p.poll() is None:
            p.kill()
        p.wait()
    size = 64 * 36
    return [np.frombuffer(raw[i:i + size], np.uint8).astype(np.int16) for i in range(0, len(raw) - size + 1, size)]


def _picture(src, start, n, prefilter, fps, nice):
    """Frame number n of the clip as a JPEG (what the render will show at that moment), or None if it can't be had."""
    from .media import NO_WINDOW
    at = start + (n + 0.5) / fps
    cmd = [*nice, "ffmpeg", "-v", "error", "-ss", f"{at:.3f}", "-i", str(src), "-an", "-vf",
           f"{prefilter}scale='min({LOOK_W},iw)':-2", "-frames:v", "1", "-f", "mjpeg", "pipe:1"]
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW,
                             timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return out or None


def plan(src, start, end, src_w, src_h, prefilter="", title="", hook="", nice=()):
    """Look at the clip start..end of `src` and plan where to frame it, on the menu or panel that is open.
    `prefilter` is a crop applied first (the part of the video a style shows), src_w x src_h being the size after it,
    so the boxes are shares of that, not of the whole video. Returns the plan from build(), or None when there is
    nothing to plan: a vertical or square video, the AI not set up, no frames, or no panel found anywhere. The clip
    is then laid out as it would be without this step. Never an error: a clip is made with or without this."""
    if src_w / max(1, src_h) < MIN_ASPECT or not config.ai_ready():
        return None
    fps, nice = config.OUT_FPS, list(nice)
    try:
        frames = _gray_frames(src, start, end - start, prefilter, fps, nice)
        if not frames:
            return None
        diffs = [0.0] + [float(abs(b - a).mean()) for a, b in zip(frames, frames[1:])]
        ranges = stretches(diffs, fps)
        pictures = [_picture(src, start, (a + b) // 2, prefilter, fps, nice) for a, b in ranges]
        if not all(pictures):
            return None
        boxes = brain.look_for_panels(pictures, title=title, hook=hook)
    except Exception:  # noqa: BLE001 - a clip is made with or without this step
        return None
    if not any(_fit(b, src_w) for b in boxes):
        return None
    return build(ranges, boxes, src_w, src_h, fps)


def _px(p, box):
    """A box (shares of the frame) as whole, even pixels for ffmpeg's crop: (x, y, w, h), kept inside the picture."""
    sw, sh = p["w"], p["h"]
    w = min(sw, max(2, int(round(box["w"] * sw)) // 2 * 2))
    h = min(sh, max(2, int(round(box["h"] * sh)) // 2 * 2))
    x = min((sw - w) // 2 * 2, max(0, int(round(box["x"] * sw)) // 2 * 2))       # even, so the picture stays valid
    y = min((sh - h) // 2 * 2, max(0, int(round(box["y"] * sh)) // 2 * 2))       # even, even on a source of odd size
    return x, y, w, h


def _shown(p, box):
    """The size of the part of the video a stretch shows: the box, or the whole frame when it has none."""
    return _px(p, box)[2:] if box else (p["w"], p["h"])


def graph(p, prefilter="") -> str:
    """The ffmpeg filter that draws a plan: from [0:v] to [v0], ready for the captions. Each stretch is cut out of
    the video by its frame numbers and drawn over a blurred copy of itself, showing the box across the full width
    (or the whole frame, when it has no box). The stretches are joined again, so the sound stays in step. The
    framing changes with a hard cut: one encode, one filter, every frame kept."""
    fps = p["fps"]
    segs = p["segments"] or [{"a": 0, "b": p["frames"], "box": None}]     # no stretches: the whole frame, all the way
    n = len(segs)
    out = [f"[0:v]{prefilter}fps={fps},format=yuv420p" + (f",split={n}" + "".join(f"[s{i}]" for i in range(n)) if n > 1 else "[s0]")]
    for i, s in enumerate(segs):
        cut = f"[s{i}]trim=start_frame={s['a']}" + (f":end_frame={s['b']}" if i < n - 1 else "") + ",setpts=PTS-STARTPTS"
        if s["box"]:
            x, y, w, h = _px(p, s["box"])
            cut += f",crop={w}:{h}:{x}:{y}"
        sw, sh = _shown(p, s["box"])
        fg = min(render.H, max(2, int(round(render.W * sh / sw / 2)) * 2))
        out.append(f"{cut},split=2[a{i}][b{i}]")
        out.append(f"[a{i}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,"
                   f"scale={render.W}:{render.H},eq=brightness=-0.14:saturation=1.15[bg{i}]")
        out.append(f"[b{i}]scale={render.W}:{fg}:force_original_aspect_ratio=increase,crop={render.W}:{fg}[fg{i}]")
        out.append(f"[bg{i}][fg{i}]overlay=0:(H-h)/2,setsar=1[p{i}]")
    if n > 1:
        out.append("".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v0]")
        return ";".join(out) + ";"
    return ";".join(out).replace("[p0]", "[v0]") + ";"


def cap_places(p) -> list:
    """[(from second, to second, caption height)] for the captions. They sit where the blurred-fill look puts
    them for the part each stretch shows, so a viewer sees no difference in where the words are."""
    return [(s["a"] / p["fps"], s["b"] / p["fps"], render.geometry(*_shown(p, s["box"]), "blur")[3]) for s in p["segments"]]
