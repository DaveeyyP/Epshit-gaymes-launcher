"""Discord activity: shows on your Discord profile that you're in the launcher, or which game
you're playing (with its cover and a timer).

Talks to the Discord desktop app directly through its local connection (a named pipe called
discord-ipc-0 ... 9), the same way games do. Needs DISCORD_APP_ID in config.py: a free application
from https://discord.com/developers/applications. If Discord isn't running, it quietly tries again.
"""

import json
import os
import socket
import struct
import sys
import threading
import time
import uuid

from .config import APP_NAME, DATA_DIR, DISCORD_APP_ID

LOG_FILE = os.path.join(DATA_DIR, "discord.log")
# the name of the image uploaded to your Discord application (Rich Presence -> Art Assets)
LOGO = "discord_logo_wide"


def discord_available():
    return bool(DISCORD_APP_ID)


def log(text):
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S  ") + text + "\n")
    except OSError:
        pass


class DiscordNotRunning(Exception):
    pass


class DiscordError(Exception):
    pass


class DiscordIPC:
    """A minimal client for Discord's local connection: messages are an 8-byte header
    (operation, length) followed by JSON."""

    HANDSHAKE, FRAME, CLOSE = 0, 1, 2

    def __init__(self, client_id):
        self.client_id = str(client_id)
        self.pipe = self.sock = None

    def connect(self):
        errors = []
        if sys.platform == "win32":
            places = [rf"\\.\pipe\discord-ipc-{i}" for i in range(10)]
        else:  # Linux: normal Discord, the Flatpak and Snap ones, and Vesktop
            run = os.environ.get("XDG_RUNTIME_DIR") or os.environ.get("TMPDIR") or "/tmp"
            dirs = [run, os.path.join(run, "app", "com.discordapp.Discord"), os.path.join(run, "snap.discord"),
                    os.path.join(run, ".flatpak", "dev.vencord.Vesktop", "xdg-run"), "/tmp"]
            places = [os.path.join(d, f"discord-ipc-{i}") for d in dict.fromkeys(dirs) for i in range(10)]
        for place in places:
            try:
                if sys.platform == "win32":
                    self.pipe = open(place, "r+b", buffering=0)
                else:
                    if not os.path.exists(place):
                        raise FileNotFoundError(place)
                    self.sock = socket.socket(socket.AF_UNIX)
                    self.sock.connect(place)
                break
            except OSError as e:
                errors.append(f"{os.path.basename(place)}: {type(e).__name__}")
                if self.sock:
                    self.sock.close()
                self.pipe = self.sock = None
        else:
            raise DiscordNotRunning("no Discord connection found (" + ", ".join(errors[:3]) + ", ...)")
        self._send(self.HANDSHAKE, {"v": 1, "client_id": self.client_id})
        op, data = self._recv()
        if op == self.CLOSE or data.get("evt") == "ERROR":
            raise DiscordError(data.get("message") or data.get("data", {}).get("message") or str(data))

    def set_activity(self, activity):
        self._send(self.FRAME, {"cmd": "SET_ACTIVITY", "nonce": str(uuid.uuid4()),
                                "args": {"pid": os.getpid(), "activity": activity}})
        op, data = self._recv()
        if op == self.CLOSE or data.get("evt") == "ERROR":
            raise DiscordError(data.get("data", {}).get("message") or data.get("message") or str(data))

    def close(self):
        try:
            self._send(self.CLOSE, {})
        except Exception:
            pass
        for h in (self.pipe, self.sock):
            try:
                if h:
                    h.close()
            except Exception:
                pass
        self.pipe = self.sock = None

    def _send(self, op, payload):
        body = json.dumps(payload).encode("utf-8")
        data = struct.pack("<II", op, len(body)) + body
        if self.pipe:
            self.pipe.write(data)
            self.pipe.flush()
        else:
            self.sock.sendall(data)

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.pipe.read(n - len(buf)) if self.pipe else self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("Discord closed the connection")
            buf += chunk
        return buf

    def _recv(self):
        op, length = struct.unpack("<II", self._read(8))
        return op, json.loads(self._read(length) or b"{}")


def to_discord(a):
    """Our flat activity dict -> the shape Discord expects."""
    out = {"type": 0}
    for key in ("name", "details", "state"):
        if a.get(key):
            out[key] = a[key]
    if a.get("start"):
        out["timestamps"] = {"start": a["start"]}
    assets = {k: a[k] for k in ("large_image", "large_text", "small_image", "small_text") if a.get(k)}
    if assets:
        out["assets"] = assets
    return out


class DiscordPresence(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True, name="discord")
        self.want = None          # the activity to show (dict for Presence.update), or None
        self.shown = None
        self.rpc = None
        self.simple = 0           # if Discord refuses the activity: 1 = without the custom name, 2 = no cover link either
        self.changed = threading.Event()
        self.stopping = False
        self.status = "Connecting…" if DISCORD_APP_ID else None  # None: not set up, not shown

    def show(self, activity):
        """Sets what Discord should show (None = nothing). Sent only when it changes."""
        if activity != self.want:
            self.want = activity
            self.changed.set()

    def _plain(self, activity):
        """A simpler activity, for Discord versions that refuse a custom name or cover link."""
        a = dict(activity)
        if self.simple >= 1:
            a.pop("name", None)
        if self.simple >= 2 and str(a.get("large_image", "")).startswith("http"):
            a["large_image"] = LOGO
        return a

    def run(self):
        if not discord_available():
            return
        retry_at = 0
        while not self.stopping:
            self.changed.wait(15)
            self.changed.clear()
            if self.stopping:
                break
            want = self.want
            if want == self.shown and self.rpc:
                continue
            if time.monotonic() < retry_at:
                continue
            try:
                if not self.rpc:
                    rpc = DiscordIPC(DISCORD_APP_ID)
                    rpc.connect()
                    self.rpc, self.shown = rpc, None
                    self.status = "Connected"
                    log("connected")
            except Exception as e:
                self.rpc = None
                self.status = ("Discord isn't running (open the Discord desktop app)"
                               if isinstance(e, DiscordNotRunning) else f"Can't connect: {type(e).__name__}: {e}")
                log(f"connect failed: {type(e).__name__}: {e}")
                retry_at = time.monotonic() + 20
                continue
            try:
                if want:
                    self.rpc.set_activity(to_discord(self._plain(want)))
                    self.status = f"Showing: {want['details']}"
                else:
                    self.rpc.set_activity(None)
                    self.status = "Connected"
                self.shown = want
            except Exception as e:
                log(f"update failed (level {self.simple}): {type(e).__name__}: {e}")
                if want and self.simple < 2 and isinstance(e, DiscordError):
                    self.simple += 1            # Discord refused it: try a plainer activity right away
                    self.changed.set()
                    continue
                self.status = f"Error: {type(e).__name__}: {e}"
                try:
                    self.rpc.close()
                except Exception:
                    pass
                self.rpc = None
                retry_at = time.monotonic() + 20
        try:
            if self.rpc:
                self.rpc.set_activity(None)
                self.rpc.close()
        except Exception:
            pass

    def stop(self):
        self.stopping = True
        self.changed.set()


def activity_for(g, started, image, store_name, played):
    """What Discord shows while playing game g."""
    return dict(
        name=g["name"],                       # "Playing <game>"
        details=g["name"],
        state=f"via {APP_NAME}",
        start=int(started),                   # Discord counts up "00:42 elapsed" from this
        large_image=image or LOGO,
        large_text=f"{g['name']}  ·  {played} played" if played else g["name"],
        small_image=LOGO,
        small_text=f"{APP_NAME}  ·  {store_name}" if store_name else APP_NAME,
    )


def browsing_activity(opened_at, game_count):
    """What Discord shows while the launcher is open and no game is running."""
    return dict(
        details="Browsing the library",
        state=f"{game_count} games",
        start=int(opened_at),                 # how long the launcher has been open
        large_image=LOGO,
        large_text=APP_NAME,
    )
