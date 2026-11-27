"""The app icon and the "updated" message. The icon is made in a throwaway folder, not on the real desktop."""
import os, sys, tempfile
from pathlib import Path

os.environ["PEAKCUT_DATA"] = tempfile.mkdtemp(prefix="pc-app-")
os.environ.update(DATABASE_URL="", PEAKCUT_ACCOUNTS="0", PEAKCUT_PUBLIC_URL="http://127.0.0.1:8765", PEAKCUT_UPDATE_CHECK="0")
sys.path.insert(0, ".")
from fastapi.testclient import TestClient

from studio import db as database, server, shortcut, updates

database.init()
fails = []


def check(n, got, want=True):
    ok = got == want
    print(("PASS " if ok else "FAIL ") + n + ("" if ok else f"   got {got!r}")); ok or fails.append(n)


folder = tempfile.mkdtemp(prefix="pc app icon ")
made = shortcut.create(8765, folder)
check("an icon is made", (len(made), Path(made[0]).is_file()), (1, True))
# A folder given only to this run goes into the icon. Only then: a folder already written in .env needs no
# repeating, and the machine this runs on may well have one there, so the icon is asked about from a folder
# with no .env in it.
def args_with_env(text):
    """What the icon would run on a machine whose .env says this."""
    was = shortcut.config.ROOT
    shortcut.config.ROOT = Path(tempfile.mkdtemp(prefix="pc-env-"))
    (shortcut.config.ROOT / ".env").write_text(text, encoding="utf-8")
    try:
        return shortcut._arguments(8765)
    finally:
        shortcut.config.ROOT = was


args = args_with_env("")
check("the icon opens the same data folder", ("--data" in args, str(Path(os.environ["PEAKCUT_DATA"]).resolve()) in args), (True, True))
check("a folder already written in .env is not repeated on the icon",
      "--data" in args_with_env("PEAKCUT_DATA=/somewhere\n"), False)
check("a .env that only mentions the folder in a comment still gets it on the icon",
      "--data" in args_with_env("# PEAKCUT_DATA=/elsewhere\n"), True)
check("the icon picture is there", shortcut.ICON.is_file(), True)
H = {"Origin": "http://127.0.0.1:8765"}
away = TestClient(server.app, base_url="http://127.0.0.1:8765", client=("203.0.113.9", 5000))
check("another computer can't make icons or close PeakCut",
      [away.post(p, headers=H).status_code in (403, 409) for p in ("/api/app/shortcut", "/api/app/quit")], [True, True])
here = TestClient(server.app, base_url="http://127.0.0.1:8765", client=("127.0.0.1", 5000))
check("a website can't close PeakCut", here.post("/api/app/quit", headers={"Origin": "https://evil.example"}).status_code, 403)

updates.RUNNING = "a" * 40
updates.note_version(used_before=False)
check("a first install says nothing", updates.updated(), None)
updates.RUNNING = "b" * 40
updates.note_version(used_before=True)
check("a new version is announced", (updates.updated() or {}).get("version"), "b" * 7)
updates.note_version(used_before=True)
check("and stays announced after another start", bool(updates.updated()), True)

print("ALL PASSED" if not fails else f"{len(fails)} FAILED")
sys.exit(1 if fails else 0)
