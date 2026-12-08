"""Framing on the menu: cutting a clip into stretches where the picture changes."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-framing-"); os.environ["DATABASE_URL"] = ""
sys.path.insert(0, ".")
from studio import auth, creators, ctx, db, framing, render, templates, tools   # noqa: E402,F401
db.init()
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
check("a long calm clip is shared out evenly, not one huge stretch and eleven short ones",
      max(b - a for a, b in long_calm) <= 2 * (180 * 30) / len(long_calm),
      sorted(b - a for a, b in long_calm))
cuts30 = [0.0] * (120 * 30)
for i in range(30 * 30, 120 * 30, 30 * 30):
    cuts30[i] = 40.0                        # a real change every 30 seconds, on a clip too long for a look each
got = framing.stretches(cuts30, 30)
check("a long clip with real changes in it is shared out evenly too",
      max(b - a for a, b in got) <= 2 * (120 * 30) / len(got), sorted(b - a for a, b in got))
check("and it still covers the clip end to end",
      got[0][0] == 0 and got[-1][1] == 120 * 30 and all(p[1] == q[0] for p, q in zip(got, got[1:])), got)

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
# a boundary the picture change finder did not make: two slightly different answers there are the model
# guessing, not a panel moving, so the framing must not cut on it
calm = framing.stretches([0.0] * (60 * 30), 30)
jitter = [{"x": 0.30 + 0.005 * i, "y": 0.18, "w": 0.34 + 0.008 * i, "h": 0.5} for i in range(len(calm))]
pc = framing.build(calm, jitter, 3840, 2160, 30, jumps=())      # nothing in this clip is a real change
check("on a clip where the picture never changed, the framing does not jump about",
      len(pc["segments"]) == 1 and pc["segments"][0]["b"] == 60 * 30, pc["segments"])
moved = framing.build([(0, 60), (60, 120)], [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.4},
                                             {"x": 0.5, "y": 0.1, "w": 0.3, "h": 0.4}], 3840, 2160, 30, jumps=(60,))
check("where the picture really did change, the framing still follows it", len(moved["segments"]) == 2, moved["segments"])
near = framing.build([(0, 60), (60, 120)], [{"x": 0.1, "y": 0.1, "w": 0.3, "h": 0.4},
                                            {"x": 0.11, "y": 0.1, "w": 0.3, "h": 0.4}], 3840, 2160, 30, jumps=(60,))
check("but a change that moves the box barely at all is still one stretch", len(near["segments"]) == 1, near["segments"])

# a panel that slides on a calm boundary: joined or not, the framing must hold both answers, never only the first
slid = framing.build([(0, 60), (60, 120)], [{"x": 0.05, "y": 0.1, "w": 0.3, "h": 0.4},
                                            {"x": 0.22, "y": 0.1, "w": 0.3, "h": 0.4}], 3840, 2160, 30, jumps=())
late = slid["segments"][-1]["box"]
check("a panel that slid while the picture stayed calm is not framed on where it used to be",
      late is None or (late["x"] <= 0.221 and late["x"] + late["w"] >= 0.519), slid["segments"])
check("...and every answer's panel is inside the framing of its own stretch",
      all(s["box"] is None or (s["box"]["x"] <= 0.051 and s["box"]["x"] + s["box"]["w"] >= 0.349)
          for s in slid["segments"][:1]), slid["segments"])
free = framing.build([(0, 60), (60, 120)], [{"x": 0.05, "y": 0.1, "w": 0.3, "h": 0.4},
                                            {"x": 0.22, "y": 0.1, "w": 0.3, "h": 0.4}], 3840, 2160, 30)
check("with nothing said about where the picture changed, a moved box is taken as a real change",
      len(free["segments"]) == 2, free["segments"])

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
standing_first = {"fps": 30, "frames": 60, "w": 1920, "h": 1080, "segments": [
    {"a": 0, "b": 30, "box": {"x": 0.3, "y": 0.04, "w": 0.32, "h": 0.9}}, {"a": 30, "b": 60, "box": None}]}
check("the heading goes above the first stretch's own picture, not above the whole frame",
      framing.hook_place(standing_first) == render.geometry(*framing._shown(standing_first, standing_first["segments"][0]["box"]), "blur")[2]
      != render.geometry(1920, 1080, "blur")[2], framing.hook_place(standing_first))
check("captions sit where the blurred fill puts them",
      framing.cap_places(plan3)[0][2] == render.geometry(640, 360, "blur")[3], framing.cap_places(plan3))

# a box that does not land on even pixels still crops to even ones, inside the picture
odd = {"x": 0.333, "y": 0.111, "w": 0.451, "h": 0.377}
for sw, sh in ((640, 360), (641, 361)):
    g = framing.graph({"fps": 30, "frames": 60, "w": sw, "h": sh, "segments": [{"a": 0, "b": 60, "box": odd}]})
    cw, ch, cx, cy = (int(v) for v in g.split("crop=")[1].split(",")[0].split(":"))
    check(f"a box that is not on even pixels crops to even ones ({sw}x{sh})",
          all(v % 2 == 0 for v in (cw, ch, cx, cy)) and cx + cw <= sw and cy + ch <= sh and cx >= 0 and cy >= 0, (cw, ch, cx, cy))
edge_box = {"x": 0.6, "y": 0.62, "w": 0.45, "h": 0.4}
g = framing.graph({"fps": 30, "frames": 60, "w": 641, "h": 361, "segments": [{"a": 0, "b": 60, "box": edge_box}]})
cw, ch, cx, cy = (int(v) for v in g.split("crop=")[1].split(",")[0].split(":"))
check("on a source with an odd size, a box against the far edge still starts on an even pixel",
      cx % 2 == 0 and cy % 2 == 0 and cx + cw <= 641 and cy + ch <= 361, (cw, ch, cx, cy))
check("a plan with no stretches still draws the whole frame",
      "[v0]" in framing.graph({"fps": 30, "frames": 60, "w": 640, "h": 360, "segments": []}))
check("a stretch with a box is cropped to it (160 across, 36 down, 320 by 216)",
      "crop=320:216:160:36" in framing.graph(one_seg), framing.graph(one_seg))
check("a box with a bit of the width gives the captions their place under the blurred fill",
      framing.cap_places(one_seg)[0][2] == 1504, framing.cap_places(one_seg))

# a panel taller than the short's own shape: widened, never cut off at the top and bottom
standing = {"x": 0.3, "y": 0.04, "w": 0.21, "h": 0.92}
p_tall = framing.build([(0, 60)], [standing], 3840, 2160, 30)
b = p_tall["segments"][0]["box"]
check("a panel taller than the short is widened, and still holds the whole panel",
      b and b["h"] >= standing["h"] - 1e-9 and b["y"] <= standing["y"] + 1e-9
      and b["x"] <= standing["x"] + 1e-9 and b["x"] + b["w"] >= standing["x"] + standing["w"] - 1e-9, b)
check("so the part shown is no taller than the short itself",
      b and b["h"] * 2160 * render.W <= b["w"] * 3840 * render.H + 1e-6, b)
sw, sh = framing._shown(p_tall, b)
fg = int(framing.graph(p_tall).split(f"[b0]scale={render.W}:")[1].split(":")[0])
check("drawing it keeps the panel's top and bottom: the picture is not cropped away",
      fg >= render.W * sh / sw - 2, (fg, render.W * sh / sw))

# the layout
look = templates.clean_look({"layout": "menu"})
check("the layout is offered everywhere a layout is named",
      "menu" in render.LAYOUTS and "menu" in templates.LAYOUTS and "menu" in templates.LAYOUT_NAMES
      and templates.LAYOUT_NAMES["menu"] == "Follow the menu" and look["layout"] == "menu")
check("it needs no more quality than a full frame", render.needed_height({**look, "layout": "menu"}) == render.needed_height({**look, "layout": "blur"}) == 1080)
check("with no plan it falls back to the full frame", render.geometry(1280, 720, "menu") == render.geometry(1280, 720, "blur"))
check("it puts no camera box on the clip", templates.clean_look({"layout": "menu", "cam": {"x": 0, "y": 0, "w": 100, "h": 40}})["cam"] is None)

def probe(path, what):
    return subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-count_frames", "-show_entries", f"stream={what}",
                           "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()

from pathlib import Path   # noqa: E402
vid = os.path.join(os.environ["PEAKCUT_DATA"], "game.mp4")
subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=1280x720:d=3:r=30", "-f", "lavfi", "-i", "sine=d=3",
                "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", vid], check=True)
render.install_fonts()
out = Path(os.environ["PEAKCUT_DATA"]) / "out"
made = {}
for lay in ("blur", "menu"):
    made[lay] = render.render_clip(Path(vid), out, lay, {"start": 0, "end": 2, "hook": "hi", "look": templates.clean_look({"layout": lay})}, [], 1280, 720)
check("a clip made with no AI set up still comes out", (out / "menu.mp4").stat().st_size > 10000, made)
check("it comes out as the full-frame layout does", made["menu"]["layout"] == "blur", made["menu"])
check("the same size and the same number of frames as a full frame",
      probe(out / "menu.mp4", "width,height") == probe(out / "blur.mp4", "width,height") == "1080,1920"
      and probe(out / "menu.mp4", "nb_read_frames") == probe(out / "blur.mp4", "nb_read_frames"),
      (probe(out / "menu.mp4", "nb_read_frames"), probe(out / "blur.mp4", "nb_read_frames")))

# with a plan, the clip is drawn from it, and the layout says so
fake = {"fps": 30, "frames": 60, "w": 1280, "h": 720, "segments": [{"a": 0, "b": 30, "box": None}, {"a": 30, "b": 60, "box": box}]}
_real = framing.plan
framing.plan = lambda *a, **k: fake
try:
    made2 = render.render_clip(Path(vid), out, "menu2", {"start": 0, "end": 2, "hook": "hi", "look": templates.clean_look({"layout": "menu"})}, [], 1280, 720)
finally:
    framing.plan = _real
def boom(*a, **k):
    raise RuntimeError("the AI fell over")
framing.plan = boom
try:
    made3 = render.render_clip(Path(vid), out, "menu3", {"start": 0, "end": 2, "hook": "hi", "look": templates.clean_look({"layout": "menu"})}, [], 1280, 720)
finally:
    framing.plan = _real
asked = []
framing.plan = lambda *a, **k: asked.append(1) or fake
try:
    made4 = render.render_clip(Path(vid), out, "menu4", {"start": 0, "end": 2, "hook": "hi", "look": templates.clean_look({"layout": "menu"})}, [], 1280, 720,
                               extras={"live": True})
finally:
    framing.plan = _real
check("a live clip is drawn as the full frame and the AI is never asked, even if its look says menu",
      made4["layout"] == "blur" and not asked, (made4, asked))
check("a plan that blows up still gives a full-frame clip", made3["layout"] == "blur" and (out / "menu3.mp4").stat().st_size > 10000, made3)
check("with a plan the clip is made from it", made2["layout"] == "menu" and (out / "menu2.mp4").stat().st_size > 10000, made2)
check("and it is the short's size, every frame kept",
      probe(out / "menu2.mp4", "width,height") == "1080,1920" and probe(out / "menu2.mp4", "nb_read_frames") == probe(out / "blur.mp4", "nb_read_frames"))

# a live recording cannot use it
u, _ = auth._create("menu@example.com", "M", password_hash="x")
with ctx.as_user(u.id):
    t = templates.add({"name": "Menu", "look": {"layout": "menu"}})
    def err(f, *a):
        try:
            f(*a)
        except ValueError as e:
            return str(e)
        return ""
    check("a streamer can be given the menu look, which their ordinary video clips use",
          err(creators._clean, {"template": t["id"]}) == "" and err(creators._clean, {"layout": "menu"}) == "",
          (err(creators._clean, {"template": t["id"]}), err(creators._clean, {"layout": "menu"})))
    # a creator on an account default of menu (the creator has no template of its own) still gets no menu live clips
    from studio import live   # noqa: E402
    templates.set_default(t["id"])
    cr = creators.create({"name": "Streamer"})
    st = creators.settings_for(cr)
    check("the account default really is the menu look here", st["look"]["layout"] == "menu", st["look"]["layout"])
    ses = live.Session({"id": "j9", "dir": os.environ["PEAKCUT_DATA"], "ai": {}, "clips": [], "source": {"name": "x", "url": "https://www.twitch.tv/x"},
                        "options": {}, "status": "live"}, cr)
    clip = {"start": 0, "end": 10}
    ses._add_clip(clip)
    check("a live clip gets the full frame instead, whichever way the look got there",
          clip["look"]["layout"] == "blur" and clip["layout"] == "blur", (clip.get("look") or {}).get("layout"))
    # a queued live clip can get a menu look after it was stored (restyle picks the account default again); the render
    # then still draws the full frame (made4 above), because jobs.py marks every live render as live
    from studio import jobs   # noqa: E402
    check("the look picked later for a live clip's creator is the menu look", templates.pick(None, cr)[1]["layout"] == "menu")
    templates.set_default("b-bounce")
    check("other looks are still fine", err(creators._clean, {"template": "b-bounce", "layout": "blur"}) == "")

print(f"\n{len(fails)} FAILED: {fails}" if fails else "\nALL PASS")
sys.exit(1 if fails else 0)
