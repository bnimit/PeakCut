"""Framing on the menu: cutting a clip into stretches where the picture changes.

A game opens a panel, a menu slides in, the streamer switches to another window: each of those is a moment when
the part of the screen worth looking at moves. This file finds those moments, so a later step can show one frame
of each stretch to an AI and ask where to look.

It does not reuse the camera-cut finder of studio/split.py: that one is tuned for podcast footage and only fires on
a very big change. A panel opening is a much smaller one, so this file has its own, lower bar.

Runs on the processor with plain arithmetic: free, no service, no AI."""
import math

from . import render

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
    except (KeyError, TypeError, ValueError):                  # the AI's answer is not to be trusted: a broken box is no box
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
