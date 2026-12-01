"""Post queue: decides when each finished clip goes to which account, posts it, and tracks views."""
import secrets
import threading
import time
from pathlib import Path

import json

from . import accounts, alerts, config, creators, ctx, jobs, live

_lock = threading.RLock()
_FILE = config.DATA_DIR / "posts.json"
try:
    _posts: list = json.loads(_FILE.read_text(encoding="utf-8")) if _FILE.exists() else []
except ValueError:
    _posts = []


def _mine() -> list:
    u = ctx.uid()
    return [p for p in _posts if p.get("user") == u]
OPEN = ("scheduled", "posting")


def _save():
    with _lock:
        tmp = _FILE.with_suffix(".tmp")
        tmp.write_text(json.dumps(_posts, indent=1), encoding="utf-8")
        tmp.replace(_FILE)


def forget(uid: str):
    """Drop everything queued or recorded for a deleted account, so nothing is posted or retried for it any more."""
    with _lock:
        for p in _posts:
            if p.get("user") == uid:
                p["status"] = "deleted"          # the posting loop may be holding this one already: it then skips it
        _posts[:] = [p for p in _posts if p.get("user") != uid]
        _save()


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t))


def _mirror(p):
    """Copy the post's state onto its clip so the clip card can show it.

    Held under the lock because clips of one video are posted at the same time now: reading the video, changing
    one clip and writing the whole thing back is only safe one at a time, or two clips finishing together would
    each save a copy that does not know about the other."""
    with _lock:
        job = jobs.get(p["job"])
        clip = next((c for c in job["clips"] if c["id"] == p["clip"]), None) if job else None
        if clip is not None:
            clip.setdefault("posts", {})[p["id"]] = {k: p.get(k) for k in (
                "account", "account_name", "platform", "status", "url", "due_at", "error", "processing")}
            jobs.save(job)


DAY_START, DAY_END = config.POST_START, config.POST_END    # posts go out between these hours


def _resolve_zone(name):
    """The timezone the posting hours are read in. Nothing set means this machine's own clock."""
    if not name:
        return None
    try:
        from zoneinfo import ZoneInfo
        return ZoneInfo(name)
    except Exception:  # noqa: BLE001
        # Not a timezone name, or this machine has no timezone database. Posting on this machine's clock is
        # better than not posting at all, so say so plainly and carry on.
        print(f"PEAKCUT_POST_TZ is not a timezone this machine knows: {name!r}. "
              f"Posting hours will follow this machine's clock instead.")
        return None


ZONE = _resolve_zone(config.POST_TZ)


def _there(t):
    """The wall clock where the viewers are. With no timezone set this is this machine's own clock."""
    from datetime import datetime
    return datetime.fromtimestamp(t, ZONE)


def _slot_day(t):
    """Which day a post belongs to where the viewers are, so a cap of six a day means six of their days.
    Kept apart from _day, which stays on this machine's clock because that is the one the dashboard shows you."""
    return _there(t).strftime("%Y-%m-%d")


def _at_hour(t, hour, tomorrow=False):
    """That hour of the clock where the viewers are, on their own day holding t, or on the day after it."""
    from datetime import timedelta
    d = _there(t) + timedelta(days=1 if tomorrow else 0)
    return d.replace(hour=hour, minute=0, second=0, microsecond=0).timestamp()


def _on_day(account_id, when) -> int:
    """How many posts this account already has on the day `when` falls in: waiting, due, or already up."""
    return sum(1 for p in _mine()
               if p["account"] == account_id and p["status"] in OPEN + ("posted",)
               and _slot_day(p.get("posted_at") or p["due_at"]) == _slot_day(when))


def room_today(account_id) -> int:
    """How many more posts the queue will put on this account today. Zero means the day is full.

    This is how a queue is spread out, so that a week of clips goes out at a steady few a day instead of
    all at once. It is not what keeps YouTube happy, and it does not hold back a post a person has asked
    for by hand: see burst_wait for the thing that actually gets refused.

    Nothing calls this any more now that "post now" no longer asks it for permission; _next_slot counts
    the day itself. It is kept because "how many more go out today" is a fair thing to want to know.
    """
    return max(0, accounts.limits(account_id)["daily_cap"] - _on_day(account_id, time.time()))


# ------------------------------------------------------------------ how fast a run of posts may go out
# What YouTube refuses is a burst, not a day's worth, and the records say so plainly. On 19 November ten
# videos went up between 12:35 and 12:43 and every one was accepted; seven more between 13:14 and 13:18
# all came back "The user has exceeded the number of videos they may upload". Three days later 33 videos
# went up across one day, 06:15 to 23:38, and 33 of 35 were accepted. So the day's total was never the
# thing being counted: seventeen inside three quarters of an hour was.
#
# An earlier note here blamed the daily limit and had the date and the counts wrong. It was written from
# memory rather than from the records, and the behaviour built on it made "post now" wait until the next
# day whenever the day's cap was used up, which is not what a person pressing it is asking for.
BURST_WINDOW_MIN = 60     # the stretch YouTube seems to count over
BURST_MAX = 6             # how many may go out inside it; ten in eight minutes was refused, so stay well under
BURST_GAP_MIN = 2         # and never two in the same breath


def _slots_used(account_id, upto):
    """When this account's posts went out, or are due to, oldest first, up to the moment `upto`."""
    return sorted((p.get("posted_at") or p["due_at"]) for p in _mine()
                  if p["account"] == account_id and p["status"] in OPEN + ("posted",)
                  and (p.get("posted_at") or p["due_at"]) <= upto)


def burst_wait(account_id, t=None) -> float:
    """The earliest moment a post may go out without bunching up. Usually right now.

    Two things can hold it: a couple of minutes after the one before, and a limit on how many may go
    out within the hour. Both are about the rush rather than the day, so what comes back is now, or a
    wait of minutes. It never defers to tomorrow.
    """
    t = time.time() if t is None else t
    # Each turn of this moves t forward to the next moment that might do, and a run of posts asked for one
    # after another needs one turn each. The count is only here so a surprise cannot spin for ever.
    for _ in range(500):
        window = [s for s in _slots_used(account_id, t) if s > t - BURST_WINDOW_MIN * 60]
        waits = []
        if window:
            waits.append(window[-1] + BURST_GAP_MIN * 60)          # a breath after the last one
        if len(window) >= BURST_MAX:
            waits.append(window[-BURST_MAX] + BURST_WINDOW_MIN * 60)  # until the oldest falls out of the hour
        nxt = max([w for w in waits if w > t], default=t)
        if nxt <= t:
            return t
        t = nxt
    return t


def _next_slot(account_id, gap_min, cap):
    """Earliest time that respects the gap between posts, the daily cap, and the hours people are awake.

    The gap alone used to decide this, so a day's posts could run off the end of the evening and carry on
    through the night: with a wide gap the fifth and sixth of the day landed at two and five in the morning.
    A slot outside the posting hours now waits for the next morning instead.

    "Awake" means where the viewers are, not where this machine is. Those are the same place until you set
    PEAKCUT_POST_TZ; a channel watched from another country would otherwise post all day into an empty feed."""
    mine = [p for p in _mine() if p["account"] == account_id and p["status"] in OPEN + ("posted",)]
    # no gap: as soon as it's made, whatever else is queued; with a gap: that long after the account's last post
    t = time.time() if not gap_min else max(time.time(), max((p.get("posted_at") or p["due_at"] for p in mine), default=0) + gap_min * 60)
    for _ in range(60):
        hour = _there(t).hour
        if hour < DAY_START:                 # the small hours: wait for this morning
            t = _at_hour(t, DAY_START)
            continue
        if hour >= DAY_END:                  # past the evening: wait for tomorrow morning
            t = _at_hour(t, DAY_START, tomorrow=True)
            continue
        if sum(1 for p in mine if _slot_day(p.get("posted_at") or p["due_at"]) == _slot_day(t)) < cap:
            break
        t = _at_hour(t, DAY_START, tomorrow=True)
    return t


MAX_AHEAD = 366 * 86400      # a post can be planned up to a year ahead


def _when(at) -> float:
    """A time picked by hand on the schedule: a Unix time, now or later (a minute's slack for a slow click)."""
    try:
        t = float(at)
    except (TypeError, ValueError):
        raise ValueError("Pick a date and time for this post.")
    if t != t or t < time.time() - 60:
        raise ValueError("That time has already passed. Pick a time from now on.")
    if t > time.time() + MAX_AHEAD:
        raise ValueError("Posts can be planned up to a year ahead.")
    return max(t, time.time())


def enqueue(job, clip, account_ids, now=False, at=None, day=None, gap_min=None, cap=None) -> list:
    # gap_min and cap are left as None by everything but a campaign's auto-post, which brings its own pace.
    # Otherwise they are the account's, read per account below: a channel shared by several creators has one
    # limit, and the platform counts the channel.
    at = None if now or at is None else _when(at)
    made = []
    with _lock:
        if day is not None and at is not None:  # added from a day on the calendar: that day's limit counts
            d0 = float(day)   # the limit is per platform: three a day means three on YouTube, three on Instagram, three on TikTok
            dcap = int(accounts.settings().get("day_limit", 3))
            want = {}
            for aid in account_ids:
                a = accounts.get(aid)
                if a:
                    want[a["platform"]] = want.get(a["platform"], 0) + 1
            for plat, n in want.items():
                used = sum(1 for p in _mine() if p["status"] in OPEN + ("posted",) and p.get("platform") == plat
                           and d0 <= (p.get("posted_at") or p["due_at"]) < d0 + 86400)
                if used + n > dcap:
                    name = {"youtube": "YouTube", "instagram": "Instagram", "tiktok": "TikTok"}.get(plat, plat)
                    raise ValueError(f"{name} already has {used} of {dcap} posts on this day. Pick another day for {name}.")
        for aid in account_ids:
            acc = accounts.get(aid)
            if not acc:
                continue
            if any(p["job"] == job["id"] and p["clip"] == clip["id"] and p["account"] == aid
                   and p["status"] in OPEN + ("posted",) for p in _mine()):
                continue  # never post the same clip to the same account twice
            # The pace is the account's, not the creator's: whoever's clip this is, it goes to one channel,
            # and the channel is what the platform counts. Asked for by a creator in a hurry, it still waits
            # its turn behind everyone else's posts to the same account.
            lim = accounts.limits(aid)
            # "Post now" means now. The day's cap is how a queue is spread out; it is not a veto on a post
            # somebody has asked for by hand, and answering "scheduled for Sunday evening" to a press of
            # Post now is not an answer to what was asked. What YouTube does refuse is a run of uploads
            # close together, so that is what still holds, and it holds for minutes, never until tomorrow.
            due = (burst_wait(aid) if now else at if at is not None
                   else _next_slot(aid, lim["post_gap_min"] if gap_min is None else gap_min,
                                   lim["daily_cap"] if cap is None else cap))
            p = {"id": secrets.token_hex(8), "user": ctx.uid(), "job": job["id"], "clip": clip["id"], "creator": job["creator"],
                 "account": aid, "account_name": acc["name"], "platform": acc["platform"], "status": "scheduled",
                 "due_at": due, "created": time.time(), "title": clip.get("title") or clip.get("hook") or "Clip",
                 "score": clip.get("score", 0), "tries": 0, "url": "", "remote_id": "", "error": None, "views": None,
                 "now": bool(now)}     # "Post now" was pressed: it goes out even while posting is paused
            _posts.append(p)
            made.append(p)
        _save()
    for p in made:
        _mirror(p)
    return made


def on_clip_ready(job, clip):
    """Called once when a clip first finishes rendering. A clip made for a campaign with auto-post on goes by the
    campaign's settings (from a video, an upload or a recording alike); otherwise by its streamer's auto-post."""
    e = creators.campaign(None, job.get("campaign")) if job.get("campaign") else None
    ap = (e or {}).get("autopost") or {}
    if e and e.get("ready", True) and ap.get("on") and ap.get("accounts"):
        if clip.get("score", 0) < ap["min_score"]:
            return  # includes hand-made clips (score 0): those wait for you to press Post
        mine = {a["id"] for a in accounts.list_accounts()}
        made = enqueue(job, clip, [a for a in ap["accounts"] if a in mine], gap_min=ap["gap_min"], cap=ap["cap"])
        if made and job.get("creator"):
            creators.log(job["creator"], f"{e['name']}: queued for {len(made)} account(s): {clip.get('title') or clip.get('hook')}")
        return
    c = creators.get(job["creator"])
    if not c or not c["autopost"] or not c["accounts"]:
        return
    if clip.get("score", 0) < c["post_min_score"]:
        return  # includes hand-made clips (score 0): those wait for you to press Post
    made = enqueue(job, clip, c["accounts"])
    if made:
        creators.log(c["id"], f"Queued for {len(made)} account(s): {clip.get('title') or clip.get('hook')}")


def _footer(creator, job) -> str:
    """The creator's own line, with {source} standing for whoever made the video this clip came from.

    A recording of a live stream, or a file somebody uploaded, has no such name. The line is then left out
    altogether rather than posted with a hole in it, so a credit never names nobody."""
    line = (creator.get("post_footer") or "").strip()
    if "{source}" not in line:
        return line
    who = ((job or {}).get("uploader") or "").strip()
    return line.replace("{source}", who) if who else ""


def _caption(clip, creator, job=None):
    # A description the person wrote themselves is posted as it is, without the AI's hashtags added to it, and
    # one that already ends with its hashtags does not get them twice.
    tags = "" if clip.get("fixed_description") or clip.get("hashtags_in_description") else " ".join("#" + h for h in clip.get("hashtags", []))
    return "\n\n".join(x for x in (clip.get("description", ""), tags, _footer(creator, job)) if x)


_yt_pause = [0.0]          # YouTube posts wait until this time (the app's daily allowance from Google is used up)

# When an account's sign-in has died, every clip for it waits instead of failing. This remembers which accounts
# we have already said that about, so the bell rings once rather than once a clip.
_told_signed_out: dict = {}

SIGNED_OUT_WAIT = 1800     # how long a clip waits before looking again to see whether the sign-in is back
SIGNED_OUT_GIVE_UP = 3 * 86400   # after three days of waiting, the clip is let go rather than waiting for ever


def _signed_out(err: str) -> bool:
    """Whether this is the account's sign-in having died rather than something that might work next time.

    A sign-in dies when the person takes PeakCut's access away, or when Google expires it on its own, which it
    does after seven days while the app is still in testing. Trying again in ten minutes cannot fix that: only
    pressing Connect can. So these are told apart from a bad line or a busy server, which trying again does fix.
    """
    low = err.lower()
    return ("invalid_grant" in low or "refreshing the youtube sign-in" in low
            or "this sign-in has expired" in low or "token has been expired or revoked" in low)


def _pacific_midnight() -> float:
    """The next midnight in California, when Google's daily API allowance resets."""
    from datetime import datetime, timedelta
    from zoneinfo import ZoneInfo
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return (now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)).timestamp()


def _post(p):
    if p.get("platform") == "youtube" and time.time() < _yt_pause[0]:
        p.update(due_at=_yt_pause[0] + 60)
        _save()
        return
    job = jobs.get(p["job"])
    clip = next((c for c in job["clips"] if c["id"] == p["clip"]), None) if job else None
    acc = accounts.get(p["account"])
    adopted = False          # true when a previous attempt had already put this clip up
    try:
        if clip and clip.get("status") in ("queued", "rendering"):
            # the clip is being made again with new changes: post the new version once it's ready
            p.update(status="scheduled", due_at=time.time() + 30)
            _save()
            return
        if not clip or clip.get("status") != "done":
            raise RuntimeError("The clip no longer exists or is not finished.")
        if not acc:
            raise RuntimeError("That account was disconnected.")
        path = Path(job["dir"]) / "clips" / clip["file"]
        creator = creators.get(job["creator"]) or dict(creators.DEFAULTS, name="clips")
        title, cap = clip.get("title") or clip.get("hook") or "Clip", _caption(clip, creator, job)
        if acc["platform"] == "youtube":
            # An attempt that failed may still have put the video up: the upload can go through and lose the
            # answer, and the question about it can be lost too. Look on the channel before sending it again.
            done = accounts.youtube_already_there(acc, title) if p.get("tries") else None
            # Two clips can end up with the same title. If some other post already claims that video, it is
            # that post's, not this one's, and this clip still has to go up.
            if done and any(q["remote_id"] == done[0] for q in _posts if q is not p and q.get("remote_id")):
                done = None
            if done:
                rid, url = done
                adopted = True
            else:
                rid, url = accounts.youtube_upload(acc, path, title, cap + "\n\n#Shorts", clip.get("hashtags", []), creator["privacy"])
        elif acc["platform"] == "instagram":
            rid, url = accounts.instagram_upload(acc, path, f"{title}\n\n{cap}", job["id"])
        elif acc["platform"] == "tiktok":
            rid, url = accounts.tiktok_upload(acc, path, f"{title}\n\n{cap}", creator["privacy"])
        else:
            raise RuntimeError("That kind of account is no longer supported.")
    except Exception as e:  # noqa: BLE001
        if "quotaExceeded" in str(e) or "dailyLimitExceeded" in str(e):
            # the app's own daily allowance from Google (every channel together) is used up: every YouTube post waits
            # until it resets (midnight Pacific time), then goes out in order. Nothing fails.
            _yt_pause[0] = _pacific_midnight()
            p.update(status="scheduled", due_at=_yt_pause[0] + 60,
                     error="YouTube's daily upload allowance is used up. It will post after it resets.")
            _save()
            _mirror(p)
            return
        if ("uploadLimitExceeded" in str(e) or "exceeded the number of videos" in str(e)) and p.get("waited", 0) < 3:
            # YouTube's own limit on how many videos this channel may upload in a day: trying again in 10 minutes
            # only fails again, so this clip waits for tomorrow (up to three days), and the card says why.
            p["waited"] = p.get("waited", 0) + 1
            lt = time.localtime(time.time() + 86400)
            p.update(status="scheduled", due_at=time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 9, 0, 0, 0, 0, -1)),
                     error="YouTube's daily upload limit for this channel was reached. It will post tomorrow.")
            _save()
            _mirror(p)
            return
        if _signed_out(str(e)) and acc and clip:
            # The account's sign-in has died. Trying again in ten minutes cannot help, and three tries later the
            # clip would be marked failed and lost - which is how a whole evening of clips was burned once, three
            # tries each, while the sign-in sat dead. So the clip waits instead, looks again every half hour, and
            # goes up by itself once Connect has been pressed. The bell rings once for the account, not once a clip.
            since = p.get("signed_out_since") or time.time()
            p.update(signed_out_since=since, status="scheduled", due_at=time.time() + SIGNED_OUT_WAIT,
                     error=f"{acc['name']} is signed out. Press Connect on it and this clip goes up by itself.")
            if time.time() - since < SIGNED_OUT_GIVE_UP:
                if not _told_signed_out.get(p["account"]):
                    _told_signed_out[p["account"]] = time.time()
                    creators.log(p["creator"], f"{p['account_name']} is signed out: its clips are waiting, not lost.")
                    alerts.notify(f"{p['account_name']} is signed out, so its clips are waiting. Press Connect on "
                                  f"the account and they go up by themselves.", kind="post")
                _save()
                _mirror(p)
                return
            # Three days of waiting is long enough that nobody is coming back for it.
            p["error"] = f"{acc['name']} stayed signed out for three days, so this clip was let go."
            p["status"] = "failed"
            creators.log(p["creator"], f"Post failed on {p['account_name']}: {p['error']}")
            alerts.notify(f"post failed on {p['account_name']} ({p['title']}): {p['error'][:200]}", kind="post")
            _save()
            _mirror(p)
            return
        p["tries"] += 1
        p["error"] = str(e)[-300:]
        if p["tries"] < 3 and clip and acc:
            p.update(status="scheduled", due_at=time.time() + 600)  # try again in 10 minutes
        else:
            p["status"] = "failed"
            creators.log(p["creator"], f"Post failed on {p['account_name']}: {p['error']}")
            alerts.notify(f"post failed on {p['account_name']} ({p['title']}): {p['error'][:200]}", kind="post")
    else:
        # Marked posted only once the video is really up, and outside the try on purpose: anything that goes
        # wrong from here on (writing the log, saving) must never send the clip a second time. It used to be
        # inside, so a failure after a good upload put the queue back to "waiting" and the clip went up twice.
        # The sign-in clearly works, so forget that this account was ever signed out: if it dies again later,
        # the bell should ring again rather than stay quiet because it already rang once.
        _told_signed_out.pop(p["account"], None)
        p.pop("signed_out_since", None)
        if acc["platform"] == "youtube":
            # The file is there, but YouTube still has to process it, and until it has, the link shows
            # "processing" and nobody can watch it. The post stays "posting" and _processing below turns it
            # into "posted" once YouTube says it is ready, or "failed" with YouTube's own reason.
            p.update(status="posting", processing=True, uploaded_at=time.time(), remote_id=rid, url=url, error=None)
        else:
            p.update(status="posted", posted_at=time.time(), remote_id=rid, url=url, error=None)
        try:
            creators.log(p["creator"], (f"Already on {acc['name']} from the last try, not sent again: {title}"
                                        if adopted else f"Posted to {acc['name']}: {title}"))
        except Exception:  # noqa: BLE001
            pass                      # the video is up; a log line is not worth risking a second copy over
    _save()
    _mirror(p)


POST_WORKERS = 3    # uploads happening at once; see _run


def _post_one(p):
    """One post, on a thread of its own, so a slow upload holds up only itself.

    _post deals with anything the upload itself can throw. This catches what is left: if saving or writing the
    clip card fails, the post would otherwise sit on "posting" for ever, which is how a clip goes quiet and
    nobody notices. It goes back in the queue instead."""
    try:
        with ctx.as_user(p["user"]):
            _post(p)
    except Exception as e:  # noqa: BLE001
        with _lock:
            if p["status"] == "posting":
                p.update(status="scheduled", due_at=time.time() + 600, error=str(e)[-300:])
                _save()


def _run():
    """Send out whatever is due, a few at a time.

    This used to upload one post at a time and wait for each. One slow upload then held up every other post
    behind it: six clips sent together went out over a quarter of an hour, and a single stuck upload stopped
    the queue completely. Each upload now gets its own thread, with a few at once rather than all of them, so
    one bad one costs only itself and the channel is not flooded either."""
    running = []
    while True:
        time.sleep(3)           # looked at often, so nine posts due at six all start at six
        running = [t for t in running if t.is_alive()]
        due = sorted((p for p in list(_posts)
                      if p["status"] == "scheduled" and p["due_at"] <= time.time() and p.get("user")),
                     key=lambda p: p["due_at"])            # oldest first, so nothing waits for ever
        for p in due:
            if len(running) >= POST_WORKERS:
                break
            try:
                with ctx.as_user(p["user"]):
                    if accounts.settings()["paused"] and not p.get("now"):
                        continue        # paused stops the queue; a clip you pressed "Post now" on still goes
                with _lock:
                    if p["status"] != "scheduled":          # already claimed by another pass
                        continue
                    p["status"] = "posting"
                    _save()        # saved, so the page shows it going out instead of looking like nothing happened
                t = threading.Thread(target=_post_one, args=(p,), daemon=True)
                t.start()
                running.append(t)
            except Exception:  # noqa: BLE001
                pass


PROCESSING_MAX = 3 * 3600      # YouTube is still busy after this long: counted as posted (the video is there)
REASONS = {"duplicate": "YouTube found it's the same as a video already on the channel.",
           "length": "YouTube says the video is too long.", "copyright": "YouTube rejected it for copyright.",
           "uploadAborted": "The upload stopped before it finished.", "tooSmall": "YouTube says the file is too small.",
           "codec": "YouTube couldn't read the video."}


def _processing():
    """Every 20 seconds: YouTube uploads still being processed by YouTube become posted once it's done, or failed
    (with YouTube's reason) if it turned them down."""
    while True:
        time.sleep(20)
        check_processing()


GONE_CHECK, _gone_at = 6 * 3600, [0.0]
# A video YouTube is still processing after three hours counts as posted (PROCESSING_MAX above), because it is
# nearly always a slow video rather than a broken one, and waiting longer than that tells nobody anything. But
# just occasionally YouTube never finishes at all: the post then sits there looking successful while nobody can
# watch it, and the only sign is that it gets no views. One did that for two and a half days before anyone
# noticed. So a day after it went up it is looked at once more, and if it still cannot be watched it stops
# counting as posted.
STUCK_MAX = 24 * 3600


def check_gone(days=14):
    """Every few hours: YouTube posts from the last two weeks that YouTube no longer has (deleted on the channel, or
    taken down) stop showing as posted, and say what happened. So do ones YouTube never finished processing."""
    recent = [p for p in list(_posts) if p.get("platform") == "youtube" and p["status"] == "posted" and p.get("remote_id")
              and p.get("user") and time.time() - float(p.get("posted_at") or 0) < days * 86400]
    changed = False
    for uid in {p["user"] for p in recent}:
        try:
            with ctx.as_user(uid):
                for aid in {p["account"] for p in recent if p["user"] == uid}:
                    acc = accounts.get(aid)
                    ps = [p for p in recent if p["user"] == uid and p["account"] == aid]
                    if not acc:
                        continue
                    states = accounts.youtube_states(acc, [p["remote_id"] for p in ps])
                    for p in ps:
                        state, why = states.get(p["remote_id"], ("processed", ""))
                        if state in ("deleted", "rejected"):
                            p.update(status="failed", removed=True, error=REASONS.get(why) or "This video is no longer on YouTube: it was deleted on the channel or taken down by YouTube.")
                            _mirror(p)
                            changed = True
                        elif state == "uploaded" and time.time() - float(p.get("uploaded_at") or p.get("posted_at") or 0) > STUCK_MAX:
                            msg = ("YouTube has been processing this for over a day and it still can't be watched. "
                                   "Delete it on the channel, then press Retry to put the clip up again.")
                            p.update(status="failed", error=msg)
                            creators.log(p["creator"], f"Post failed on {p['account_name']}: {msg}")
                            alerts.notify(f"post stuck on {p['account_name']} ({p.get('title', '')}): {msg}", kind="post")
                            _mirror(p)
                            changed = True
        except Exception:  # noqa: BLE001 - looked at again next time
            pass
    if changed:
        _save()


def check_processing():
    if time.time() - _gone_at[0] > GONE_CHECK:
        _gone_at[0] = time.time()
        try:
            check_gone()
        except Exception:  # noqa: BLE001
            pass
    """YouTube uploads still being processed: posted once YouTube is done, failed if it turned them down."""
    waiting = [p for p in list(_posts) if p["status"] == "posting" and p.get("processing") and p.get("user")]
    for uid in {p["user"] for p in waiting}:
        try:
            with ctx.as_user(uid):
                mine = [p for p in waiting if p["user"] == uid]
                for aid in {p["account"] for p in mine}:
                    acc = accounts.get(aid)
                    ps = [p for p in mine if p["account"] == aid]
                    if not acc:
                        for p in ps:
                            p.update(status="failed", processing=False, error="That account was disconnected.")
                            _mirror(p)
                        continue
                    states = accounts.youtube_states(acc, [p["remote_id"] for p in ps])
                    for p in ps:
                        state, why = states.get(p["remote_id"], ("uploaded", ""))
                        late = time.time() - p.get("uploaded_at", time.time()) > PROCESSING_MAX
                        if state == "processed" or (state == "uploaded" and late):
                            p.update(status="posted", processing=False, posted_at=time.time(), error=None)
                            creators.log(p["creator"], f"Posted to {p['account_name']}: {p.get('title', '')}")
                        elif state in ("failed", "rejected", "deleted"):
                            msg = REASONS.get(why) or ("The video was deleted on YouTube." if state == "deleted" else f"YouTube couldn't finish the video ({why or state}).")
                            p.update(status="failed", processing=False, error=msg)
                            creators.log(p["creator"], f"Post failed on {p['account_name']}: {msg}")
                            alerts.notify(f"post failed on {p['account_name']} ({p.get('title', '')}): {msg}", kind="post")
                        else:
                            continue
                        _mirror(p)
        except Exception:  # noqa: BLE001 - asked again in 20 seconds
            pass
    if waiting:
        _save()


def _stats_for(recent):
    for aid in {p["account"] for p in recent if p["platform"] == "youtube"}:
        acc = accounts.get(aid)
        if acc:
            views = accounts.youtube_views(acc, [p["remote_id"] for p in recent if p["account"] == aid])
            for p in recent:
                if p["account"] == aid and p["remote_id"] in views:
                    p["views"] = views[p["remote_id"]]
    for p in recent:
        acc = accounts.get(p["account"]) if p["platform"] == "instagram" else None
        if acc:
            v = accounts.instagram_views(acc, p["remote_id"])
            if v is not None:
                p["views"] = v


def _stats():
    while True:
        for uid in {p.get("user") for p in _posts if p.get("user")}:
            try:
                with ctx.as_user(uid):
                    _stats_for([p for p in _mine() if p["status"] == "posted" and time.time() - p["posted_at"] < 14 * 86400])
            except Exception:  # noqa: BLE001
                pass
        _save()
        time.sleep(1800)


def renamed(jid, cid, title: str):
    """A clip was given a new title: show it on the clip's rows in the schedule too.

    Only the ones still waiting. A post that has gone up, or is being sent right now, keeps the title it went
    up with, which is what is on YouTube: changing it here would make the schedule tell a lie about a video.
    """
    changed = []
    with _lock:
        for p in _posts:
            if p["job"] == jid and p["clip"] == cid and p["status"] == "scheduled":
                p["title"] = title or p["title"]
                changed.append(p)
        if changed:
            _save()
    for p in changed:
        _mirror(p)
    return len(changed)


def cancel(pid):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only posts that are still waiting can be cancelled.")
        p["status"] = "cancelled"
        _save()
    _mirror(p)


def retry(pid):
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] not in ("failed", "cancelled"):
            raise ValueError("Only failed or cancelled posts can be retried.")
        p.update(status="scheduled", due_at=time.time(), tries=0, error=None)
        _save()
    _mirror(p)


def move(pid, at):
    """Give a waiting post a new time, picked on the schedule. The gap and daily cap do not apply: the time was chosen."""
    t = _when(at)
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only posts that are still waiting can be moved.")
        p.update(due_at=t, waited=0)
        _save()
    _mirror(p)
    return _row(p, {})


def post_now(pid):
    """Send a waiting post straight away, even while posting is paused (the same as pressing Post now on a clip)."""
    with _lock:
        p = next((p for p in _mine() if p["id"] == pid), None)
        if not p or p["status"] != "scheduled":
            raise ValueError("Only posts that are still waiting can be posted now.")
        p.update(due_at=time.time(), now=True)
        _save()
    _mirror(p)


def waiting() -> int:
    """How many of the signed-in user's posts are still to go out: the count beside Schedule in the sidebar."""
    return sum(1 for p in _mine() if p["status"] in OPEN)


def posted() -> int:
    """How many of the signed-in user's posts have gone out: the sidebar turns its dot green when this grows."""
    return sum(1 for p in _mine() if p["status"] == "posted")


def _row(p, names) -> dict:
    """One post as the schedule shows it: never the owner's id, plus the clip's cover picture when it still exists."""
    r = {k: v for k, v in p.items() if k not in ("user", "remote_id", "tries", "waited")}
    r["creator_name"] = names.get(p.get("creator"), "")
    r["at"] = p.get("posted_at") if p["status"] == "posted" and p.get("posted_at") else p["due_at"]
    job = jobs.get(p["job"])
    clip = next((c for c in job["clips"] if c["id"] == p["clip"]), None) if job else None
    r["cover"] = f"/media/{job['id']}/{clip['cover']}?v={clip.get('version', 0)}" if clip and clip.get("cover") else ""
    r["clip_ok"] = bool(clip and clip.get("status") == "done")
    return r


def schedule(start, end) -> dict:
    """Every post of the signed-in user whose time falls in [start, end): waiting ones by when they go out, posted
    ones by when they went out. Cancelled ones are included so the page can show them when asked."""
    try:
        start, end = float(start), float(end)
    except (TypeError, ValueError):
        raise ValueError("Pick the days to show.")
    if not (start == start and end == end) or end <= start or end - start > 62 * 86400:
        raise ValueError("Show at most two months at a time.")
    names = {c["id"]: c["name"] for c in creators.all_creators()}
    rows = []
    for p in _mine():
        t = p.get("posted_at") if p["status"] == "posted" and p.get("posted_at") else p["due_at"]
        if start <= t < end:
            rows.append(_row(p, names))
    rows.sort(key=lambda r: r["at"])
    return {"posts": rows, "paused": accounts.settings()["paused"],
            "accounts": [{"id": a["id"], "platform": a["platform"], "name": a["name"]} for a in accounts.list_accounts()],
            "waiting": waiting(), "day_limit": int(accounts.settings().get("day_limit", 3))}


def overview() -> dict:
    today = _day(time.time())
    _posts = _mine()  # everything below is about the signed-in user only
    rows = []
    all_cs, all_js = creators.all_creators(), jobs.list_jobs()
    for c in all_cs:
        js = [j for j in all_js if j["creator"] == c["id"]]
        clips = [k for j in js for k in j["clips"] if k.get("status") == "done"]
        ps = [p for p in _posts if p["creator"] == c["id"]]
        views = sum(p["views"] or 0 for p in ps)
        rows.append({
            "id": c["id"], "name": c["name"],
            "state": "recording" if live.active_for(c["id"]) else "waiting" if c["auto_watch"] and c["channel"] else "idle",
            "autopost": c["autopost"] and bool(c["accounts"]),
            "clips_today": sum(1 for k in clips if _day(k.get("made_at", 0)) == today), "clips_total": len(clips),
            "posted_today": sum(1 for p in ps if p["status"] == "posted" and _day(p["posted_at"]) == today),
            "posted_total": sum(1 for p in ps if p["status"] == "posted"),
            "queued": sum(1 for p in ps if p["status"] in OPEN), "failed": sum(1 for p in ps if p["status"] == "failed"),
            "views": views, "earnings": round(views / 1000 * c["rate_per_1k"], 2)})
    names = {c["id"]: c["name"] for c in all_cs}
    queue = sorted((p for p in _posts if p["status"] in OPEN), key=lambda p: p["due_at"])
    done = sorted((p for p in _posts if p["status"] in ("posted", "failed")), key=lambda p: -(p.get("posted_at") or p["due_at"]))[:15]
    show = [{**{k: v for k, v in p.items() if k != "user"}, "creator_name": names.get(p["creator"], "")} for p in queue + done]
    # last 14 days, oldest first, for the home graph
    days = [_day(time.time() - 86400 * i) for i in range(13, -1, -1)]
    made, posted, views = {d: 0 for d in days}, {d: 0 for d in days}, {d: 0 for d in days}
    for j in all_js:
        for k in j["clips"]:
            d = _day(k.get("made_at") or j["created"])
            if k.get("status") == "done" and d in made:
                made[d] += 1
    for p in _posts:
        if p["status"] == "posted" and _day(p["posted_at"]) in posted:
            posted[_day(p["posted_at"])] += 1
            views[_day(p["posted_at"])] += p["views"] or 0
    daily = [{"day": d, "clips": made[d], "posted": posted[d], "views": views[d]} for d in days]
    return {"paused": accounts.settings()["paused"], "creators": rows, "posts": show, "daily": daily,
            "alerts": alerts.configured(), "recording": len(live.active_mine())}


def digest_text() -> str:
    o = overview()
    lines = ["PeakCut daily summary"]
    for r in o["creators"]:
        lines.append(f"- {r['name']}: {r['state']}, {r['clips_today']} clips today, {r['posted_today']} posted today, "
                     f"{r['queued']} waiting, {r['failed']} failed, {r['views']} views")
    if not o["creators"]:
        lines.append("No creators set up yet.")
    if o["paused"]:
        lines.append("Posting is paused.")
    return "\n".join(lines)


def start():
    with _lock:
        for p in _posts:
            if p["status"] == "posting" and not p.get("processing"):  # interrupted mid-upload last time
                # Not retried on its own: an upload stopped halfway may still have finished at the other end,
                # and retrying it blind would put the same clip up twice.
                p.update(status="failed", error="The studio closed during this upload. The clip may already be "
                                                "on the channel, so look there before posting it again.")
        _save()
    jobs.on_clip_ready.append(on_clip_ready)
    threading.Thread(target=_run, daemon=True).start()
    threading.Thread(target=_stats, daemon=True).start()
    threading.Thread(target=_processing, daemon=True).start()
    threading.Thread(target=alerts.digest_loop, args=(digest_text,), daemon=True).start()
    threading.Thread(target=alerts.keep_awake_loop,
                     args=(lambda: bool(live.active()) or any(p["status"] in OPEN for p in _posts),), daemon=True).start()
