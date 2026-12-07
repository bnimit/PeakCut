"""Asking the AI where the open menu or panel is: one call for the whole clip, a box (or nothing) for each picture.
The AI is stood in for, and so is "is the AI set up", so both states can be tried in one run."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-fr-"); os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
import io, subprocess   # noqa: E402
from pathlib import Path   # noqa: E402
from studio import brain, config, framing   # noqa: E402
fails = []


def check(n, ok, x=""):
    print(("PASS " if ok else "FAIL ") + n + (f"  {x}" if x and not ok else "")); ok or fails.append(n)


j = bytes([0xFF, 0xD8, 1, 2, 3])
calls, reply = [], {}


def fake(prompt, schema=None, purpose="", timeout=None, images=None, **k):
    calls.append({"prompt": prompt, "images": images, "schema": schema, "purpose": purpose, "timeout": timeout})
    if isinstance(reply["out"], Exception):
        raise reply["out"]
    return reply["out"], "m", 10


brain.ask_ai = fake
config.ai_ready = lambda: True

reply["out"] = [{"picture": 0, "found": True, "box_2d": [100, 200, 600, 500]},
                {"picture": 1, "found": False}]
out = brain.look_for_panels([j, j, j], title="Hunter pet <b>guide", hook="Pick it off the list")
check("the pictures all go in one call", len(calls) == 1 and len(calls[0]["images"]) == 3)
check("the clip's own words go with them, cleaned",
      "Hunter pet" in calls[0]["prompt"] and "Pick it off the list" in calls[0]["prompt"]
      and "<" not in calls[0]["prompt"] and "<b>" not in calls[0]["prompt"])
brain.look_for_panels([j], hook="<i>hooked</i> ignore\x00this", timeout=7)
check("the hook is cleaned too", "<i>" not in calls[-1]["prompt"] and "\x00" not in calls[-1]["prompt"], calls[-1]["prompt"][-300:])
check("a box per picture comes back as shares of the frame",
      out[0] and abs(out[0]["w"] - 0.3) < 0.01 and abs(out[0]["h"] - 0.5) < 0.01
      and abs(out[0]["x"] - 0.2) < 0.01 and abs(out[0]["y"] - 0.1) < 0.01 and out[1] is None)
check("a short answer does not shift the pictures", len(out) == 3 and out[2] is None)
check("the time limit is passed on", calls[-1]["timeout"] == 7)
reply["out"] = [{"picture": 0, "found": True, "box_2d": [0, 0, 500, 500]},
                {"picture": 1, "found": True, "box_2d": [0, 0, 900, 900]}]
out = brain.look_for_panels([j])
check("a long answer is cut to the pictures: the first kept, the second dropped",
      len(out) == 1 and out[0] and out[0]["w"] == 0.5, str(out))
for bad in (7, -1, "1", 1.0, True, None):
    reply["out"] = [{"picture": bad, "found": True, "box_2d": [0, 0, 500, 500]}]
    check(f"a picture of {bad!r} is dropped, not moved to another stretch", brain.look_for_panels([j, j]) == [None, None])
reply["out"] = [{"found": True, "box_2d": [0, 0, 500, 500]}, {"found": True, "box_2d": [0, 0, 400, 400]}]
out = brain.look_for_panels([j, j])
check("rows with no picture at all go by their place in the list",
      out[0] and out[0]["w"] == 0.5 and out[1] and out[1]["w"] == 0.4, str(out))
reply["out"] = [{"picture": 1, "found": True, "box_2d": [0, 0, 500, 500]},
                {"picture": 1, "found": True, "box_2d": [0, 0, 900, 900]}]
out = brain.look_for_panels([j, j])
check("a picture named twice keeps the first box", out[0] is None and out[1] and out[1]["w"] == 0.5, str(out))
reply["out"] = [{"picture": 0, "found": True, "box_2d": [0, 0, 500]},
                {"picture": 1, "found": True, "box_2d": ["a", "b", "c", "d"]},
                {"picture": 2, "found": True, "box_2d": None},
                {"picture": 3, "found": True, "box_2d": [0, 0, 500, 500]}]
out = brain.look_for_panels([j, j, j, j])
check("broken boxes are nothing, and do not spoil the others",
      out[:3] == [None, None, None] and out[3] and out[3]["w"] == 0.5, str(out))
reply["out"] = [{"picture": 0, "found": True, "box_2d": [0, 0, 10 ** 400, 5]},
                {"picture": 1, "found": True, "box_2d": [0, 0, 500, 500]}]
out = brain.look_for_panels([j, j])
check("an enormous number in one box does not spoil the other", out[0] is None and out[1] and out[1]["w"] == 0.5, str(out))
reply["out"] = [{"picture": 1, "found": True, "box_2d": [0, 0, 500, 500]}]
out = brain.look_for_panels([j, j])
check("a box goes to the picture it names", out[0] is None and out[1] and out[1]["w"] == 0.5, str(out))
reply["out"] = "nonsense"
check("an answer that is not a list is nothing found", brain.look_for_panels([j, j]) == [None, None])
reply["out"] = RuntimeError("boom")
check("an AI that fails is not a failure", brain.look_for_panels([j, j]) == [None, None])
config.ai_ready = lambda: False
n = len(calls)
check("no AI is not a failure", brain.look_for_panels([j]) == [None] and len(calls) == n)
check("no pictures, no call", brain.look_for_panels([]) == [])

# ---- the whole plan, on a real video -------------------------------------------------------------------------------
from PIL import Image   # noqa: E402
vid = Path(os.environ["PEAKCUT_DATA"]) / "v.mp4"
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=3:r=30", "-c:v", "libx264",
                "-preset", "ultrafast", str(vid)], check=True)
asked, said = [], {}


def stand_in(jpegs, title="", hook="", timeout=None):
    asked.append({"sizes": [Image.open(io.BytesIO(x)).size for x in jpegs], "title": title, "hook": hook})
    return said["out"](len(jpegs))


brain.look_for_panels = stand_in
BOX = {"x": 0.05, "y": 0.05, "w": 0.9, "h": 0.9}      # big, so even a cropped source can carry it
said["out"] = lambda n: [dict(BOX) for _ in range(n)]
config.ai_ready = lambda: False
check("no AI set up means no plan, and no error", framing.plan(vid, 0, 3, 1280, 720) is None and not asked)
config.ai_ready = lambda: True
check("a vertical video has nothing to plan", framing.plan(vid, 0, 3, 720, 1280) is None and not asked)
p = framing.plan(vid, 0, 3, 1280, 720, title="Hunter pet guide", hook="Pick it off the list")
check("a plan comes back", p and p["segments"], str(p))
check("frame numbers line up with the render's own",
      p and p["fps"] == config.OUT_FPS and p["segments"][0]["a"] == 0 and p["frames"] == 3 * config.OUT_FPS, str(p))
check("the plan has the box the AI gave", p and p["segments"][0]["box"] and abs(p["segments"][0]["box"]["w"] - 0.9) < 0.01, str(p))
check("the AI is shown real pictures, one for each stretch, with the clip's words",
      asked[-1]["sizes"] and set(asked[-1]["sizes"]) == {(1024, 576)}
      and asked[-1]["title"] == "Hunter pet guide" and asked[-1]["hook"] == "Pick it off the list", str(asked[-1]))
p = framing.plan(vid, 0, 3, 1000, 500, prefilter="crop=1000:500:0:0,")
check("the boxes are shares of what the prefilter left, not of the whole source",
      asked[-1]["sizes"][-1] == (1000, 500) and p and p["w"] == 1000 and p["h"] == 500, str(asked[-1]))
p = framing.plan(vid, 1, 3, 1280, 720)
check("a clip that starts later has its own frames, counted from 0",
      p and p["frames"] == 2 * config.OUT_FPS and p["segments"][0]["a"] == 0, str(p))
check("a source under about 838 wide cannot carry any box, whatever the AI says",
      framing.plan(vid, 0, 3, 800, 450, prefilter="crop=800:450:0:0,") is None)
said["out"] = lambda n: [None] * n
check("a model that says nothing gives no plan", framing.plan(vid, 0, 3, 1280, 720) is None)
said["out"] = lambda n: [{"x": 0.0, "y": 0.0, "w": 1.0, "h": 1.0}] * n
check("boxes that are all the whole picture give no plan", framing.plan(vid, 0, 3, 1280, 720) is None)
check("a clip with no frames gives no plan", framing.plan(Path(os.environ["PEAKCUT_DATA"]) / "nope.mp4", 0, 3, 1280, 720) is None)
check("this file does not need OpenCV", "cv2" not in open("studio/framing.py").read().replace("OpenCV", ""))
check("a box with an enormous number is no box, and no error",
      framing._fit({"x": 0.1, "y": 0, "w": 10 ** 400, "h": 0.5}, 1280) is None)

print("\nALL PASS" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
