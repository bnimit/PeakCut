"""Framing on the menu: cutting a clip into stretches where the picture changes.

A game opens a panel, a menu slides in, the streamer switches to another window: each of those is a moment when
the part of the screen worth looking at moves. This file finds those moments, so a later step can show one frame
of each stretch to an AI and ask where to look.

It does not reuse the camera-cut finder of studio/split.py: that one is tuned for podcast footage and only fires on
a very big change. A panel opening is a much smaller one, so this file has its own, lower bar.

Runs on the processor with plain arithmetic: free, no service, no AI."""

JUMP = 8.0            # how big a change from the frame before starts a new stretch (a camera cut is over 14)
MAX_HOLD = 6.0        # seconds: a stretch this long is cut anyway, so the AI gets more than one look at a long scene
MIN_HOLD = 1.0        # seconds: a stretch shorter than this is too brief to look at and joins its neighbour
MAX_LOOKS = 8         # most stretches one clip is cut into; a very choppy clip joins the shortest ones past this
GAP = 4               # frames: two changes closer than this are one change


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
    starts where the picture changes, or after MAX_HOLD seconds even if it does not."""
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
    while len(parts) > MAX_LOOKS:           # a very choppy clip: the shortest stretches join their neighbours
        _join_shortest(parts)
    return parts
