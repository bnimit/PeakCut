"""Gaming streams say which game they are. Knowing it changes the rules the AI reads and the tags every
post carries.

Runs against the code directly, with its own empty data folder."""
import os, re, sys, tempfile
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-games-")
sys.path.insert(0, ".")
from studio import brain, games, live
fails = []
def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)


def _session(title, game=""):
    """A live session that is not recording anything: only the game reading is wanted."""
    d = tempfile.mkdtemp(prefix="pc-games-live-")
    s = live.Session({"title": title, "uploader": "someone", "dir": d, "creator": "", "ai": {},
                      "source": {"url": "", "name": title}},
                     {"game": game})
    return s

# ---- the game is read from the title
check("GTA 6 in a title is GTA VI", games.detect("CLICK THIS STREAM IF YOU WANT GTA 6!")[0], "Grand Theft Auto VI")
check("spelled out is GTA VI", games.detect("grand theft auto vi lets go")[0], "Grand Theft Auto VI")
check("GTA 5 is GTA V", games.detect("GTA V RP tonight")[0], "Grand Theft Auto V")
check("gta5 and gta online are GTA V", games.detect("gta5 gta online")[0], "Grand Theft Auto V")
check("another game is found", games.detect("Fortnite ranked")[0], "Fortnite")
check("a chat stream has no game", games.detect("just chatting with friends")[0], None)
check("GTA 60 seconds is not a game", games.detect("GTA 60 seconds of gameplay")[0], None)

# ---- the tags belong on the post
check("a GTA VI post carries the GTA VI tags", "GTA6" in games.tags_of("gta 6"), True)
check("the tags do not double up", games.tags_of("GTA6Launch") == games.tags_of("gta 6"), True)
check("an unknown game has no tags", games.tags_of("Hades II"), ["HadesII"])
# a hashtag cannot contain a space, so a game tag with one in it would arrive broken
tagged = brain._tidy({"hashtags": []}, 0, 1, game="cyberpunk 2077")["hashtags"]
check("every tag a post carries is one word", all(t and " " not in t and "#" not in t for t in tagged), True)

# ---- the tags go on every post, whatever the AI wrote
tidy = brain._tidy({"start": 1, "end": 9, "score": 80, "category": "clutch", "hook": "one vs three",
                     "title": "He got them all", "description": "three of them", "hashtags": ["Gaming", "FPS"],
                     "highlight_words": ["three"]}, 1, 9, game="gta 6")
check("the game's tags are added to the post", "GTA6" in tidy["hashtags"], True)
check("the AI's own tags are kept", "Gaming" in tidy["hashtags"] and "FPS" in tidy["hashtags"], True)
check("the game's tags are not written twice", tidy["hashtags"].count("GTA6"), 1)
plain = brain._tidy({"start": 1, "end": 9, "score": 80, "category": "clutch", "hook": "x", "title": "t",
                     "description": "d", "hashtags": ["Gaming"], "highlight_words": []}, 1, 9)
check("a stream with no game gets no game tags", "GTA6" in plain["hashtags"], False)

# ---- the AI is told which game it is looking at
rules = brain._game_rules("gta 6")
check("the game is named in the extra rules", "Grand Theft Auto VI" in rules, True)
check("the tags are named in the extra rules", "GTA6" in rules, True)
check("a stream with no game gets no extra rules", brain._game_rules(""), "")

# ---- a live session finds its game in the stream's title
check("a live session finds the game in its title", _session("CLICK THIS STREAM IF YOU WANT GTA 6!")._game(),
      "Grand Theft Auto VI")
check("the creator's own setting wins over the title", _session("just chatting", "gta 6")._game(), "Grand Theft Auto VI")
check("a live stream with no game in it says so", _session("morning everyone")._game(), "")

# ---- a short name that means something else is not a game
check("'rust' is not read as the game Rust", games.detect("Rust removal and restoration")[0], None)
check("'the finals' is not read as a game", games.detect("The finals of the world cup")[0], None)

# ---- the people in chat are read under the lock, as a copy
s = _session("morning everyone")
s.chat_users[5] = {"someone"}
people = s.chat_people()
people[5].add("not really there")
check("the people in chat are a copy", s.chat_users[5], {"someone"})

# ---- a slow AI answer must not stop the recording
import time as _time
s = _session("morning everyone")
s._ai_check = lambda *a, **k: _time.sleep(2)      # a model that takes its time
t0 = _time.time()
s._ask_ai()
check("asking the AI does not hold up the recording", _time.time() - t0 < 0.5, True)
t0 = _time.time()
s._ask_ai()                                       # a second ask while the first is still out
check("a second ask does not pile up", _time.time() - t0 < 0.5 and s.ai_busy > 0, True)

# ---- a hand-picked clip is made even when the AI cannot answer
from unittest.mock import patch
added = []
s = _session("morning everyone")
s.words = [{"w": "hello", "s": 0.5, "e": 0.9, "p": 0}]
s.t_done, s.samples = 10.0, 10 * 16000
s._add_clip = added.append
s.manual.append({"start": 0.0, "end": 2.0})
with patch.object(brain, "describe", side_effect=RuntimeError("The AI did not answer")):
    s._manual_step()
check("a hand-picked clip is made when the AI fails", len(added), 1)
check("it is made without a hook rather than not at all", added and added[0]["hook"], "")
check("the failure is remembered", "AI did not answer" in (s.job["ai"]["last_error"] or ""), True)

# ---- an eight-hour stream must not keep a name for every second of it
users, kept = {}, 0
for t in range(0, 3000):
    users.setdefault(t, set()).add(f"person{t}")
    kept = live._trim_names(users, t, kept)
check("the chat names of a whole stream are not kept", len(users) <= 700, True)
check("the last few minutes of them still are", 2999 in users and min(users) >= 2999 - 660, True)
check("the dict is not walked on every message", live._trim_names(users, 3005, 2999), 2999)

# ---- the things people search for about a game, so the clip finder can aim at them
# A clip that answers a question somebody is looking for travels; one that explains what nobody asked does not.
# The list is only filled in for a game whose real search terms someone has looked up, so an unlisted game has
# to get a general version of the same instruction rather than nothing or a made-up list.
check("a game with real search terms has them", "how to make money" in games.looked_up("Grand Theft Auto VI"), True)
check("its short name finds them too", games.looked_up("gta 6"), games.looked_up("Grand Theft Auto VI"))
check("one of its tags finds them too", games.looked_up("GTA6"), games.looked_up("Grand Theft Auto VI"))
check("a game nobody has filled in has none", games.looked_up("Elden Ring"), [])
check("no game at all has none", games.looked_up(None), [])
check("an unknown game has none", games.looked_up("Some Game That Does Not Exist"), [])
check("the list handed out is a copy, so the real one cannot be edited by accident",
      (lambda l: (l.append("junk"), "junk" not in games.looked_up("gta 6"))[1])(games.looked_up("gta 6")), True)

gta, elden = brain._game_rules("gta 6"), brain._game_rules("Elden Ring")
check("the searched-for rule reaches the AI for GTA 6", "how to make money" in gta, True)
check("GTA 6 is told to write the title as the answer", "as the answer, not as a tease" in gta, True)
check("a game with no list still gets the general rule", "where to find something" in elden, True)
check("a game with no list is not given invented searches", "how to make money" in elden, False)
check("both still get the rest of the game rules", ("sticky" not in gta) and ("The hashtags include" in elden), True)
check("no game means no game rules at all", brain._game_rules(None), "")
check("the rule leaves no empty gap behind it", "\n\n-" in gta, False)


# ---- World of Warcraft, added 22 Nov 2026 as a second game for the clips channel. Its search terms came from
#      YouTube's own suggestions, which were overwhelmingly about picking and playing a class.
check("World of Warcraft is recognised by its full name", games.name_of("world of warcraft"), "World of Warcraft")
check("and by the expansion people are playing", games.name_of("WoW Forever"), "World of Warcraft")
check("and by WoW Classic", games.name_of("wow classic"), "World of Warcraft")
check("it carries its own tags", "WorldOfWarcraft" in games.tags_of("World of Warcraft"), True)
check("including the expansion's tag", "WoWForever" in games.tags_of("wow forever"), True)
check("a title naming the game is detected", games.detect("WoW Forever leveling guide 1-60")[0], "World of Warcraft")
check("so is the full name in a title", games.detect("World of Warcraft Forever: best class")[0], "World of Warcraft")
# the point of leaving "wow" out on its own
check("a clip that just says wow is not called World of Warcraft",
      games.detect("WOW! This GTA 6 chase was insane")[0], "Grand Theft Auto VI")
check("and wow with nothing else is no game at all", games.detect("wow that was close")[0], None)
check("its search terms are filled in", len(games.looked_up("World of Warcraft")) >= 6, True)
check("they are about classes, which is what people actually ask",
      any("class" in t for t in games.looked_up("wow forever")), True)
check("and about gold", any("gold" in t for t in games.looked_up("World of Warcraft")), True)
rules = brain._game_rules("World of Warcraft")
check("the game rules name it", "World of Warcraft" in rules, True)
check("the rules carry its real search terms, not the general wording",
      "gold" in rules and "nobody asked about" not in rules, True)
check("and still tell the AI to write the title as the answer", "not as a tease" in rules, True)


# ---- Gears of War: E-Day, added 22 Nov 2026 as a third game. Its suggestions had no "where to" cluster at all:
#      a linear shooter sends people looking for skill and settings, not places.
check("E-Day is recognised", games.name_of("gears of war e-day"), "Gears of War: E-Day")
check("and without the hyphen", games.name_of("Gears of War EDay"), "Gears of War: E-Day")
check("and by the short name", games.name_of("gears e day"), "Gears of War: E-Day")
check("it carries its own tags", "GearsEDay" in games.tags_of("gears of war e-day"), True)
check("its clearest tag comes first", games.tags_of("gears e day")[0], "GearsOfWar")
check("a title naming it is detected", games.detect("Gears of War E-Day Horde Siege guide")[0], "Gears of War: E-Day")
# the older games must not be mistaken for the new one
check("a Gears 5 video is not called E-Day", games.detect("Gears 5 best horde classes")[0], None)
check("plain Gears of War is not called E-Day either", games.detect("Gears of War retrospective")[0], None)
check("its search terms are filled in", len(games.looked_up("Gears of War: E-Day")) >= 5, True)
check("they are about settings, which is what people actually ask",
      any("settings" in t for t in games.looked_up("gears e day")), True)
check("and about getting better at it", any("better" in t for t in games.looked_up("gears of war e-day")), True)
rules = brain._game_rules("Gears of War: E-Day")
check("the game rules name it", "Gears of War: E-Day" in rules, True)
check("the rules carry its real terms, not the general wording",
      "wall bounce" in rules and "nobody asked about" not in rules, True)


# ---- which search to reach for first: the stuck player, not the system explained
#
# Five clips from one video went up in the same minute on 20 November 2026. The two about a player stuck or
# out of pocket took 127 views between them; the three that explained a system have never been watched. The
# rule used to ask for "what a particular named thing does", which was the shape of all three dead ones.
for g in ("gta 6", "World of Warcraft", "Gears of War: E-Day", "Elden Ring"):
    r = brain._game_rules(g)
    check(f"{g}: the stuck player is ranked first", "has hit a wall" in r, True)
    check(f"{g}: explaining a system is called out as not enough", "not worth clipping on" in r, True)
    check(f"{g}: the title is to be written the stuck player's way", "where your cash goes when you die" in r, True)

gta = brain._game_rules("gta 6")
# The general rule is where this wording lived, so that is where it has to be gone from.
check("the wording that endorsed the dead clips is gone from the general rule",
      "what a particular named thing in the game does" not in brain._game_rules("Elden Ring"), True)
check("a game with its own searches still gets them as well as the ranking",
      "how to make money" in gta and "has hit a wall" in gta, True)
check("the general rule also gets the ranking", "has hit a wall" in brain._game_rules("Elden Ring"), True)
check("the ranking is not pasted in twice", gta.count("has hit a wall"), 1)
check("the added rules leave no empty gap", "\n\n-" in gta, False)
check("no placeholder is left unfilled in any game's rules",
      [g for g in ("gta 6", "Elden Ring", "World of Warcraft") if "{" in brain._game_rules(g)], [])

# ---- GTA 6 only: "what happens if you..." comes before how-to (12 Dec 2026)
#
# Our GTA 6 how-to shorts mostly sat at 0 to 20 views while a "what happens if you swim too far out" short
# elsewhere reached 20 million. World of Warcraft how-to shorts already do well, so only GTA 6 changes.
gta = brain._game_rules("gta 6")
check("GTA 6 is told to look for what-happens-if moments", "what happens if you..." in gta, True)
check("and they come before the how-to searches",
      gta.index("what happens if you...") < gta.index("type into a search box"), True)
check("so the how-to searches are no longer called the best for GTA 6", "Worth most of all:" in gta, False)
check("GTA 6 still gets its how-to searches, second", "Next best: a moment that answers" in gta, True)
check("the curiosity title holds the answer back", "Neither gives the answer" in gta, True)
for g in ("World of Warcraft", "Gears of War: E-Day", "Elden Ring", "gta 5"):
    r = brain._game_rules(g)
    check(f"{g}: is left as it was, with no what-happens-if rule", "what happens if you..." in r, False)
    check(f"{g}: still ranks the search answer first", "Worth most of all: a moment that answers" in r, True)
check("the new rule leaves no empty gap", "\n\n-" in gta, False)
check("and no placeholder unfilled", "{" in gta, False)
# The curiosity rule shows a hook too: it must obey the five word limit like the others.
curious_hooks = [e for e in re.findall(r'"([^"]+)"', brain.CURIOSITY) if not e.lower().startswith("what happens")]
check("the curiosity rule's example hook is five words or fewer", [e for e in curious_hooks if len(e.split()) > 5], [])

# The big text at the top of the clip was handing over the payoff, so there was nothing left to watch for.
# Every video gets this rule, whether or not we know the game, so it has to be in the plain rules.
plain = brain._rules(15, 60, "nothing was said")
for name, r in (("the plain rules", plain), ("a game's rules and the plain rules", gta + plain)):
    check(f"{name}: the hook is asked to set the payoff up, not give it away",
          "never pays it off itself" in r, True)
    check(f"{name}: giving the ending away is named as the mistake", "Handing the outcome over" in r, True)
    check(f"{name}: a concrete number is asked to be kept", "Keep whatever is concrete" in r, True)
    check(f"{name}: a question is asked for as one shape among several",
          "A question is one way to hold the answer back, not the way" in r, True)
check("the hook rule is not pasted in twice when the game is known",
      (gta + plain).count("never pays it off itself"), 1)
check("the example that was the whole payoff is gone", "HE FOUND BIGFOOT" in gta + plain, False)
check("the old wording that asked for the mistake is gone", "Curiosity, but true to what happens" in plain, False)
check("the five word limit is still stated", "at most 5 words" in plain, True)
check("no placeholder is left unfilled in the plain rules, at any clip length",
      [n for n in (0, 15) if "{" in brain._rules(n, n + 60, "x")], [])

# A rule that shows a six word hook is teaching the AI to break the five word limit two lines above it.
# The examples are written the way a heading really goes on the video: a sentence, not shouted. They used to be
# in capitals, which was asking for something the heading cleaner undoes a moment later.
shown = [e for e in re.findall(r'"([^"]+)"', brain.HOOK_RULE) if any(c.isalpha() for c in e)]
check("the rule shows some example hooks", len(shown) >= 6, True)
check("every example hook obeys the five word limit the rules set",
      [e for e in shown if len(e.split()) > 5], [])
check("no example is shouted, which the rules now ask them not to be",
      [e for e in shown if e.upper() == e], [])
# Given the real hooks as examples, the AI handed them straight back instead of learning the shape, so the
# examples must not be any clip we have actually posted.
check("no example is lifted from a clip of ours",
      [e for e in shown if e.upper() in ("THE BANK CASH EXPLODES", "PLANE CRASHES, FREE $1,000",
                                         "YOU LOSE THE GUN FOREVER", "$4,000 FROM ONE DIVE",
                                         "WHY BANK CASH EXPLODES", "WHAT THE PLANE CRASH LEAVES")], [])

# The rule used to ask for "the question the clip answers" and got a question mark on nine hooks in ten.
# A rule whose own examples are nearly all questions would teach that back, whatever the words around them say.
asking = [e for e in shown if e.rstrip().endswith("?")]
check("the examples are mostly not questions", len(asking) * 2 <= len(shown), True)
check("the examples show the other shapes a hook can take",
      all(any(e.upper().startswith(w) for e in shown) for w in ("BEFORE ", "DON'T ", "THE ")), True)
check("a good hook that is not a question is shown as good",
      "The bridge nobody checks" in brain.HOOK_RULE, True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
