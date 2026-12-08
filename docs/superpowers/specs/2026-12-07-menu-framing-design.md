# Framing a short on the menu, not the middle

## Why

A viewer called one of the channel's shorts AI slop, because the clip tells you to pick
things off a menu whose left edge is not in the shot. The clip was cut to the middle of a
16:9 frame, which keeps about a third of the width, and that third sliced the first letter
off every line of the list.

The immediate bleeding is stopped: the template now shows the whole screen, and the 57
clips that had not gone out yet were made again. But showing the whole screen is a
compromise. The picture sits in a band across the middle with blurred fill above and below,
and on a video that came in at 1920 wide the game ends up at 56% of its original size.
Small, but complete.

The right answer for a channel that explains things is neither of those. It is to show the
part of the screen the clip is talking about, big enough to read.

## What counts as done

- On a clip where a menu or panel is open, that panel spans the full width of the short
  while it is open, with blurred fill above and below, and is never cut off at any edge.
- When the panel closes, the framing goes back to showing everything.
- A clip with no menu in it comes out exactly as it does today.
- Nothing is ever enlarged past the point where it stays sharp (`render.SLACK`).

## Not doing

- Nothing is changed about clips already on YouTube. 145 of them are cropped and will stay
  cropped.
- No smooth push in and out. The framing changes on a cut.
- Not reading the words on the panel, or deciding what the panel means. Only where it is.
- Not changing what the existing layouts do.
- Not live recordings. See "Live" below.

## What would make this a failure even if it worked

- Framing that jumps about during a clip. One change that lands on the wrong frame looks
  worse than no change at all.
- A clip that fails to render, or takes much longer, because a menu could not be found.
- Needing an AI key to make a clip at all. Today a whole job runs without one and that has
  to stay true.
- A zoom that makes the text bigger and blurrier at the same time.

## What the code already does

Three pieces of this are written.

`look["game_src"]` in `studio/render.py:764` is a rectangle of the source, as shares of the
frame, and only that rectangle is shown. It is applied before any layout maths, so
everything downstream already works with it, and a plan composes on top of it. Today it is
drawn by hand in the template editor and is the same for every clip that template makes.

`studio/split.py` is the podcast layout. It reads the clip's frames once, decides who is on
screen shot by shot, and returns a plan: a list of stretches, each with frame numbers and
the part of the source to show. `split.graph` turns that plan into one ffmpeg filter —
split the stream, trim each copy to its stretch, frame each one its own way, concat back.
One encode, sound stays in step. `split.cap_places` moves the captions as the framing
changes, and its `fit` mode is already exactly the look this design wants: the part shown
across the full width, blurred fill above and below.

`studio/facecam.py` finds the webcam box, and `facecam.detect` is the pattern we agreed to
copy: measure first, then show frames to the AI, then measure the answer again before
believing it. It works with no AI configured, and a wrong answer from the model costs a
search rather than a broken clip.

`brain.ask_ai(images=[...], schema=...)` takes several pictures and a shape to answer in,
in one call. So one call can cover a whole clip.

## What the spikes found

**Stillness does not work.** `facecam.py` finds the webcam by looking for borders that stay
still while the game moves. Run over the complained-about clip, between 79% and 99% of the
frame is still in any given second, because the player is standing in a room doing nothing.
There is no motion signal to tell a menu from the wall behind it.

**There is almost always a panel.** A frame every four seconds shows a spellbook top right,
then the trainer window on the left, then a book across most of the frame. "Is a panel
open" is nearly always yes. The useful question is which one the clip is about.

**The free cut detector half works.** `split.cuts` over the same clip finds four cuts:
98.6s (the trainer window opening), 111.2s (the book opening), 129.4s (the book closing)
and 136.2s. Three of the four are panel changes, which is the good news. The bad news is
that it missed the spellbook appearing around 96s — that frame differs by 11.5 and the
threshold is 14 — and the trainer window only just cleared it, at 14.4. `split.cuts` is
tuned for camera cuts in podcast footage, and a panel opening over a still scene is a
smaller event than a camera cut.

So the cut detector is a good source of candidate boundaries and a bad source of all of
them. The design below does not rely on it catching everything.

## Approaches

**Measure the panel, then ask.** Build a panel finder — bright rectangle, long straight
borders — propose boxes, have the AI confirm. Rejected: the first spike showed the cheap
signal that works for a webcam does not transfer, so the finder would be new code written
against one game's art, and WoW's screen is full of rectangles that would all qualify.

**Ask about every second.** Sample a frame a second and ask the model where to look.
Rejected when it looked like fifty calls a clip; less clearly wrong now that pictures batch
into one call. Still rejected: fifty pictures in one call is a large call on every clip,
and most seconds are the same picture as the one before.

**Cut into stretches, then ask once about all of them.** (Chosen.) Find candidate
boundaries from frame differences, which is free, then show the model one frame per stretch
— all of them in a single call — and ask for each where the thing worth looking at is. A
clip of this length comes out at eight to ten stretches, so one call with ten pictures. The
boxes come from the thing that is actually good at saying "that is a trainer window" rather
than from a rule about rectangles.

## The shape of it

A new module, `studio/framing.py`, mirroring how `split.py` is built and what it returns.

It reads the clip's frames at low resolution the same way `split.plan` does, over the same
prefilter, so frame numbers line up with the render.

Boundaries come from the frame differences, with this module's own thresholds rather than
`split.cuts`' camera-cut ones — the spike says a panel opening is a smaller event than a
camera cut, and `split.py`'s tuning must not be disturbed for the podcast layout's sake.
Because a missed boundary is expected, stretches are also capped in length, so no stretch
runs longer than a few seconds without the model getting a look at it. Neighbouring
stretches that come back with the same answer are merged again afterwards, which puts the
cost of a missed boundary at one short stretch of slightly late framing rather than a whole
clip framed wrong.

One frame per stretch goes to a new function in `studio/brain.py`, in a single `ask_ai`
call with a schema, which returns a box per picture or nothing for that picture. The clip's
title and hook go with it as context, so the model can tell which panel the clip is about —
through `brain._safe`, like every other piece of text from a video.

The returned boxes are checked before use, and a stretch whose box fails the check is shown
whole rather than zoomed.

The plan comes back in the shape `split.plan` returns, and the graph is built the way
`split.graph` builds one, using its `fit` mode: the box across the full width with blurred
fill above and below. Captions follow `cap_places`, which needs one new entry.

A new entry in `LAYOUTS`, so this is something a template opts into rather than a change to
what `blur` does. The four creators keep what they have and can switch once it has been
seen to work on a clip or two.

In `render_clip`, this sits where the podcast branch sits: build the plan, and if there is
one, build the graph from it. If the plan comes back empty — no AI set up, the model said
nothing useful, the frames could not be read — fall back to `blur`, which is what the
podcast layout already does when its plan fails.

## Decisions

**Whole panel, blurred fill.** Nimit's call, from three options. A panel wider than it is
tall spans the short's full width with blurred bands above and below. Filling the screen
would crop a wide panel's left and right edges, which is the defect this work exists to
remove. A split screen with the menu on top was the third option and was not chosen.

**Stay at 1080p and cap the zoom.** Nimit's call. `needed_height` works out that a panel
half the frame wide is sharp at 1080p, a third of the frame wants 1440p, a quarter wants
2160p. Rather than download more for every video on a daily channel, the plan never zooms
past what stays sharp at the quality already fetched. Text comes out bigger than today, not
always as big as it could be. Downloads, disk and job time are unchanged.

**Live recordings are out of scope.** Live clips are capped at 1080 by `live.py:445`
regardless of what a style asks for, and the AI call would sit between "clip it" and the
clip existing. There are no live jobs on this install — all 48 are ordinary videos — so
nothing is lost today. The layout should refuse to be set on a live creator rather than
quietly behave differently.

**Text does reach the model, through `brain._safe`.** An earlier draft of this document said
pictures only. That was wrong, and it made the feature impossible: which panel matters is a
question about what the clip is saying, and that lives in the words. `_safe` is the
project's gate for untrusted text from videos, not a ban on using it.

**Hard cuts between framings**, because that is what `split.graph` does and smooth movement
means leaving the one-encode filter graph behind.

**Falling back to `blur` on any failure**, matching podcast.

## Left to whoever builds it

- The exact prompt and the schema. A box as shares of the frame per picture, with a way to
  say "nothing here worth zooming into" so a stretch can opt out.
- The thresholds: how big a frame difference starts a new stretch, how long a stretch may
  run before the model gets another look, how short one may be before it joins its
  neighbour, and how close two boxes must be to count as the same answer and merge.
  `split.py` uses one second and a cap of sixty stretches; the same shape of numbers is
  probably right here.
- The checks on a returned box: a box that is tiny, or nearly the whole frame, or that
  would need more enlargement than `SLACK` allows at the quality fetched, is dropped.
- A ceiling on pictures in one call, and what happens to a clip with more stretches than
  that.
- Tests, including one with no AI configured, which has to produce the same clip as today,
  and one that checks a plan never asks for more enlargement than the source can carry.
