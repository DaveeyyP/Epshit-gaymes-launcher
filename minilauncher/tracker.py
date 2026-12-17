"""Playtime tracking: watches which programs run from each game's folder."""

import os
import re
import threading
import time

import psutil

from .config import POLL_SECONDS
from .utils import norm_dir


WIN_PATH = re.compile(r"^([A-Za-z]):[\\/](.*)$")


def wine_game_path(p):
    """Linux: the .exe a Wine/Proton process is running, as a Linux path (Z:\\home\\x\\Game.exe ->
    /home/x/Game.exe), or None."""
    try:
        args = p.cmdline()
    except psutil.Error:
        return None
    for a in args:
        if not a.lower().endswith(".exe"):
            continue
        m = WIN_PATH.match(a)
        if m:
            if m.group(1).upper() != "Z":  # (another Wine drive: not a game folder we know)
                continue
            a = "/" + m.group(2).replace("\\", "/")
        if a.startswith("/"):
            return os.path.normcase(os.path.normpath(a))
    return None


class Tracker(threading.Thread):
    """Every few seconds, checks which running programs live inside a game's folder."""

    def __init__(self, store):
        super().__init__(daemon=True)
        self.store = store
        self.running = set()
        self.stop_event = threading.Event()
        self.exe_cache = {}  # pid -> program path (asking Windows for it is the slow part)

    def run(self):
        last = time.monotonic()
        last_save = last
        while not self.stop_event.wait(POLL_SECONDS):
            now = time.monotonic()
            dt = min(now - last, POLL_SECONDS * 3)  # don't count sleep/hibernate
            last = now

            procs, cache = {}, {}
            for p in psutil.process_iter():
                try:
                    key = (p.pid, p.create_time())  # (psutil remembers it: a reused pid gets a new key)
                except psutil.Error:
                    continue
                e = self.exe_cache.get(key)
                if e is None:
                    try:
                        e = os.path.normcase(p.exe() or "")
                    except psutil.Error:
                        e = ""
                    if e and os.name != "nt" and ("wine" in os.path.basename(e) or "preloader" in e):
                        e = wine_game_path(p) or e  # Wine/Proton: the Windows game it's running
                cache[key] = e
                if e:
                    procs.setdefault(e, []).append(p)
            self.exe_cache = cache  # (programs that ended drop out)
            # every folder that holds a running program, at any depth: a game is running if its folder is one
            dirs = set()
            for e in procs:
                d = os.path.dirname(e)
                while d and d not in dirs:
                    dirs.add(d)
                    parent = os.path.dirname(d)
                    if parent == d:
                        break
                    d = parent

            running = set()
            with self.store.lock:
                for g in self.store.games:
                    if g.get("rom"):  # a ROM: its emulator running with this ROM file
                        if self.rom_running(g, procs):
                            running.add(g["id"])
                            g["playtime"] = g.get("playtime", 0) + dt
                            g["last_played"] = time.time()
                        continue
                    d = g.get("install_dir")
                    if not d:
                        continue
                    d = norm_dir(d)
                    if len(d) <= 4:  # never track a whole drive like C:\
                        continue
                    if d.rstrip("\\/") in dirs:
                        running.add(g["id"])
                        g["playtime"] = g.get("playtime", 0) + dt
                        g["last_played"] = time.time()

            stopped = self.running - running
            self.running = running
            if stopped or (running and now - last_save > 30):
                self.store.save()
                last_save = now

    @staticmethod
    def rom_running(g, procs):
        rom = os.path.normcase(g["rom"])
        for p in procs.get(os.path.normcase(g.get("launch", "")), ()):
            try:
                if any(os.path.normcase(a) == rom for a in p.cmdline()):
                    return True
            except psutil.Error:
                pass
        return False

    def stop(self):
        self.stop_event.set()
