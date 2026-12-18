"""How much disk space each installed game takes, for "Sort: size on disk".
Measured in the background, slowly, and never while a game is running, so games don't stutter.
Each size is saved in games.json and measured again after a day (updates change it)."""

import os
import time

MAX_FILES = 300000   # a folder with more files than this is something else (a whole drive?), not one game
AGAIN_AFTER = 24 * 3600


def folder_size(path, busy):
    """Bytes in a folder and everything in it. None if it can't be measured, or busy() says to stop."""
    total, files, stack = 0, 0, [path]
    while stack:
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                            files += 1
                    except OSError:
                        pass
                    if files % 2000 == 1999:
                        if files > MAX_FILES or busy():
                            return None
                        time.sleep(0.01)  # gentle on the disk
        except OSError:
            pass
    return total


def where(g):
    """The folder (or ROM file) a game takes up, or None."""
    if g.get("args"):  # a ROM: the ROM file itself, not its emulator's folder
        rom = next((a for a in g["args"] if os.path.isfile(a)), None)
        return rom
    d = g.get("install_dir") or ""
    if not d and g.get("source") == "custom" and g.get("launch"):
        d = os.path.dirname(g["launch"])
    d = os.path.normpath(d) if d else ""
    if not d or not os.path.isdir(d) or os.path.dirname(d) == d:  # (never a whole drive)
        return None
    return d


def needs_measuring(g):
    if not g.get("installed", True):
        return False
    w = where(g)
    return bool(w) and (g.get("size_of") != w or time.time() - g.get("size_at", 0) > AGAIN_AFTER)


def measure(g, busy):
    """(size in bytes, place measured) or None."""
    w = where(g)
    if not w:
        return None
    if os.path.isfile(w):
        try:
            return os.path.getsize(w), w
        except OSError:
            return None
    n = folder_size(w, busy)
    return None if n is None else (n, w)
