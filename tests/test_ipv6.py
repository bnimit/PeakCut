"""YouTube turning away the new-style address is not the same as YouTube turning us away.

Most home connections now have both an old-style address (IPv4) and a new-style one (IPv6), and the machine
reaches for the new one first. YouTube refuses whole ranges of new-style addresses with "sign in to confirm
you're not a bot", and serves the very same connection on the old one without complaint. On 22 November 2026
this machine was refused three times out of three on its new-style address and served three times out of three
on its old one, for the most harmless video on YouTube.

PeakCut used to read that as YouTube refusing the whole server and stop trying YouTube links for ten minutes,
which on such a connection meant for ever. The answer then was a switch that moved to the old-style address
for good after the first refusal. It is now one of the routes PeakCut tries in turn before giving up, next to
other player clients and any proxies: a refused route is set aside for a while and the next one is tried, so
the old-style address is reached without a switch and without losing the link that prompted it.

Nothing here goes out to the internet: only the list of routes and our reading of YouTube's messages.

Runs against the code directly, with its own empty data folder."""
import os, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-ipv6-")
os.environ["PEAKCUT_FORCE_IPV4"] = "0"          # the point here is that it is tried, not that it is told
sys.path.insert(0, ".")
from studio import media
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)


YT = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
BOT = ("ERROR: [youtube] jNQXAC9IVRw: Sign in to confirm you're not a bot. This helps protect our community. "
       "Use --cookies-from-browser or --cookies for the authentication.")
OTHER = "ERROR: [youtube] abc: Video unavailable. This video is private."


def fresh():
    media._ROUTE_REFUSED.clear()
    media._ROUTE_LAST = ""
    media._yt_refused_until = 0.0


def routes():
    return dict(media._routes())


# ---- the old-style address is one of the ways to try
fresh()
check("asking over the old-style address is one of the routes", "ipv4" in routes(), True)
check("and it asks for any of this machine's old addresses, not a particular one",
      routes()["ipv4"], {"source_address": "0.0.0.0"})
check("the plain route is still tried first", list(routes())[0], "direct")
check("to start with, YouTube is not paused", media.youtube_paused(), False)

# ---- told the line is refused the new way, it starts the old way instead of learning it again
fresh()
media.config.FORCE_IPV4 = True
try:
    check("when told to, the old-style address is tried first", list(routes())[0], "ipv4")
    check("and the plain route is still there to fall back on", "direct" in routes(), True)
finally:
    media.config.FORCE_IPV4 = False
check("with nothing set, the plain route leads again", list(routes())[0], "direct")

# ---- a refused route is set aside, and the next one is tried rather than giving up on YouTube
fresh()
media._ROUTE_REFUSED["direct"] = media.time.time() + 600
left = [n for n in routes() if media._ROUTE_REFUSED.get(n, 0) <= media.time.time()]
check("a route YouTube refused is skipped", "direct" in left, False)
check("the others are still tried, the old-style address among them", "ipv4" in left, True)
check("and YouTube is not paused while a route is left to try", media.youtube_paused(), False)

# ---- what counts as YouTube refusing us at all
fresh()
check("the bot check is YouTube refusing us", media.note_refusal(YT, BOT), True)
check("a private video is not", media.note_refusal(YT, OTHER), False)
check("a refusal on a Twitch link is not ours to act on",
      media.note_refusal("https://www.twitch.tv/someone", BOT), False)

# ---- the option reaches yt-dlp, which is the point of all this
opts = {}
class Spy:
    def __init__(self, o):
        opts.update(o)
import types
fake = types.ModuleType("yt_dlp"); fake.YoutubeDL = Spy
sys.modules["yt_dlp"] = fake
media._ydl(routes()["ipv4"])
check("the address is handed to yt-dlp", opts.get("source_address"), "0.0.0.0")
check("and the usual options are still there", opts.get("noplaylist"), True)
fresh()

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
