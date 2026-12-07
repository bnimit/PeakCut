"""Framing on the menu: cutting a clip into stretches where the picture changes."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-framing-"); os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import framing   # noqa: E402
fails = []


def check(n, ok, x=""):
    print(("PASS " if ok else "FAIL ") + n + (f"  {x}" if x and not ok else "")); ok or fails.append(n)


# a panel opening is a smaller jump than a camera cut: split.cuts' threshold of 14 misses it
d = [0.0] + [1.0] * 29 + [11.5] + [1.0] * 29 + [40.0] + [1.0] * 29
check("a change too small for a camera cut still starts a stretch",
      [a for a, b in framing.stretches(d, 30)] == [0, 30, 60], framing.stretches(d, 30))
check("every frame is covered", framing.stretches(d, 30)[-1][1] == len(d))
flat = [0.0] * (30 * 30)
check("a clip where nothing changes is still cut, so the model gets more than one look",
      all(b - a <= framing.MAX_HOLD * 30 for a, b in framing.stretches(flat, 30)))
d2 = [0.0] * 30 + [40.0] + [0.0] * 5 + [40.0] + [0.0] * 60
check("a stretch too short to see joins its neighbour",
      all(b - a >= framing.MIN_HOLD * 30 for a, b in framing.stretches(d2, 30)), framing.stretches(d2, 30))
check("a very choppy clip is capped", len(framing.stretches([40.0] * 3000, 30)) <= framing.MAX_LOOKS)

print(f"\n{len(fails)} FAILED: {fails}" if fails else "\nALL PASS")
sys.exit(1 if fails else 0)
