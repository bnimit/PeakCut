"""Framing on the menu: cutting a clip into stretches where the picture changes."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-framing-"); os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import framing, render   # noqa: E402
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
spiky = [0.0] * 3000
for i in range(40, 3000, 40):
    spiky[i] = 40.0                         # a real change every 40 frames: 74 of them, far more than the cap
got = framing.stretches(spiky, 30)
check("a very choppy clip is capped", len(got) <= framing.MAX_LOOKS, len(got))
check("a capped clip is still covered end to end, with no gap or overlap",
      got[0][0] == 0 and got[-1][1] == 3000 and all(p[1] == q[0] for p, q in zip(got, got[1:])), got)
long_calm = framing.stretches([0.0] * (180 * 30), 30)
check("a long calm clip is also capped, so a stretch there may be longer than MAX_HOLD",
      len(long_calm) <= framing.MAX_LOOKS and long_calm[-1][1] == 180 * 30, len(long_calm))

# turning the AI's boxes into a plan
full = {"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}
mid = {"x": 0.3, "y": 0.2, "w": 0.5, "h": 0.5}
p = framing.build([(0, 60), (60, 120)], [mid, mid], 1920, 1080, 30)
check("neighbouring stretches with the same answer become one", len(p["segments"]) == 1, p["segments"])
p = framing.build([(0, 60), (60, 120)], [mid, None], 1920, 1080, 30)
check("a stretch with no answer shows the whole frame", p["segments"][1]["box"] is None)
check("the stretches still cover every frame", p["segments"][-1]["b"] == 120 and p["frames"] == 120)
tiny = {"x": 0.4, "y": 0.4, "w": 0.04, "h": 0.04}
check("a box too small to be a panel is dropped", framing.build([(0, 60)], [tiny], 1920, 1080, 30)["segments"][0]["box"] is None)
check("a box over nearly the whole frame is nothing to zoom into", framing.build([(0, 60)], [full], 1920, 1080, 30)["segments"][0]["box"] is None)
narrow = {"x": 0.1, "y": 0.1, "w": 0.25, "h": 0.4}
got = framing.build([(0, 60)], [narrow], 1920, 1080, 30)["segments"][0]["box"]
check("a box too small for the source is widened, not zoomed into", got and got["w"] > narrow["w"], got)
check("the widened box still holds the panel",
      got["x"] <= narrow["x"] and got["x"] + got["w"] >= narrow["x"] + narrow["w"]
      and got["y"] <= narrow["y"] and got["y"] + got["h"] >= narrow["y"] + narrow["h"])
check("a bigger source allows the full zoom",
      framing.build([(0, 60)], [narrow], 3840, 2160, 30)["segments"][0]["box"]["w"] - narrow["w"] < 0.01)
check("nothing is enlarged past the sharp limit",
      render.W / (got["w"] * 1920) <= render.SLACK + 1e-9, render.W / (got["w"] * 1920))
edge = {"x": 0.85, "y": 0.0, "w": 0.15, "h": 0.3}
got = framing.build([(0, 60)], [edge], 1920, 1080, 30)["segments"][0]["box"]
check("a widened box at the edge stays inside the frame and holds the panel",
      got and got["x"] >= 0 and got["x"] + got["w"] <= 1.0 + 1e-9 and got["x"] <= edge["x"], got)

over = {"x": 0.9, "y": 0.1, "w": 0.3, "h": 0.4}
got = framing.build([(0, 60)], [over], 3840, 2160, 30)["segments"][0]["box"]
check("a box hanging off the frame is slid back inside", got and got["x"] + got["w"] <= 1.0 + 1e-9 and got["x"] >= 0, got)
check("a box with a negative corner is slid back inside",
      framing.build([(0, 60)], [{"x": -0.2, "y": -0.1, "w": 0.3, "h": 0.3}], 3840, 2160, 30)["segments"][0]["box"]["x"] == 0.0)
check("a box with a number that is not a number is dropped",
      framing.build([(0, 60)], [{"x": float("nan"), "y": 0.1, "w": 0.3, "h": 0.3}], 3840, 2160, 30)["segments"][0]["box"] is None)
for name, bad in (("missing a side", {"x": 0.1, "y": 0.1, "w": 0.3}), ("holding text", {"x": "a", "y": 0, "w": 0.3, "h": 0.3}),
                  ("holding nothing", {"x": None, "y": 0, "w": 0.3, "h": 0.3}), ("not a box at all", 5)):
    check(f"a box {name} shows the whole frame", framing.build([(0, 60)], [bad], 3840, 2160, 30)["segments"][0]["box"] is None)
p = framing.build([(0, 60), (60, 120), (120, 180)], [mid], 1920, 1080, 30)
check("stretches the AI gave no box for show the whole frame and are still covered",
      p["segments"][-1]["b"] == 180 and p["segments"][-1]["box"] is None and p["frames"] == 180, p["segments"])
tall = {"x": 0.4, "y": 0.1, "w": 0.1, "h": 0.8}
check("a tall narrow box that has to grow into the whole picture is dropped",
      framing.build([(0, 60)], [tall], 1920, 1080, 30)["segments"][0]["box"] is None)

# drawing the plan: a real video through the real graph
import subprocess   # noqa: E402


def run(plan, secs):
    out = subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc2=s=640x360:r=30:d={secs}", "-filter_complex",
                          framing.graph(plan).rstrip(";"), "-map", "[v0]", "-f", "framecrc", "-"], capture_output=True, text=True, timeout=600)
    return out, [l for l in out.stdout.splitlines() if l and not l.startswith("#")]


box = {"x": 0.25, "y": 0.1, "w": 0.5, "h": 0.6}
plan3 = {"fps": 30, "frames": 90, "w": 640, "h": 360, "segments": [
    {"a": 0, "b": 30, "box": None}, {"a": 30, "b": 60, "box": box}, {"a": 60, "b": 90, "box": {"x": 0.1, "y": 0.2, "w": 0.3, "h": 0.4}}]}
out, fr = run(plan3, 3)
check("ffmpeg accepts the plan's graph", out.returncode == 0, out.stderr[-600:])
check("every frame comes out, so the sound stays in step", len(fr) == 90, len(fr))
check("the output is the short's own size", fr and fr[0].split(",")[-2].strip() == str(1080 * 1920 * 3 // 2), fr[:1])
one_seg = {"fps": 30, "frames": 60, "w": 640, "h": 360, "segments": [{"a": 0, "b": 60, "box": box}]}
check("one stretch does not become a concat", "concat" not in framing.graph(one_seg))
out, fr = run(one_seg, 2)
check("a single stretch renders every frame", out.returncode == 0 and len(fr) == 60, out.stderr[-600:])
check("a stretch with no box shows the whole width", "crop=" not in framing.graph(
    {**one_seg, "segments": [{"a": 0, "b": 60, "box": None}]}.copy()).split("crop=270")[0])
check("the captions move with the framing", len(framing.cap_places(plan3)) == len(plan3["segments"]))
check("captions sit where the blurred fill puts them",
      framing.cap_places(plan3)[0][2] == render.geometry(640, 360, "blur")[3], framing.cap_places(plan3))

print(f"\n{len(fails)} FAILED: {fails}" if fails else "\nALL PASS")
sys.exit(1 if fails else 0)
