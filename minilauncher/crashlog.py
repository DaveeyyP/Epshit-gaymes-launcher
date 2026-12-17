"""Writes what went wrong to %APPDATA%\\MiniLauncher\\errors.log, so a crash leaves evidence:
Python errors (any thread), hard crashes (faulthandler), errors in the page, and WebView2 failures.
Each start and each normal close is noted too: a start without a close before it means a crash."""

import faulthandler
import os
import sys
import threading
import time
import traceback

from .config import DATA_DIR

LOG_PATH = os.path.join(DATA_DIR, "errors.log")
_lock = threading.Lock()
_file = None


def _stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


def setup(note="launcher started"):
    global _file
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        if os.path.exists(LOG_PATH) and os.path.getsize(LOG_PATH) > 1 << 20:  # keep it small: last 256 KB
            with open(LOG_PATH, "rb") as f:
                f.seek(-(256 << 10), os.SEEK_END)
                tail = f.read()
            with open(LOG_PATH, "wb") as f:
                f.write(tail)
        _file = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
        faulthandler.enable(_file, all_threads=True)  # hard crashes (inside Python itself or a library)
    except Exception:
        _file = None
    sys.excepthook = lambda t, v, tb: error("uncaught error", (t, v, tb))
    threading.excepthook = lambda a: error(f"error in thread {a.thread.name if a.thread else '?'}",
                                           (a.exc_type, a.exc_value, a.exc_traceback))
    log(f"=== {note} ===")


def log(text):
    line = f"{_stamp()}  {text}\n"
    with _lock:
        try:
            if _file:
                _file.write(line)
        except Exception:
            pass
    try:
        sys.stderr.write(line)
    except Exception:
        pass


def error(where, exc_info=None):
    exc_info = exc_info or sys.exc_info()
    log(f"{where}:\n" + "".join(traceback.format_exception(*exc_info)).rstrip())
