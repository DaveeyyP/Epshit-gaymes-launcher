"""Running in the background: one launcher at a time, its window as a separate process, the tray icon.

- Starting the launcher while it's already running opens the running one's window (and exits).
- The window (window.py) runs in its own process; closing it frees the web engine's memory.
- Windows: a tray icon (pystray) with Open / Quit, so the launcher can keep running without a window.
"""

import json
import os
import subprocess
import sys
import urllib.request

import psutil

from .config import APP_NAME, DATA_DIR
from .system import IS_WIN

INSTANCE_FILE = os.path.join(DATA_DIR, "instance.json")  # the running launcher: its process and address
LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "logo.png")


def show_running_copy():
    """If a launcher is already running, asks it to show its window. True if it did (then don't start)."""
    try:
        with open(INSTANCE_FILE, encoding="utf-8") as f:
            info = json.load(f)
        if not psutil.pid_exists(int(info["pid"])) or int(info["pid"]) == os.getpid():
            return False
        base, token = info["url"].split("/?t=")
        req = urllib.request.Request(f"{base}/api/show_window", data=b"[]",
                                     headers={"X-Token": token, "Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # (straight to 127.0.0.1)
        with opener.open(req, timeout=5) as r:
            return r.status == 200
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remember_instance(url):
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(INSTANCE_FILE, "w", encoding="utf-8") as f:  # (the key in it is the same one the page uses)
        json.dump({"pid": os.getpid(), "url": url}, f)


def forget_instance():
    try:
        with open(INSTANCE_FILE, encoding="utf-8") as f:
            if json.load(f).get("pid") != os.getpid():
                return  # (another launcher's)
        os.remove(INSTANCE_FILE)
    except (OSError, ValueError):
        pass


def start_window(url):
    """Starts the window process (window.py) showing the page at url."""
    if getattr(sys, "frozen", False):  # the .exe runs itself in window mode
        cmd = [sys.executable, "--window", url]
    else:
        cmd = [sys.executable, os.path.abspath(sys.argv[0]), "--window", url]
    return subprocess.Popen(cmd, stdin=subprocess.DEVNULL)


def make_tray(on_open, on_quit):
    """Windows: the tray icon (Open on click, Quit in its menu). None where there's no tray."""
    if not IS_WIN:
        return None
    try:
        import pystray
        from PIL import Image
        menu = pystray.Menu(pystray.MenuItem("Open " + APP_NAME, lambda icon, item: on_open(), default=True),
                            pystray.MenuItem("Quit", lambda icon, item: on_quit()))
        return pystray.Icon("EpshitGaymesLauncher", Image.open(LOGO), APP_NAME, menu)
    except Exception:  # (pystray isn't installed: then closing the window quits, as before)
        return None
