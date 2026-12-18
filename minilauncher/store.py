"""Your library: the list of games saved in %APPDATA%\\MiniLauncher\\games.json."""

import json
import os
import threading
import time
import uuid

from .config import DATA_DIR, DATA_FILE


class Store:
    def __init__(self):
        self.lock = threading.RLock()
        self.games = []
        self.load()

    def load(self):
        try:
            with open(DATA_FILE, encoding="utf-8") as f:
                self.games = json.load(f).get("games", [])
        except FileNotFoundError:
            self.games = []
        except Exception:
            try:
                os.replace(DATA_FILE, DATA_FILE + ".bak")
            except OSError:
                pass
            self.games = []

    def save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = DATA_FILE + ".tmp"
        with self.lock:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"games": self.games}, f, indent=2)
            os.replace(tmp, DATA_FILE)

    @staticmethod
    def key(g):
        if g.get("source_id"):
            return (g["source"], g["source_id"])
        return ("custom", os.path.normcase(g.get("launch", "")),
                tuple(os.path.normcase(a) for a in g.get("args", ())))  # ROMs share their emulator

    def add_games(self, found):
        added = 0
        with self.lock:
            keys = {self.key(g) for g in self.games}
            for g in found:
                k = self.key(g)
                if k in keys:
                    continue
                g.setdefault("id", uuid.uuid4().hex[:12])
                g.setdefault("playtime", 0)
                g.setdefault("last_played", None)
                g.setdefault("installed", True)  # games from a disk scan are installed
                g.setdefault("added", int(time.time()))  # for "Sort: date added"
                self.games.append(g)
                keys.add(k)
                added += 1
        if added:
            self.save()
        return added

    def sync_installed(self, source, found, also_installed=()):
        """After a disk scan of one store: mark each of its games installed or not,
        and copy the folder, start command and Epic's "updating" flag from the scan.
        `found` = the installed games the scan found; `also_installed` = extra source ids that
        are installed elsewhere (Epic games Legendary installed). Returns True if anything changed."""
        by_key = {self.key(g): g for g in found}
        changed = False
        with self.lock:
            for g in self.games:
                if g["source"] != source:
                    continue
                f = by_key.get(self.key(g))
                installed = bool(f and f.get("installed", True)) or g.get("source_id") in also_installed
                if f:
                    for k in ("install_dir", "launch", "launch_cmd"):
                        if f.get(k) and g.get(k) != f[k]:
                            g[k] = f[k]
                            changed = True
                updating = bool(f and f.get("updating"))
                if bool(g.get("updating")) != updating:
                    g["updating"] = updating
                    changed = True
                if g.get("installed", True) != installed:
                    g["installed"] = installed
                    changed = True
        if changed:
            self.save()
        return changed

    def get(self, gid):
        with self.lock:
            return next((g for g in self.games if g["id"] == gid), None)

    def remove(self, gid):
        with self.lock:
            self.games = [g for g in self.games if g["id"] != gid]
        self.save()
