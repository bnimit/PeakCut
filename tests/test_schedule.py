"""When a queued clip actually goes out.

Clips are not posted the moment they are made. Each account has a gap between posts and a cap on how many go
out in a day, so a batch is spread instead of dumped. The gap used to be the only thing deciding this, so a
day's posts could run off the end of the evening and keep going through the night: with a wide gap the fifth
and sixth of the day landed at two and five in the morning, when nobody is watching. Posts now wait for the
next morning rather than going out in the small hours.

Nothing here goes out to the internet and nothing is posted: only the times are worked out.

Runs against the code directly, with its own empty data folder."""
import os, sys, tempfile, time
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-schedule-")
# The checks below are written in this machine's own clock, so they must not pick up a viewers' timezone out of
# whoever's .env this is running on. The viewers'-timezone checks at the bottom set the zone themselves.
os.environ.update(PEAKCUT_POST_TZ="", PEAKCUT_POST_START="9", PEAKCUT_POST_END="22")
sys.path.insert(0, ".")
from studio import posting
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)


ACC = "yt_test"
DAY = "2026-11-22"


def at(hhmm, day=DAY):
    """A time on a given day, from "14:30"."""
    h, m = (int(x) for x in hhmm.split(":"))
    y, mo, d = (int(x) for x in day.split("-"))
    return time.mktime((y, mo, d, h, m, 0, 0, 0, -1))


def given(times, now, cap=6, gap=150):
    """Pretend these posts are already on the books, and ask when the next one would go out."""
    posting._posts[:] = [{"id": "p%d" % i, "user": "u_local", "account": ACC, "status": "posted",
                          "due_at": t, "posted_at": t} for i, t in enumerate(times)]
    posting._mine = lambda: list(posting._posts)
    posting.time.time = lambda: now
    return posting._next_slot(ACC, gap, cap)


def when(t):
    return time.strftime("%Y-%m-%d %H:%M", time.localtime(t))


# ---- the gap is kept
check("the first post of an empty queue goes out now", when(given([], at("10:00"))), DAY + " 10:00")
check("the next one waits the gap", when(given([at("10:00")], at("10:00"))), DAY + " 12:30")

# ---- the evening is the end of the day, not the start of the night
#      09:00 + five gaps of 150 minutes reaches 21:30, and the one after that must not be 00:00.
day = [at(h) for h in ("09:00", "11:30", "14:00", "16:30", "19:00", "21:30")]
got = given(day[:6], at("21:30"), cap=8)       # a cap high enough that only the hours can push it
check("the post after the last evening slot waits for the morning", when(got), "2026-11-23 09:00")
check("nothing is ever scheduled in the small hours",
      all(not (0 <= time.localtime(given(day[:n], at("09:00"), cap=20)).tm_hour < 9) for n in range(1, 7)), True)

# ---- a full day rolls over, as it always did
check("a day at its cap rolls to the next morning",
      when(given(day, at("09:00"), cap=6)), "2026-11-23 09:00")
check("a day one short of its cap does not roll",
      when(given(day[:5], at("19:00"), cap=6)), DAY + " 21:30")

# ---- asking in the middle of the night does not post in the middle of the night
check("a queue asked at 3am waits for 9am", when(given([], at("03:00"))), DAY + " 09:00")
check("a queue asked at 23:00 waits for the next morning", when(given([], at("23:00"))), "2026-11-23 09:00")

# ---- a whole batch, which is what this is really for
posting._posts[:] = []
posting._mine = lambda: list(posting._posts)
now = at("09:00")
posting.time.time = lambda: now
out = []
for _ in range(14):
    t = posting._next_slot(ACC, 150, 6)
    out.append(t)
    posting._posts.append({"id": "x%d" % len(out), "user": "u_local", "account": ACC, "status": "scheduled",
                           "due_at": t, "posted_at": None})
hours = [time.localtime(t).tm_hour for t in out]
check("a batch of 14 never lands outside the posting hours",
      all(posting.DAY_START <= h < posting.DAY_END for h in hours), True)
check("a batch of 14 spreads over three days", len({posting._day(t) for t in out}), 3)
check("the first day takes six of them",
      sum(1 for t in out if posting._day(t) == posting._day(out[0])), 6)
check("each day starts at nine",
      {time.strftime("%H:%M", time.localtime(t)) for t in out if posting._day(t) != posting._day(out[0])}
      >= {"09:00"}, True)

# ---- the hours belong to the viewers, not to the machine
#      A channel run from India for an American audience used to post all through the American night: 09:00 in
#      India is 22:30 the evening before in New York. Naming the viewers' timezone moves the whole window there.
from datetime import datetime
try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:  # noqa: BLE001
    ET = None      # a machine with no timezone database: these checks cannot run, the rest still can

check("no timezone set means this machine's own clock", posting._resolve_zone(""), None)
check("a name that is not a timezone falls back to this machine's clock", posting._resolve_zone("Nowhere/Fake"), None)

if ET is None:
    print("(no timezone database on this machine, so the viewers'-timezone checks were skipped)")
else:
    check("a real timezone name is used", posting._resolve_zone("America/New_York") is not None, True)
    posting.ZONE = ET

    def et(hhmm, day="2026-11-22"):
        h, m = (int(x) for x in hhmm.split(":"))
        y, mo, d = (int(x) for x in day.split("-"))
        return datetime(y, mo, d, h, m, tzinfo=ET).timestamp()

    def et_when(t):
        return datetime.fromtimestamp(t, ET).strftime("%Y-%m-%d %H:%M")

    check("the middle of the night where the viewers are waits for their morning",
          et_when(given([], et("03:00"))), "2026-11-22 09:00")
    check("after the evening where the viewers are, it waits for their next morning",
          et_when(given([], et("23:00"))), "2026-11-23 09:00")
    check("the middle of their afternoon is posted straight away",
          et_when(given([], et("14:00"))), "2026-11-22 14:00")

    posting._posts[:] = []
    posting._mine = lambda: list(posting._posts)
    now = et("09:00")
    posting.time.time = lambda: now
    out = []
    for _ in range(14):
        t = posting._next_slot(ACC, 150, 6)
        out.append(t)
        posting._posts.append({"id": "z%d" % len(out), "user": "u_local", "account": ACC, "status": "scheduled",
                               "due_at": t, "posted_at": None})
    hrs = [datetime.fromtimestamp(t, ET).hour for t in out]
    check("a batch of 14 stays inside the hours where the viewers are",
          all(posting.DAY_START <= h < posting.DAY_END for h in hrs), True)
    check("none of the 14 lands in the viewers' small hours", all(not (0 <= h < 9) for h in hrs), True)
    check("six land on the viewers' first day",
          sum(1 for t in out if posting._slot_day(t) == posting._slot_day(out[0])), 6)
    check("the first one is nine in the morning where the viewers are", et_when(out[0]), "2026-11-22 09:00")
    check("each later day starts at nine where the viewers are",
          {datetime.fromtimestamp(t, ET).strftime("%H:%M") for t in out
           if posting._slot_day(t) != posting._slot_day(out[0])} >= {"09:00"}, True)
    posting.ZONE = None


# ---- "post now" skips the wait, not the day's cap
# A run of "post now" once put twelve videos up in a day, eight of them inside one hour. YouTube refused
# seven of them outright for going over its own daily limit ("the user has exceeded the number of videos
# they may upload") and left three more sitting in processing for a day, watchable by nobody. The cap is
# what keeps us well under YouTube's, so it has to hold for every way of posting, "now" included.
from studio import accounts as _accounts, creators as _creators, ctx as _ctx  # noqa: E402

posting.ZONE = None
CAP, GAP = 6, 150
full_day = [at(h) for h in ("09:00", "11:30", "14:00", "16:30", "19:00", "21:30")]


def books(times, now):
    posting._posts[:] = [{"id": "p%d" % i, "user": "u_local", "account": ACC, "status": "posted",
                          "job": "old", "clip": "c%d" % i, "due_at": t, "posted_at": t}
                         for i, t in enumerate(times)]
    posting._mine = lambda: list(posting._posts)
    posting.time.time = lambda: now


def account(limits=None):
    """Pretend the Gaming Clips account is connected, with or without limits of its own set."""
    a = {"id": ACC, "name": "Gaming Clips", "platform": "youtube"}
    if limits is not None:
        a["limits"] = limits
    _accounts.get = lambda aid: a if aid == ACC else dict(a, id=aid)
    return a


def creator_rows(rows):
    """Pretend these are the only creators, so the fallback has something to be strictest among."""
    _creators.all_creators = lambda: rows
    by = {c["id"]: c for c in rows}
    _creators.get = lambda cid: by.get(cid)


def a_creator(cid, cap, gap, posts_to=(ACC,)):
    return dict(_creators.DEFAULTS, id=cid, name=cid, accounts=list(posts_to),
                daily_cap=cap, post_gap_min=gap)


# Nothing set anywhere, so the account falls back to the defaults: that is what CAP and GAP are here.
account(None)
creator_rows([])
books([], at("10:00"))
check("an empty day has all its posts left", posting.room_today(ACC), CAP)
books(full_day[:4], at("17:00"))
check("a part-used day has the rest left", posting.room_today(ACC), 2)
books(full_day, at("21:45"))
check("a full day has none left", posting.room_today(ACC), 0)
books(full_day, at("21:45"))
check("another account's day is its own", posting.room_today("yt_other"), CAP)
# Yesterday's posts are yesterday's: a full day must not hold tomorrow up.
books([at(h, "2026-11-21") for h in ("09:00", "11:30", "14:00", "16:30", "19:00", "21:30")], at("10:00"))
check("yesterday's posts do not count against today", posting.room_today(ACC), CAP)


def post_now(times, now):
    """Ask to post one clip right now, with these already on the books, and say when it would really go."""
    books(times, now)
    _creators.get = lambda _i: dict(_creators.DEFAULTS, accounts=[ACC], post_gap_min=GAP, daily_cap=CAP)
    _accounts.get = lambda aid: {"name": "Gaming Clips", "platform": "youtube", "id": aid}
    _ctx.uid = lambda: "u_local"
    posting._save = lambda: None
    posting._mirror = lambda _p: None
    made = posting.enqueue({"id": "j1", "creator": "c1"}, {"id": "clip01", "title": "T"}, [ACC], now=True)
    return made[0]["due_at"]


check("post now on a day with room goes straight out", when(post_now(full_day[:3], at("17:00"))), DAY + " 17:00")
check("post now on a full day goes out now as well, the cap does not hold it",
      when(post_now(full_day, at("21:45"))), DAY + " 21:45")
check("post now is queued, never thrown away", post_now(full_day, at("21:45")) > 0, True)
# The whole point: however many times it is asked, uploads never bunch up. Each one is left on the books,
# the way a real run of them would be, so every new ask sees the ones before it. They all go out today,
# which is what was asked for; what they cannot do is land on top of each other.
books([], at("09:00"))
asked = [posting.enqueue({"id": "j1", "creator": "c1"}, {"id": "clip%02d" % i, "title": "T"}, [ACC], now=True)[0]["due_at"]
         for i in range(10)]
check("none of the ten is lost", len(asked), 10)
check("ten 'post now' in a row all still go out the same day",
      len({posting._slot_day(t) for t in asked}), 1)
check("they come out in the order they were asked for", asked, sorted(asked))
check("no two of them land closer together than the breath between posts",
      min(b - a for a, b in zip(asked, asked[1:])) >= posting.BURST_GAP_MIN * 60, True)
check("and no hour of them ever holds more than the burst allows",
      max(sum(1 for s in asked if t <= s < t + posting.BURST_WINDOW_MIN * 60) for t in asked),
      posting.BURST_MAX)
check("ten of them are done inside a couple of hours, not pushed into next week",
      (asked[-1] - asked[0]) < 3 * 3600, True)


# ---- the gap and the cap belong to the account, not to each creator
# YouTube counts uploads per channel. The two settings used to be read from whichever creator was posting,
# so a channel shared by three creators got three separate caps and none of them was a cap on the channel:
# on 22 November three creators, each well inside its own, put 33 videos on one channel in a day. They are
# now read from the account every time, whoever is posting, and a creator cannot raise them by being asked.


greedy, careful = a_creator("greedy", 30, 30), a_creator("careful", 6, 150)

account(None)
creator_rows([greedy, careful])
check("an account with no limits of its own takes the strictest cap of the creators posting to it",
      _accounts.limits(ACC)["daily_cap"], 6)
check("and their strictest gap, so old settings still hold after the move",
      _accounts.limits(ACC)["post_gap_min"], 150)

account({"daily_cap": 4, "post_gap_min": 200})
check("an account with its own cap set uses that instead", _accounts.limits(ACC)["daily_cap"], 4)
check("the account's own gap wins too", _accounts.limits(ACC)["post_gap_min"], 200)

account(None)
creator_rows([a_creator("greedy", 30, 30, posts_to=())])
check("a creator that does not post to the account cannot raise its limit",
      _accounts.limits(ACC)["daily_cap"], CAP)

account({"daily_cap": 99, "post_gap_min": 1})
check("a cap too high to be safe is brought back into range", _accounts.limits(ACC)["daily_cap"] <= 50, True)
check("a gap too short to be safe is brought back into range", _accounts.limits(ACC)["post_gap_min"] >= 5, True)

# What the settings are for: a greedy creator asking for slots on a careful account gets the account's.
posting._save = lambda: None
posting._mirror = lambda _p: None
_ctx.uid = lambda: "u_local"
account({"daily_cap": CAP, "post_gap_min": GAP})
creator_rows([greedy])
books([], at("09:00"))
out = [posting.enqueue({"id": "jg", "creator": "greedy"}, {"id": "g%02d" % i, "title": "T"}, [ACC])[0]["due_at"]
       for i in range(10)]
check("a creator set to 30 a day still only gets the account's six on the first day",
      sum(1 for t in out if posting._slot_day(t) == posting._slot_day(out[0])), CAP)
check("the wait between them is the account's gap, not the creator's shorter one",
      round((out[1] - out[0]) / 60), GAP)

# The 22 November shape: two creators taking turns on one channel. They share its day; they do not get one each.
account(None)
creator_rows([careful, greedy])
books([], at("09:00"))
mixed = [posting.enqueue({"id": "j" + ("careful" if i % 2 else "greedy"),
                          "creator": "careful" if i % 2 else "greedy"},
                         {"id": "m%02d" % i, "title": "T"}, [ACC])[0]["due_at"]
         for i in range(12)]
check("two creators sharing one account share its day rather than getting one each",
      sum(1 for t in mixed if posting._slot_day(t) == posting._slot_day(mixed[0])), CAP)
check("none of the twelve is lost, they just go on later days", len(mixed), 12)
check("the cap counts the account's day, not the asking creator's",
      posting.room_today(ACC), 0)


# ---- "post now" posts now
# It used to fall back to the next free slot once the day's cap was used up, so pressing Post now in the
# evening booked the clip for the following afternoon. That was built on a wrong reading of why YouTube
# refuses uploads. The records: on 19 November ten went up between 12:35 and 12:43 and all were accepted,
# seven more between 13:14 and 13:18 were all refused, and three days later 33 went up across one day and
# were fine. A run close together is the problem; the day's total is not. So the cap spaces a queue out
# and nothing more, and what holds Post now is the run, for minutes rather than until tomorrow.
def now_due(times, now):
    """Press Post now with these already on the books, and say when the clip actually goes out."""
    books(times, now)
    return posting.enqueue({"id": "jnow", "creator": "careful"},
                           {"id": "n" + str(int(now)), "title": "T"}, [ACC], now=True)[0]["due_at"]


account({"daily_cap": CAP, "post_gap_min": GAP})
creator_rows([careful])

late = at("23:00")
check("'post now' goes out now even though the day's six are already used", now_due(full_day, late), late)
check("and it does not wait for the morning either", when(now_due(full_day, late)), DAY + " 23:00")
check("the day being full is still true, it just no longer holds Post now back",
      (books(full_day, late), posting.room_today(ACC))[1], 0)

check("a post right before it pushes it on by a couple of minutes",
      round((now_due([at("12:00")], at("12:01")) - at("12:01")) / 60), 1)
check("with nothing recent it goes straight out", now_due([at("09:00")], at("12:00")), at("12:00"))

# Six inside ten minutes is the shape that was refused. The seventh waits for the first to fall out of
# the hour, which is a wait of minutes on the same day, not a booking for tomorrow.
rush = [at(h) for h in ("22:00", "22:02", "22:04", "22:06", "22:08", "22:10")]
seventh = now_due(rush, at("22:11"))
check("the seventh in an hour waits for the hour to clear", when(seventh), DAY + " 23:00")
check("that wait is under an hour", seventh - at("22:11") < 3600, True)
check("and it is still the same day", posting._slot_day(seventh), posting._slot_day(at("22:11")))

# A clip merely added to the queue is unchanged: it still takes the next proper slot.
account({"daily_cap": CAP, "post_gap_min": GAP})
books(full_day, at("21:35"))
queued = posting.enqueue({"id": "jq", "creator": "careful"}, {"id": "q1", "title": "T"}, [ACC])[0]["due_at"]
check("a post only added to the queue still respects the cap and waits for the morning",
      when(queued), "2026-11-23 09:00")

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
