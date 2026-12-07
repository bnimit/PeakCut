"""Asking the AI where the open menu or panel is: one call for the whole clip, a box (or nothing) for each picture.
The AI is stood in for, and so is "is the AI set up", so both states can be tried in one run."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-fr-"); os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import brain, config   # noqa: E402
fails = []


def check(n, ok, x=""):
    print(("PASS " if ok else "FAIL ") + n + (f"  {x}" if x and not ok else "")); ok or fails.append(n)


j = bytes([0xFF, 0xD8, 1, 2, 3])
calls, reply = [], {}


def fake(prompt, schema=None, purpose="", timeout=None, images=None, **k):
    calls.append({"prompt": prompt, "images": images, "schema": schema, "purpose": purpose})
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
      "Hunter pet" in calls[0]["prompt"] and "<" not in calls[0]["prompt"])
check("a box per picture comes back as shares of the frame",
      out[0] and abs(out[0]["w"] - 0.3) < 0.01 and abs(out[0]["h"] - 0.5) < 0.01
      and abs(out[0]["x"] - 0.2) < 0.01 and abs(out[0]["y"] - 0.1) < 0.01 and out[1] is None)
check("a short answer does not shift the pictures", len(out) == 3 and out[2] is None)
check("a long answer is cut to the pictures", len(brain.look_for_panels([j])) == 1)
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

print("\nALL PASS" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
