# Menu-following framing Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A clip framed on the menu that is open, stretch by stretch, instead of on the middle of the frame.

**Architecture:** A new module `studio/framing.py` reads the clip's frames once, cuts it into stretches where the
picture changes, shows one frame per stretch to the AI in a single call, and returns a plan of boxes. A new
`framing.graph` turns that plan into one ffmpeg filter the same way `split.graph` does: split, trim, frame each
stretch, concat. A new layout opts into it; everything falls back to `blur`.

**Tech Stack:** Python 3.10+, numpy, ffmpeg (no OpenCV — unlike `split.py`, no faces are involved), the project's
own `ai`/`brain`/`usage` modules.

**Spec:** `docs/superpowers/specs/2026-12-07-menu-framing-design.md`

## Global Constraints

- Comments and messages are written in plain language for people who do not program (`AGENTS.md`).
- Text from videos reaches a prompt only through `brain._safe`, and AI text comes back through `brain._text`.
- A job must run start to finish with no AI configured. `config.ai_ready()` false must never raise out of this code.
- Nothing is enlarged more than `render.SLACK` (1.4) past the source's own pixels.
- Clips render in a short temporary folder; do not add new long paths.
- Tests are plain scripts using the `check(name, ok, extra)` helper, registered in `tests/run.py`'s `runs` list.
  Run `python tests/run.py` before and after any change to `studio/`.
- Live recordings are out of scope: the layout is refused on a live creator.

## Review Focus

1. **No AI configured.** `framing.plan` must return `None` without raising, and the clip must come out byte-for-byte
   as `blur` does today. Test in Task 4.
2. **Source too small for the box.** A box a quarter of the frame wide on a 1080p source would need 2160p. The plan
   must widen the box until it is within `SLACK` rather than zoom and go soft. Test in Task 2.
3. **The model answers for some stretches and not others.** Stretches with no usable box are shown whole, and the
   clip still renders. Test in Task 2.
4. **One stretch only.** A clip where nothing changes produces a single segment; the graph must not emit a
   `concat` with `n=1`, which ffmpeg rejects. Test in Task 5.
5. **A template that already sets `game_src`.** The prefilter crops before the plan is made, so boxes are shares of
   the already-cropped frame and must not be re-applied to the full source. Test in Task 4.

---

### Task 1: Stretch boundaries

**Files:**
- Create: `studio/framing.py`
- Test: `tests/test_framing.py`

**Interfaces:**
- Produces: `framing.stretches(diffs: list[float], fps: int) -> list[tuple[int, int]]` — frame ranges `[a, b)`
  covering every frame, `b` of the last being `len(diffs)`.
- Produces: module constants `JUMP` (how big a frame difference starts a stretch), `MAX_HOLD` (seconds a stretch
  may run before it is cut anyway), `MIN_HOLD` (seconds; a shorter stretch joins its neighbour), `MAX_LOOKS`.

- [ ] **Step 1: Write the failing tests**

```python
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
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: FAIL — no module named framing.

- [ ] **Step 3: Implement `stretches` in `studio/framing.py`**

Same shape as `split.cuts` (a jump that is large and far larger than the movement around it), with this module's
own, lower `JUMP`, plus two rules `split.cuts` has no need of: cut anyway after `MAX_HOLD` seconds, and join a
stretch shorter than `MIN_HOLD` to its neighbour. Past `MAX_LOOKS` stretches, join the shortest ones until it fits,
the way `split.build` does for `MAX_SEGMENTS`.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: every line PASS.

- [ ] **Step 5: Commit**

```bash
git add studio/framing.py tests/test_framing.py
git commit -m "Cut a clip into stretches where the picture changes"
```

---

### Task 2: Boxes into a plan

**Files:**
- Modify: `studio/framing.py`
- Test: `tests/test_framing.py`

**Interfaces:**
- Consumes: `framing.stretches` from Task 1.
- Produces: `framing.build(ranges: list[tuple[int, int]], boxes: list[dict | None], src_w: int, src_h: int,
  fps: int) -> dict` — `{"fps", "frames", "w", "h", "segments": [{"a", "b", "box"}]}`, `box` being
  `{"x", "y", "w", "h"}` as shares of the frame, or `None` for "show the whole frame". Same shape as
  `split.plan`'s return, minus `mode`, which this layout does not have.

- [ ] **Step 1: Write the failing tests**

```python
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
      got["x"] <= narrow["x"] and got["x"] + got["w"] >= narrow["x"] + narrow["w"])
check("a bigger source allows the full zoom",
      framing.build([(0, 60)], [narrow], 3840, 2160, 30)["segments"][0]["box"]["w"] - narrow["w"] < 0.01)
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: FAIL on the `build` lines.

- [ ] **Step 3: Implement `build` in `studio/framing.py`**

Drop a box narrower or shorter than `MIN_BOX` of the frame, or covering more than `MAX_BOX` of it. For a box that
survives, the zoom needed is `render.W / (box["w"] * src_w)`; while that is more than
`render.SLACK`, grow the box about its own centre, clamped to the frame, until it is within. Merge neighbouring
segments whose boxes agree within `SAME` on every edge. Add a `box` of `None` where there is nothing.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: every line PASS.

- [ ] **Step 5: Commit**

```bash
git add studio/framing.py tests/test_framing.py
git commit -m "Turn the AI's boxes into a framing plan the source can carry"
```

---

### Task 3: Asking the model

**Files:**
- Modify: `studio/brain.py`
- Test: `tests/test_framing_ai.py`

**Interfaces:**
- Produces: `brain.look_for_panels(jpegs: list[bytes], title: str = "", hook: str = "", timeout=None) -> list[dict | None]`
  — one entry per picture, `{"x", "y", "w", "h"}` as shares of the frame (0-1) or `None`. Always the same length as
  `jpegs`. Returns all `None` when the AI is not set up or does not understand.

- [ ] **Step 1: Write the failing test**

Stand the AI in exactly as `tests/test_facecam_ai.py` does, but on `brain.ask_ai` rather than `ai.see`.

```python
check("the pictures all go in one call", len(calls) == 1 and len(calls[0]["images"]) == 3)
check("the clip's own words go with them, cleaned",
      "Hunter pet" in calls[0]["prompt"] and "<" not in calls[0]["prompt"])
check("a box per picture comes back as shares of the frame",
      out[0] and abs(out[0]["w"] - 0.3) < 0.01 and out[1] is None)
check("a short answer does not shift the pictures", len(brain.look_for_panels([j, j, j])) == 3)
check("no AI is not a failure", brain.look_for_panels([j]) == [None])   # with config.ai_ready() false
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing_ai.py`
Expected: FAIL — `brain` has no attribute `look_for_panels`.

- [ ] **Step 3: Implement `look_for_panels` in `studio/brain.py`**

A module-level prompt constant next to `FACE_CAM`, in its plain style: the pictures are moments from one short,
in order; for each, where is the menu, panel or window the clip is talking about, or nothing if the clip is not
about one. The clip's title and hook go in through `_safe`. Call `ask_ai(prompt, schema=..., images=[(jpeg,
"image/jpeg"), ...], purpose="Framing: one look per stretch")` with a schema of an array of
`{"picture": INTEGER, "found": BOOLEAN, "box_2d": ARRAY of 4 INTEGER}`, matching the 0-1000 convention
`facecam.find_ai` already uses. Pad or trim the answer to the number of pictures. Record tokens with
`usage.record` as `look_for_facecam` does. Any exception returns all `None`.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing_ai.py`
Expected: every line PASS.

- [ ] **Step 5: Commit**

```bash
git add studio/brain.py tests/test_framing_ai.py
git commit -m "Ask the AI where the menu is, one call for the whole clip"
```

---

### Task 4: The plan, end to end

**Files:**
- Modify: `studio/framing.py`
- Test: `tests/test_framing_ai.py`

**Interfaces:**
- Consumes: `framing.stretches`, `framing.build`, `brain.look_for_panels`.
- Produces: `framing.plan(src, start: float, end: float, src_w: int, src_h: int, prefilter: str = "", title: str = "",
  hook: str = "", nice=()) -> dict | None` — the plan from `build`, or `None` when there is nothing to plan.

- [ ] **Step 1: Write the failing test**

Build a real test video with ffmpeg as `tests/test_facecam_ai.py` does, stand in `brain.look_for_panels`.

```python
check("no AI set up means no plan, and no error", framing.plan(vid, 0, 3, 1280, 720) is None)
check("a vertical video has nothing to plan", framing.plan(vid, 0, 3, 720, 1280) is None)
check("frame numbers line up with the render's own", p["fps"] == config.OUT_FPS and p["segments"][0]["a"] == 0)
check("the boxes are shares of what the prefilter left, not of the whole source",
      asked_sizes[-1] == (640, 720))   # with prefilter "crop=640:720:0:0,"
check("a model that says nothing gives no plan", framing.plan(vid, 0, 3, 1280, 720) is None)
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing_ai.py`
Expected: FAIL on the `plan` lines.

- [ ] **Step 3: Implement `plan` in `studio/framing.py`**

Mirror `split.plan`: return `None` when the source is not wider than tall (`split.MIN_ASPECT`) or when
`config.ai_ready()` is false. Read frames with the same `_read` approach `split.py` uses — same seek, same
prefilter, same fps — build `diffs` from 64x36 greyscale as `split.plan` does, get ranges from `stretches`, encode
the middle frame of each range as JPEG, call `brain.look_for_panels`, and pass the result to `build`. Return `None`
when every box came back `None`, so the caller falls back to `blur` rather than rendering a plan that does nothing.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing_ai.py`
Expected: every line PASS.

- [ ] **Step 5: Commit**

```bash
git add studio/framing.py tests/test_framing_ai.py
git commit -m "Plan a clip's framing from its own frames"
```

---

### Task 5: Drawing the plan

**Files:**
- Modify: `studio/framing.py`
- Test: `tests/test_framing.py`

**Interfaces:**
- Consumes: the plan from Task 4.
- Produces: `framing.graph(p: dict, prefilter: str = "") -> str` — ffmpeg filter from `[0:v]` to `[v0]`.
- Produces: `framing.cap_places(p: dict) -> list[tuple[float, float, int]]`, same shape as `split.cap_places`.

Note a correction to the design document: `split.graph`'s `fit` mode shows the whole frame, not a box, so it
cannot be reused as written. `framing.graph` is new code in `split.graph`'s shape.

- [ ] **Step 1: Write the failing tests**

Render a real three-second video through the graph, as `tests/test_split.py` does, and count frames.

```python
check("one stretch does not become a concat", "concat" not in framing.graph(one_seg_plan))
check("every frame comes out, so the sound stays in step", frames_out == frames_in)
check("the output is the short's own size", (w, h) == (1080, 1920))
check("a stretch with no box shows the whole width", "crop=" not in seg_filter_for(None))
check("the captions move with the framing", len(framing.cap_places(p)) == len(p["segments"]))
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: FAIL on the `graph` lines.

- [ ] **Step 3: Implement `graph` and `cap_places` in `studio/framing.py`**

Follow `split.graph` line for line: `split` into one stream per segment, `trim` by frame numbers with
`setpts=PTS-STARTPTS`, then `concat` only when there is more than one. Each segment draws the blurred-fill look
`render._filter`'s last branch draws — blurred background, the part shown across the full width, centred — with
`crop` to the segment's box first when it has one. Caption height per segment from `render.geometry`'s blurred-fill
value, so captions sit where they do today.

- [ ] **Step 4: Run to verify it passes**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: every line PASS.

- [ ] **Step 5: Commit**

```bash
git add studio/framing.py tests/test_framing.py
git commit -m "Draw a framing plan as one ffmpeg filter"
```

---

### Task 6: The layout

**Files:**
- Modify: `studio/render.py` (`LAYOUTS`, `geometry`, `needed_height`, `render_clip` around the podcast branch)
- Modify: `studio/templates.py` (`LAYOUTS`, `LAYOUT_NAMES`)
- Modify: `web/index.html` (`LAYOUT_SHORT`)
- Modify: `studio/creators.py` (refuse the layout on a live creator)
- Modify: `tests/run.py` (register both new test files)
- Test: `tests/test_framing.py`

**Interfaces:**
- Consumes: `framing.plan`, `framing.graph`, `framing.cap_places`.
- Produces: the layout key `"menu"`, named "Follow the menu" everywhere a layout is named.

- [ ] **Step 1: Write the failing tests**

```python
check("the layout is offered everywhere a layout is named",
      "menu" in render.LAYOUTS and "menu" in templates.LAYOUTS and "menu" in templates.LAYOUT_NAMES)
check("it needs no more quality than a full frame", render.needed_height({**look, "layout": "menu"}) == 1080)
check("with no plan it falls back to the full frame",
      render.geometry(1280, 720, "menu") == render.geometry(1280, 720, "blur"))
check("a clip made with no AI comes out the size a full frame does", (w, h) == (1080, 1920) and frames_out == frames_in)
check("a live creator cannot be set to it",
      _err(creators.save, {**live_creator, "template": menu_template}) == "That look is not for live recordings.")
```

- [ ] **Step 2: Run to verify it fails**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/test_framing.py`
Expected: FAIL — `"menu"` is not a layout.

- [ ] **Step 3: Wire the layout in**

In `render_clip`, beside the `podcast` branch: when `want == "menu"`, call `framing.plan(...)` with the clip's
`title` and `hook`; on `None`, fall back to `blur` exactly as `podcast` does. Use `framing.graph` for the video and
`framing.cap_places` for the caption heights. `geometry` and `needed_height` treat `"menu"` as `"blur"`, so the
quality fetched does not change. Add the name to both registries and to `LAYOUT_SHORT` in the page. In
`creators.py`, refuse the layout when the creator records live.

- [ ] **Step 4: Run the whole suite**

Run: `cd /Users/nimit/Documents/Projects/PeakCut && .venv/bin/python tests/run.py`
Expected: every test PASS, including the two new files.

- [ ] **Step 5: Commit**

```bash
git add studio/render.py studio/templates.py studio/creators.py web/index.html tests/
git commit -m "A layout that follows the menu on screen"
```
