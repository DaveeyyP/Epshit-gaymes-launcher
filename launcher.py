"""
Epshit Gaymes Launcher - a tiny game launcher with cover art and playtime tracking.

- Auto-detects installed Epic Games, Steam, Riot Games and Rockstar games
- Add any other game by picking its .exe
- Cover art grid: covers are downloaded automatically,
  or right-click a game -> "Set cover image..." to use your own picture
- Tracks playtime by watching which programs run from each game's folder
- Shows games you own but haven't installed; filters by installed / store
- Shows live download progress for Epic (via Legendary) and Steam games;
  Epic downloads can be paused, resumed and cancelled

Windows only.  Needs:  pip install psutil pillow pywebview
Optional:  pip install legendary-gl   (lets the launcher update Epic games itself, with live %)
Run:  python launcher.py
Data is saved to %APPDATA%\\MiniLauncher\\

Where things are (folder "minilauncher"):
  config.py          paths, sizes and colors
  utils.py           small helpers (time/size formatting, web requests)
  store.py           your saved library (games.json)
  epic.py            finding Epic games + Epic cover art
  legendary_epic.py  Epic sign-in and updates through Legendary
  steam.py           finding Steam games, Steam update progress, store lookups
  riot.py            finding Riot games (League, VALORANT, ...) and starting them
  rockstar.py        finding your Rockstar games and starting them
  covers.py          downloading cover images, placeholders
  tracker.py         playtime tracking
  app.py             everything the launcher does when you click something
  ui.py              connects app.py to the window (a local web page)
  web/               the window itself: index.html, style.css, app.js
                     (cards, filters, menus, dialogs, the Random game show)
"""
import importlib.util
import multiprocessing
import os
import sys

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

if not all(importlib.util.find_spec(m) for m in ("psutil", "PIL", "webview")):
    raise SystemExit("Missing dependencies. Run:  pip install psutil pillow pywebview")

from minilauncher.app import App

if __name__ == "__main__":
    App().run()
