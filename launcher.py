"""
Epshit Gaymes Launcher - a game launcher with cover art, playtime tracking and a music player.
Windows and Linux.  Run:  python launcher.py   (needs: pip install psutil pillow pywebview;
optional: pip install legendary-gl for Epic installs/updates/sign-in)
Data: %APPDATA%\\MiniLauncher (Windows), ~/.local/share/MiniLauncher (Linux)

Where things are (folder "minilauncher"):
  app.py             everything the launcher does when you click something
  ui.py              connects app.py to the window (a local web page) and its dialogs
  web/               the window itself: index.html, style.css, app.js, videos/ (background videos)
  config.py          paths and sizes             system.py     Windows/Linux differences (Wine, Trash...)
  store.py           your library (games.json)   tracker.py    playtime (which games are running)
  epic.py            Epic games and art          legendary_epic.py  Epic sign-in/updates (Legendary, Heroic)
  epic_free.py       Epic's free games           steam.py      Steam games, downloads, playtime
  riot.py, rockstar.py   Riot and Rockstar games covers.py     cover art and placeholders
  installer.py       setup files, ROMs, deleting games         discord.py    Discord activity
  window.py          the window (its own process)              background.py tray, one copy at a time
  spotify.py         the music player (with spicetify_bridge.py, spotify_api.py, builtin_player.py)
  updater.py         updates from GitHub releases              crashlog.py   errors.log
"""
import importlib.util
import multiprocessing
import os
import sys

# Linux: glibc keeps a memory pool per thread, and the window's engine plus the launcher run many
# threads. Two pools are plenty and save ~50 MB. (It must be set before Python starts: so restart once.)
if sys.platform.startswith("linux") and os.environ.get("MALLOC_ARENA_MAX") is None:
    os.environ["MALLOC_ARENA_MAX"] = "2"
    os.execv(sys.executable, [sys.executable] + sys.argv)

# (the .exe: Legendary's download workers start by running the exe again; this runs them and exits.
#  It must come first, or each worker would open another launcher window. Does nothing otherwise.)
multiprocessing.freeze_support()


def ensure_console():
    """The .exe has no console window; Legendary's Epic sign-in asks for input, so it gets one."""
    if os.name == "nt" and (sys.stdin is None or sys.stdout is None):
        import ctypes
        ctypes.windll.kernel32.AllocConsole()
        sys.stdout = sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace")
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")


# Helper modes (the built .exe has no separate Python, so it runs these itself when the launcher asks):
if len(sys.argv) > 1 and sys.argv[1] == "--legendary":  # Legendary, the Epic client (updates, sign-in...)
    if "auth" in sys.argv[2:]:
        ensure_console()
    sys.argv = ["legendary"] + sys.argv[2:]
    from legendary.cli import main
    sys.exit(main())
if len(sys.argv) > 1 and sys.argv[1] == "--epic-playtime":  # reads your Epic playtime (see legendary_epic.py)
    from minilauncher.legendary_epic import PLAYTIME_SCRIPT
    exec(compile(PLAYTIME_SCRIPT, "epic-playtime", "exec"))
    sys.exit(0)

if len(sys.argv) > 2 and sys.argv[1] == "--window":  # the window, as its own process (see window.py)
    from minilauncher.window import run
    sys.exit(run(sys.argv[2]))

if not all(importlib.util.find_spec(m) for m in ("psutil", "PIL", "webview")):
    raise SystemExit("Missing dependencies. Run:  pip install psutil pillow pywebview")

if __name__ == "__main__":
    from minilauncher.background import show_running_copy
    if show_running_copy():  # already running: its window comes up instead
        sys.exit(0)
    from minilauncher.app import App
    App().run()
