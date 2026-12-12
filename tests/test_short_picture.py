"""A download whose picture stops early is caught, thrown away and fetched again, never clipped.

On 12 December 2026 a 13.5 minute YouTube video came down with sound for all of it and picture for only the first
47 seconds. Nothing noticed: four of its clips failed with a puzzling ffmpeg error about a cover picture, and one was
marked done with a picture that froze halfway through. Fetching the same video again gave a whole file."""
import os, sys, tempfile, subprocess
from pathlib import Path
os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-shortpic-")
os.environ.update(DATABASE_URL="")
sys.path.insert(0, ".")
from studio import media, tools   # noqa: E402
tools.setup()
fails = []


def check(n, got, want=True):
    ok = want(got) if callable(want) else got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)


def make(path: Path, picture: float, sound: float):
    """A small test video: `picture` seconds of picture, `sound` seconds of sound."""
    subprocess.run(["ffmpeg", "-y", "-v", "error",
                    "-f", "lavfi", "-i", f"testsrc=size=160x90:rate=10:duration={picture}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={sound}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(path)], check=True)


work = Path(tempfile.mkdtemp(prefix="pc-shortpic-files-"))
whole, cut = work / "whole.mp4", work / "cut.mp4"
make(whole, 30, 30)
make(cut, 4, 30)

# ---- the check itself
check("a whole video passes", media.short_picture(whole), "")
check("a video whose picture stops early is caught", bool(media.short_picture(cut)), True)
check("and the reason says so in plain words", "picture" in media.short_picture(cut), True)
make(work / "close.mp4", 29.5, 30)
check("a picture a moment shorter than the sound is normal, not caught", media.short_picture(work / "close.mp4"), "")
check("a file that cannot be read is not called short (other checks deal with it)",
      media.short_picture(work / "missing.mp4"), "")

# ---- the whole-video download
job = work / "job"
job.mkdir()
calls = []


def fake_yt(file_from):
    def _yt(url, fn):
        calls.append(url)
        (job / "source.mp4").write_bytes(file_from.read_bytes())
    return _yt


real_yt = media._yt
try:
    media._yt = fake_yt(whole)
    got = media.download("https://www.youtube.com/watch?v=abc", job)
    check("a whole download is handed back", got.name, "source.mp4")

    for p in job.glob("source.*"):
        p.unlink()
    media._yt = fake_yt(cut)
    try:
        media.download("https://www.youtube.com/watch?v=abc", job)
        raised = ""
    except RuntimeError as e:
        raised = str(e)
    check("a download with its picture cut short is refused, so the job fetches it again", bool(raised), True)
    check("the broken file is thrown away, so the next try downloads afresh", list(job.glob("source.*")), [])

    # ---- one stretch of a video (the way long videos are fetched)
    media._yt = lambda url, fn: (work / "pieces").mkdir(exist_ok=True) or (work / "pieces" / "c1.mp4").write_bytes(cut.read_bytes())
    real_hls = media._hls_playlist
    media._hls_playlist = lambda url, h: ("", {})
    try:
        try:
            media.download_section("https://www.youtube.com/watch?v=abc", work / "pieces", "c1", 0, 30)
            raised = ""
        except RuntimeError as e:
            raised = str(e)
    finally:
        media._hls_playlist = real_hls
    check("a stretch with its picture cut short is refused too", bool(raised), True)
    check("and thrown away", list((work / "pieces").glob("c1.*")), [])
finally:
    media._yt = real_yt

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
