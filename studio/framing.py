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
SAME_CALM = 0.08      # across a boundary where the picture did not change, boxes this far apart are still the same
                      # box: the frames either side look alike, so two different answers are the AI guessing, not a
                      # panel moving, and a framing change there would look like a mistake. Kept small, because
                      # where two answers are joined the framing has to hold both of them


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
    """Join the shortest stretch to its shorter neighbour, so the stretches stay about as long as each other.
    Joining it to the longer one instead would make the long one longer still, and on a long clip one stretch
    would end up swallowing most of it."""
    i = min(range(len(parts)), key=lambda k: parts[k][1] - parts[k][0])
    side = [k for k in (i - 1, i + 1) if 0 <= k < len(parts)]
    k = min(side, key=lambda k: parts[k][1] - parts[k][0])
    lo, hi = sorted((i, k))
    parts[lo:hi + 1] = [(parts[lo][0], parts[hi][1])]


def _pieces(parts, longest, budget) -> list:
    """How many pieces each stretch is cut into: as many as MAX_HOLD asks for, and when that is more looks than one
    clip is allowed, the looks are shared out by length instead, so no piece comes out much longer than another."""
    want = [-(-(b - a) // longest) for a, b in parts]
    if sum(want) <= budget:
        return want
    out = [1] * len(parts)
    while sum(out) < budget:                    # give the next look to whichever stretch has the longest pieces
        can = [k for k in range(len(parts)) if out[k] < want[k]]
        if not can:
            break
        k = max(can, key=lambda k: (parts[k][1] - parts[k][0]) / out[k])
        out[k] += 1
    return out


def stretches(diffs, fps, jumps=None) -> list:
    """The clip as stretches [(first frame, end frame)], the end not included, covering every frame. A stretch
    starts where the picture changes, and a calm one longer than MAX_HOLD seconds is cut into equal pieces. A clip
    with more than MAX_LOOKS stretches (very choppy, or simply long) has its shortest ones joined to a neighbour,
    and the looks left over are shared out by length, so no stretch comes out much longer than the rest."""
    total = len(diffs)
    if total == 0:
        return []
    edges = [0, *(list(jumps) if jumps is not None else _jumps(diffs)), total]
    parts = list(zip(edges, edges[1:]))
    while len(parts) > 1 and min(b - a for a, b in parts) < MIN_HOLD * fps:     # too brief to look at
        _join_shortest(parts)
    while len(parts) > MAX_LOOKS:           # too many changes to look at them all: the shortest ones join a neighbour
        _join_shortest(parts)
    longest = max(1, int(MAX_HOLD * fps))
    cut = []
    for (a, b), n in zip(parts, _pieces(parts, longest, MAX_LOOKS)):     # a long calm stretch is cut into equal pieces
        cut += [(a + (b - a) * k // n, a + (b - a) * (k + 1) // n) for k in range(n)]
    return cut


def _fit(box, src_w, src_h):
    """The box the AI pointed at, made fit to use: None if it is too small to be a panel or is the whole picture.
    A box the source is too small to show sharply is widened about its own middle (and kept inside the frame, as is any box), so
    it still holds the panel and nothing is enlarged past render.SLACK. A box taller than the short's own shape is
    widened the same way, so the panel's top and bottom are never cut off to make it fit."""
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
    wide = h * src_h * render.W / render.H / src_w        # how wide a box this tall has to be to have the short's shape
    if wide > w:                                          # taller than the short itself: widen it, so its top and
        cx = x + w / 2                                    # bottom are never cut off to make it fit
        w = min(1.0, wide)
        if w > MAX_BOX:                                   # it ends up the whole width: nothing to zoom into
            return None
        x = cx - w / 2
    if render.W / (w * src_w) > render.SLACK:                  # enlarged too much: take in more of the picture
        grow = render.W / (render.SLACK * src_w) / w
        cx, cy = x + w / 2, y + h / 2
        w, h = min(1.0, w * grow), min(1.0, h * grow)
        if w > MAX_BOX or h > MAX_BOX:                         # it ends up the whole picture: nothing to zoom into
            return None
        x, y = cx - w / 2, cy - h / 2
    x, y = min(max(x, 0.0), 1.0 - w), min(max(y, 0.0), 1.0 - h)     # a box hanging off the picture is slid back in
    return {"x": x, "y": y, "w": w, "h": h}


def _both(p, q, src_w, src_h):
    """One box holding both of these, ready to use, or None if there is no such box worth showing. Joining two
    stretches means one framing has to do for both, so it is the pair's own outline that is shown, never just the
    first one's: whichever panel moved, neither is cut off."""
    if p is None or q is None:
        return None
    x, y = min(p["x"], q["x"]), min(p["y"], q["y"])
    r, d = max(p["x"] + p["w"], q["x"] + q["w"]), max(p["y"] + p["h"], q["y"] + q["h"])
    return _fit({"x": x, "y": y, "w": r - x, "h": d - y}, src_w, src_h)


def _same(p, q, near=SAME) -> bool:
    if p is None or q is None:
        return p is q
    return all(abs(p[k] - q[k]) < near for k in ("x", "y", "w", "h"))


def build(ranges, boxes, src_w, src_h, fps, jumps=None) -> dict:
    """The plan from what the AI saw: one box (or None) for each stretch in `ranges`. A box of None shows the
    whole frame, and so is any stretch the AI gave no box for. Neighbouring stretches with the same box become one.
    `jumps` is the frames where the picture really changed: a stretch that starts anywhere else is held to the
    stretch before it unless its box is far away, because the framing should not change on a frame that looks the
    same as the one before it. Left out, every stretch is taken to start on a real change. Where two stretches are
    joined, the framing shown holds both their boxes, so a panel that did move is still not cut off."""
    boxes = list(boxes)[:len(ranges)]
    boxes += [None] * (len(ranges) - len(boxes))
    jumps = None if jumps is None else set(jumps)
    segs = []
    for (a, b), box in zip(ranges, boxes):
        box = _fit(box, src_w, src_h)
        last = segs[-1]["box"] if segs else None
        if segs and _same(last, box, SAME if jumps is None or a in jumps else SAME_CALM):
            held = last if last is None or _same(last, box) else _both(last, box, src_w, src_h)
            if held is not None or last is None:              # one framing can hold both answers: one stretch
                segs[-1]["b"], segs[-1]["box"] = b, held
                continue
        segs.append({"a": a, "b": b, "box": box})
    return {"fps": fps, "frames": ranges[-1][1] if ranges else 0, "w": src_w, "h": src_h, "segments": segs}


LOOK_W = 1024         # pixels: the widest picture shown to the AI (a smaller source is shown as it is)
FRAMES_WAIT = 300     # seconds to wait for the tiny grey copies of the clip before giving up on this step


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
        raw = p.communicate(timeout=FRAMES_WAIT)[0]     # a deadline, so a stuck ffmpeg cannot hold up the whole queue
    except subprocess.TimeoutExpired:
        raw = b""
    finally:
        if p.poll() is None:
            p.kill()
            p.communicate()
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
        jumps = _jumps(diffs)
        ranges = stretches(diffs, fps, jumps)
        pictures = [_picture(src, start, (a + b) // 2, prefilter, fps, nice) for a, b in ranges]
        if not all(pictures):
            return None
        boxes = brain.look_for_panels(pictures, title=title, hook=hook)
        if not any(_fit(b, src_w, src_h) for b in boxes):
            return None
        return build(ranges, boxes, src_w, src_h, fps, jumps)
    except Exception:  # noqa: BLE001 - a clip is made with or without this step
        return None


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
        fg = min(render.H, max(2, int(render.W * sh / sw) // 2 * 2))      # never more than the picture itself holds
        out.append(f"{cut},split=2[a{i}][b{i}]")
        out.append(f"[a{i}]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=6:2,"
                   f"scale={render.W}:{render.H},eq=brightness=-0.14:saturation=1.15[bg{i}]")
        out.append(f"[b{i}]scale={render.W}:{fg}:force_original_aspect_ratio=increase,crop={render.W}:{fg}[fg{i}]")
        out.append(f"[bg{i}][fg{i}]overlay=0:(H-h)/2,setsar=1[p{i}]")
    if n > 1:
        out.append("".join(f"[p{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v0]")
        return ";".join(out) + ";"
    return ";".join(out).replace("[p0]", "[v0]") + ";"


def hook_place(p) -> int:
    """Where the heading goes: in the blurred band above the first stretch's picture, so it never lands on the
    panel. The heading is only on screen at the start of the clip, so the first stretch is the one that matters."""
    first = p["segments"][0]["box"] if p["segments"] else None
    return render.geometry(*_shown(p, first), "blur")[2]


def cap_places(p) -> list:
    """[(from second, to second, caption height)] for the captions. They sit where the blurred-fill look puts
    them for the part each stretch shows, so a viewer sees no difference in where the words are."""
    return [(s["a"] / p["fps"], s["b"] / p["fps"], render.geometry(*_shown(p, s["box"]), "blur")[3]) for s in p["segments"]]
