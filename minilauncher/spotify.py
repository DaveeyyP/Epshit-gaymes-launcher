"""The music player: shows and controls the Spotify desktop app.

Two ways in, used together:
  1. The system's media controls (Windows: "Global System Media Transport Controls", the same thing the
     volume popup and lock screen show; Linux: MPRIS through `playerctl`). Works with Free and Premium,
     with any Spotify version (also the Microsoft Store one), with nothing to set up. Gives: song,
     artist, cover, progress, play/pause, next/previous, seek.
  2. A Spicetify extension inside the Spotify app (spicetify_bridge.py), which talks to the launcher
     over a local WebSocket protected by a private key. Adds: account name and plan, your playlists,
     search, play a song/artist/playlist, shuffle, repeat, volume. Needs Spotify from spotify.com
     (Spicetify doesn't work with the Microsoft Store version).

Spotify's own rules still apply to every account: the launcher only asks the Spotify app to do what it
would do if you clicked it there (Free accounts get Spotify's Free behaviour, ads included).
"""

import asyncio
import base64
import configparser
import glob
import hashlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time

import psutil

from . import crashlog
from .config import DATA_DIR
from .spicetify_bridge import EXTENSION_NAME, EXTENSION_VERSION, extension_source
from .spotify_api import ApiError, SpotifyAPI
from .system import IS_WIN, HOME, open_uri
from .builtin_player import BuiltinPlayer, NAME as PLAYER_NAME

LINK_PORT = 47853                          # the WebSocket the Spicetify extension connects to
LINK_FILE = os.path.join(DATA_DIR, "spotify_link.json")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
FROZEN = getattr(sys, "frozen", False)
WIN_MEDIA_PACKAGES = ["winrt-runtime", "winrt-Windows.Foundation", "winrt-Windows.Foundation.Collections",
                      "winrt-Windows.Media.Control", "winrt-Windows.Storage.Streams"]


def now_ms():
    return int(time.time() * 1000)


# ======================================================================== the Spicetify side
def link_key():
    """The private key the extension must send first (so web pages can't control your music)."""
    try:
        with open(LINK_FILE, encoding="utf-8") as f:
            key = json.load(f).get("key")
            if isinstance(key, str) and len(key) >= 20:
                return key
    except (OSError, ValueError, AttributeError):
        pass
    key = secrets.token_urlsafe(24)
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(LINK_FILE, "w", encoding="utf-8") as f:
        json.dump({"key": key}, f)
    return key


def find_spicetify():
    found = shutil.which("spicetify")
    if found:
        return found
    if IS_WIN:
        places = [os.path.join(os.environ.get("LOCALAPPDATA", ""), "spicetify", "spicetify.exe")]
    else:
        places = [os.path.join(HOME, ".spicetify", "spicetify"), os.path.join(HOME, ".local", "bin", "spicetify")]
    return next((p for p in places if os.path.isfile(p)), None)


def spicetify_userdata():
    if IS_WIN:
        return os.path.join(os.environ.get("APPDATA", ""), "spicetify")
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "spicetify")


def spicetify_config():
    """Spicetify's config-xpui.ini as a dict of sections (empty if there's none)."""
    cp = configparser.ConfigParser(interpolation=None, strict=False, inline_comment_prefixes=(";",))
    try:
        cp.read(os.path.join(spicetify_userdata(), "config-xpui.ini"), encoding="utf-8")
    except (configparser.Error, OSError):
        return {}
    return {s: dict(cp[s]) for s in cp.sections()}


def spotify_install():
    """'desktop' (from spotify.com), 'store' (Microsoft Store), 'linux', 'flatpak', 'snap' or None."""
    if IS_WIN:
        if os.path.isfile(os.path.join(os.environ.get("APPDATA", ""), "Spotify", "Spotify.exe")):
            return "desktop"
        if glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages", "SpotifyAB.SpotifyMusic_*")):
            return "store"
        return None
    if os.path.isdir("/var/lib/flatpak/app/com.spotify.Client") or os.path.isdir(
            os.path.join(HOME, ".local/share/flatpak/app/com.spotify.Client")):
        return "flatpak"
    if os.path.isdir("/snap/spotify"):
        return "snap"
    if shutil.which("spotify") or os.path.isdir("/opt/spotify") or os.path.isdir("/usr/share/spotify"):
        return "linux"
    return None


def spotify_running():
    for p in psutil.process_iter(["name"]):
        if (p.info["name"] or "").lower() in ("spotify.exe", "spotify"):
            return True
    return False


def start_hidden():
    """Starts the Spotify app minimized, so music can play without its window showing. True if it was started."""
    kind = spotify_install()
    if not kind or spotify_running():
        return False
    crashlog.log(f"spotify: starting the {kind} app minimized")
    try:
        if kind == "desktop":
            subprocess.Popen([os.path.join(os.environ["APPDATA"], "Spotify", "Spotify.exe"), "--minimized"],
                             creationflags=NO_WINDOW, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif kind == "store":
            open_uri("spotify:")  # (the Store app takes no options: its window is minimized below)
        else:
            cmd = {"flatpak": ["flatpak", "run", "com.spotify.Client", "--minimized"],
                   "snap": ["snap", "run", "spotify", "--minimized"]}.get(kind, ["spotify", "--minimized"])
            subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    except OSError as e:
        crashlog.log(f"spotify: couldn't start it: {e}")
        return False
    threading.Thread(target=_minimize_spotify, daemon=True).start()
    return True


def _minimize_spotify(seconds=20):
    """Minimizes Spotify's window as soon as it shows up (without taking the focus)."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(0.5)
        try:
            if IS_WIN:
                if _minimize_windows():
                    return
            elif shutil.which("xdotool"):  # (X11; on Wayland windows can't be minimized by another program)
                r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "spotify"], capture_output=True, text=True, timeout=5)
                ids = r.stdout.split()
                for wid in ids:
                    subprocess.run(["xdotool", "windowminimize", wid], capture_output=True, timeout=5)
                if ids:
                    return
            else:
                return
        except Exception as e:
            crashlog.log(f"spotify: minimizing failed: {e!r}")
            return


def _minimize_windows():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.windll.user32
    pids = {p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "spotify.exe"}
    found = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _):
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in pids and user32.IsWindowVisible(hwnd) and user32.GetWindowTextLengthW(hwnd) > 0:
            found.append(hwnd)
        return True
    user32.EnumWindows(each, 0)
    for hwnd in found:
        user32.ShowWindow(hwnd, 7)  # SW_SHOWMINNOACTIVE: minimized, focus stays where it is
    return bool(found)


def spicetify_status():
    """What the music panel shows under "Spicetify"."""
    exe = find_spicetify()
    cfg = spicetify_config()
    exts = [e.strip() for e in cfg.get("AdditionalOptions", {}).get("extensions", "").split("|") if e.strip()]
    spotify_path = cfg.get("Setting", {}).get("spotify_path", "")
    ext_file = os.path.join(spicetify_userdata(), "Extensions", EXTENSION_NAME)
    return {
        "installed": bool(exe),
        "bridge": EXTENSION_NAME in exts and os.path.isfile(ext_file),
        "spotifyPathOk": bool(spotify_path) and os.path.isdir(spotify_path),
        "spotify": spotify_install(),
    }


def _run(cmd, answer=None, timeout=180):
    p = subprocess.run(cmd, input=answer, capture_output=True, text=True, timeout=timeout,
                       creationflags=NO_WINDOW, errors="replace")
    return p.returncode, (p.stdout + p.stderr).strip()


def install_bridge():
    """Writes the extension, turns it on and re-applies Spicetify. Returns (ok, message)."""
    exe = find_spicetify()
    if not exe:
        return False, "Spicetify isn't installed."
    kind = spotify_install()
    if kind == "store":
        return False, ("Your Spotify is the Microsoft Store version, which Spicetify can't change.\n\n"
                       "Uninstall it, install Spotify from spotify.com/download, sign in, close it, "
                       "then click Connect again.")
    if kind in ("flatpak", "snap"):
        return False, (f"Spotify is installed as a {kind}. Spicetify needs write access to Spotify's files "
                       "first (see spicetify.app/docs/advanced-usage/installation), then click Connect again.")
    folder = os.path.join(spicetify_userdata(), "Extensions")
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, EXTENSION_NAME), "w", encoding="utf-8") as f:
        f.write(extension_source(LINK_PORT, link_key()))
    log = []
    exts = spicetify_config().get("AdditionalOptions", {}).get("extensions", "")
    if EXTENSION_NAME not in exts.split("|"):
        code, out = _run([exe, "config", "extensions", EXTENSION_NAME])
        log.append(out)
        if code:
            return False, "Spicetify couldn't add the extension:\n" + out[-800:]
    # after a Spotify update Spicetify needs a fresh backup first ("backup apply"); it may ask y/n
    code, out = _run([exe, "backup", "apply"], answer="y\ny\ny\n")
    log.append(out)
    if code:
        code, out = _run([exe, "apply"], answer="y\ny\n")
        log.append(out)
    crashlog.log("spicetify apply: " + " | ".join(log)[-1500:])
    if code:
        return False, "Spicetify couldn't apply the changes:\n" + out[-800:]
    return True, "Connected. Spotify restarts once; after that the launcher gets your playlists and search."


def remove_bridge():
    exe = find_spicetify()
    if not exe:
        return False, "Spicetify isn't installed."
    code, out = _run([exe, "config", "extensions", EXTENSION_NAME + "-"])
    if not code:
        code, out = _run([exe, "apply"], answer="y\n")
    try:
        os.remove(os.path.join(spicetify_userdata(), "Extensions", EXTENSION_NAME))
    except OSError:
        pass
    return (not code), ("Removed." if not code else out[-800:])


# ======================================================================== a tiny WebSocket server
class LinkServer(threading.Thread):
    """ws://127.0.0.1:LINK_PORT. One client at a time: the Spicetify extension, after it sent the key."""

    def __init__(self, on_message, on_change):
        super().__init__(daemon=True, name="spotify-link")
        self.on_message, self.on_change = on_message, on_change
        self.key = link_key()
        self.client = None
        self.send_lock = threading.Lock()
        self.error = None
        self.sock = None
        self.version = 0             # the extension's version (an older one: click Reconnect to update it)

    def run(self):
        try:
            self.sock = socket.create_server(("127.0.0.1", LINK_PORT))
        except OSError as e:  # (another copy of the launcher has it)
            self.error = str(e)
            return
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(conn,), daemon=True).start()

    @staticmethod
    def _read_exact(conn, n):
        data = b""
        while len(data) < n:
            chunk = conn.recv(n - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    def _read_frame(self, conn):
        """One whole message (text), or None for close."""
        parts = []
        while True:
            b1, b2 = self._read_exact(conn, 2)
            fin, op = b1 & 0x80, b1 & 0x0F
            n = b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._read_exact(conn, 2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._read_exact(conn, 8))[0]
            if n > 8 * 1024 * 1024:
                raise ConnectionError("too big")
            mask = self._read_exact(conn, 4) if b2 & 0x80 else None
            data = self._read_exact(conn, n)
            if mask:
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
            if op == 8:
                return None
            if op == 9:  # ping -> pong
                self._send_raw(conn, 0xA, data)
                continue
            if op == 0xA:
                continue
            parts.append(data)
            if fin:
                return b"".join(parts).decode("utf-8", "replace")

    def _send_raw(self, conn, op, data):
        head = bytes([0x80 | op])
        n = len(data)
        if n < 126:
            head += bytes([n])
        elif n < 65536:
            head += bytes([126]) + struct.pack(">H", n)
        else:
            head += bytes([127]) + struct.pack(">Q", n)
        with self.send_lock:
            conn.sendall(head + data)

    def send(self, obj):
        conn = self.client
        if not conn:
            return False
        try:
            self._send_raw(conn, 1, json.dumps(obj).encode("utf-8"))
            return True
        except OSError:
            return False

    def serve(self, conn):
        conn.settimeout(10)
        try:
            head = b""
            while b"\r\n\r\n" not in head:
                chunk = conn.recv(4096)
                if not chunk or len(head) > 16384:
                    return conn.close()
                head += chunk
            lines = head.split(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
            headers = {k.strip().lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:])}
            key = headers.get("sec-websocket-key")
            if not key or "websocket" not in headers.get("upgrade", "").lower():
                conn.sendall(b"HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\n\r\n")
                return conn.close()
            accept = base64.b64encode(hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode()).digest())
            conn.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                         b"Sec-WebSocket-Accept: " + accept + b"\r\n\r\n")
            hello = json.loads(self._read_frame(conn) or "{}")
            if hello.get("type") != "hello" or not secrets.compare_digest(str(hello.get("key", "")), self.key):
                self._send_raw(conn, 8, b"")
                return conn.close()
            self.version = hello.get("version") or 0
            conn.settimeout(None)
            old, self.client = self.client, conn
            if old:
                try:
                    old.close()
                except OSError:
                    pass
            self.on_change(True)
            while True:
                text = self._read_frame(conn)
                if text is None:
                    break
                try:
                    self.on_message(json.loads(text))
                except ValueError:
                    pass
        except (OSError, ConnectionError, ValueError, UnicodeDecodeError):
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass
            if self.client is conn:
                self.client = None
                self.on_change(False)


# ======================================================================== the system's media controls
class WindowsMedia:
    """Spotify's session in Windows' media controls (works for every Spotify version and account)."""

    def __init__(self):
        self.ok = False
        self.error = None
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
                GlobalSystemMediaTransportControlsSessionPlaybackStatus as Status)
            self.Manager, self.Status = Manager, Status
            self.ok = True
        except Exception as e:  # (pip install winrt-Windows.Media.Control ... ; see WIN_MEDIA_PACKAGES)
            self.error = str(e)
            return
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True, name="media").start()
        self.manager = None
        self.cover_for = None        # (title, artist) the cover belongs to
        self.cover = None            # JPEG/PNG bytes

    def call(self, coro, timeout=5):
        return asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout)

    async def _session(self):
        if self.manager is None:
            self.manager = await self.Manager.request_async()
        for s in self.manager.get_sessions():
            if "spotify" in (s.source_app_user_model_id or "").lower():
                return s
        return None

    async def _read_cover(self, ref):
        from winrt.windows.storage.streams import Buffer, InputStreamOptions, DataReader
        stream = await ref.open_read_async()
        size = int(stream.size)
        if not size or size > 8 * 1024 * 1024:
            return None
        buf = Buffer(size)
        buf = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
        try:
            return bytes(memoryview(buf))
        except TypeError:
            reader = DataReader.from_buffer(buf)
            data = bytearray(buf.length)
            reader.read_bytes(data)
            return bytes(data)

    async def _state(self):
        s = await self._session()
        if not s:
            return None
        props = await s.try_get_media_properties_async()
        info = s.get_playback_info()
        tl = s.get_timeline_properties()
        playing = info.playback_status == self.Status.PLAYING
        pos = tl.position.total_seconds() * 1000
        end = tl.end_time.total_seconds() * 1000
        try:  # Spotify updates the position only now and then: add the time since then
            if playing and tl.last_updated_time and tl.last_updated_time.year > 2000:
                pos += max(0.0, time.time() - tl.last_updated_time.timestamp()) * 1000
        except (OverflowError, OSError, ValueError):
            pass
        key = (props.title, props.artist)
        if key != self.cover_for:
            self.cover_for, self.cover = key, None
            if props.thumbnail:
                try:
                    self.cover = await self._read_cover(props.thumbnail)
                except Exception:
                    self.cover = None
        return {
            "track": {"title": props.title or "", "artist": props.artist or "", "album": props.album_title or "",
                      "cover": ("local:" + hashlib.md5(self.cover).hexdigest()[:12]) if self.cover else None,
                      "duration": int(end) if end > 0 else 0, "uri": None, "isAd": False},
            "playing": playing, "position": int(min(pos, end) if end > 0 else pos),
        } if props.title else {"track": None, "playing": playing, "position": 0}

    def state(self):
        try:
            return self.call(self._state())
        except OSError:  # (Windows' media service restarted, e.g. Spotify closed: connect again next time)
            self.manager = None
            return None

    async def _do(self, cmd, arg):
        s = await self._session()
        if not s:
            return False
        if cmd == "toggle":
            return await s.try_toggle_play_pause_async()
        if cmd == "next":
            return await s.try_skip_next_async()
        if cmd == "previous":
            return await s.try_skip_previous_async()
        if cmd == "seek":
            return await s.try_change_playback_position_async(int(max(0, arg)) * 10000)  # ms -> 100 ns
        return False

    def command(self, cmd, arg=None):
        return self.call(self._do(cmd, arg))


class LinuxMedia:
    """Spotify over MPRIS, through `playerctl` (in every distro's packages)."""

    FIELDS = "{{status}}\t{{xesam:title}}\t{{xesam:artist}}\t{{xesam:album}}\t{{mpris:artUrl}}\t{{mpris:length}}\t{{position}}"

    def __init__(self):
        self.exe = shutil.which("playerctl")
        self.ok = bool(self.exe)
        self.error = None if self.ok else "playerctl isn't installed"
        self.cover = None

    def _ctl(self, *args):
        return subprocess.run([self.exe, "-p", "spotify", *args], capture_output=True, text=True, timeout=3)

    def state(self):
        p = self._ctl("metadata", "--format", self.FIELDS)
        if p.returncode or not p.stdout.strip():
            return None
        parts = (p.stdout.rstrip("\n").split("\t") + [""] * 7)[:7]
        status, title, artist, album, art, length, pos = parts
        num = lambda v: int(v) // 1000 if v.strip().isdigit() else 0  # microseconds -> ms
        art = art.replace("https://open.spotify.com/image/", "https://i.scdn.co/image/")
        return {"track": {"title": title, "artist": artist, "album": album,
                          "cover": art if art.startswith("https://") else None,
                          "duration": num(length), "uri": None, "isAd": False} if title else None,
                "playing": status == "Playing", "position": num(pos)}

    def command(self, cmd, arg=None):
        args = {"toggle": ["play-pause"], "next": ["next"], "previous": ["previous"],
                "seek": ["position", str(max(0, (arg or 0)) / 1000)]}.get(cmd)
        return bool(args) and self._ctl(*args).returncode == 0


# ======================================================================== the player
class Spotify:
    """Combines the ways in (Spicetify, your account through the Web API, the system's media controls);
    tells the page when something changes (on_change(state))."""

    LINK_ONLY = {"shuffle", "repeat", "volume", "play", "playlists", "search"}
    BASIC = {"toggle", "next", "previous", "seek"}

    def __init__(self, on_change):
        self.on_change = on_change
        self.media = None
        self.link = LinkServer(self._link_message, self._link_changed)
        self.linked = False
        self.link_state = None       # the newest state the extension sent
        self.pending = {}            # request id -> [Event, reply]
        self.req_id = 0
        self.running = False
        self.last_key = None
        self.last_pos = None         # (position, time) last sent to the page
        self.setup = {}
        self.setup_checked = 0
        self.stop_flag = threading.Event()
        self.wake = threading.Event()
        self.current = self._empty()
        self.api = SpotifyAPI()      # your Spotify account through the official Web API (spotify_api.py)
        self.player = BuiltinPlayer(self._player_changed, self._player_blocked)  # plays without the Spotify app (builtin_player.py)
        self.api.wake_device = self.wake_device
        self.api.prefer_device = PLAYER_NAME if self.player.enabled else None
        self.api_state = None
        self.api_next = 0            # when to ask the API again (every 3 s; sooner after a command)
        self.api_at = 0              # when api_state was fetched

    @staticmethod
    def _empty():
        return {"source": None, "running": False, "account": None, "track": None, "playing": False,
                "position": 0, "at": now_ms(), "shuffle": None, "repeat": None, "volume": None}

    def start(self):
        self.link.start()
        threading.Thread(target=self._loop, daemon=True, name="spotify").start()
        self.player.autostart()

    def stop(self):
        self.stop_flag.set()
        self.wake.set()
        self.player.stop()

    # ---- something to play on, when nothing is open
    def _player_changed(self):
        self.api.prefer_device = PLAYER_NAME if self.player.enabled else None
        self.api_next = 0
        self.wake.set()

    def _player_blocked(self):
        """Spotify refused the built-in player's songs: carry on in the Spotify app, started minimized."""
        self.api.prefer_device = None
        started = start_hidden()
        try:
            device = self.api.find_device(seconds=25 if started else 3)
            if device:
                self.api.transfer(device["id"], play=True)
                crashlog.log("spotify: moved the music to the Spotify app")
        except ApiError as e:
            crashlog.log(f"spotify: couldn't move the music to the Spotify app: {e}")
        self.api_next = 0
        self.wake.set()

    def wake_device(self):
        """Nothing is playing anywhere and you pressed play: start the built-in player (if it's on), or else
        the Spotify app, minimized. True if something was started (the caller waits for it to show up)."""
        if self.player.enabled and self.player.engine:
            self.player.start()
            return self.player.wait_ready(15)
        return start_hidden()

    # ---- the extension
    def _link_changed(self, connected):
        self.linked = connected
        if not connected:
            self.link_state = None
        crashlog.log("spotify: Spicetify bridge " + ("connected" if connected else "disconnected"))
        self.wake.set()

    def _link_message(self, msg):
        if msg.get("type") == "log":  # (what the extension found, for errors.log)
            crashlog.log("spicetify " + str(msg.get("text", ""))[:500])
        elif msg.get("type") == "state":
            self.link_state = msg
            self.wake.set()
        elif "id" in msg and msg["id"] in self.pending:
            entry = self.pending[msg["id"]]
            entry[1] = msg
            entry[0].set()

    def request(self, cmd, *args, timeout=10):
        if not self.linked:
            raise RuntimeError("Spicetify isn't connected")
        self.req_id += 1
        rid = self.req_id
        entry = self.pending[rid] = [threading.Event(), None]
        try:
            if not self.link.send({"id": rid, "cmd": cmd, "args": list(args)}):
                raise RuntimeError("Spotify didn't answer")
            if not entry[0].wait(timeout):
                raise RuntimeError("Spotify didn't answer in time")
            reply = entry[1]
            if reply.get("error"):
                raise RuntimeError(reply["error"])
            return reply.get("result")
        finally:
            self.pending.pop(rid, None)

    # ---- the loop: watches, merges and reports
    def _loop(self):
        if IS_WIN:
            self.media = WindowsMedia()
        else:
            self.media = LinuxMedia()
        n = 0
        while not self.stop_flag.is_set():
            try:
                if n % 3 == 0:
                    self.running = spotify_running()
                if time.time() - self.setup_checked > 20:
                    self.check_setup()
                self._update()
            except Exception as e:
                crashlog.log(f"spotify: {e!r}")
            n += 1
            self.wake.wait(1.0)
            self.wake.clear()

    def check_setup(self):
        self.setup_checked = time.time()
        st = spicetify_status()
        st["mediaOk"] = bool(self.media and self.media.ok)
        st["mediaError"] = self.media.error if self.media else None
        st["canInstallMedia"] = IS_WIN and not FROZEN and not st["mediaOk"]
        st["linkError"] = self.link.error
        st["os"] = "windows" if IS_WIN else "linux"
        self.setup = st

    def _update(self):
        state = self._empty()
        state["running"] = self.running
        ls = self.link_state if self.linked else None
        if ls:
            state.update(source="spicetify", account=ls.get("account"), track=ls.get("track"),
                         playing=bool(ls.get("playing")), position=int(ls.get("position") or 0),
                         shuffle=ls.get("shuffle"), repeat=ls.get("repeat"), volume=ls.get("volume"),
                         context=ls.get("context"))
            state["running"] = True
        elif self.api.connected and self._api_state():
            a = dict(self.api_state)
            if a.get("playing"):  # (asked every 3 s: in between, the song keeps playing)
                a["position"] += int((time.time() - self.api_at) * 1000)
                if a.get("track") and a["track"].get("duration"):
                    a["position"] = min(a["position"], a["track"]["duration"])
            state.update(a, source="api", account=self.api.account())
            state["running"] = True
        elif self.running and self.media and self.media.ok:
            got = self.media.state()
            if got:
                state.update(got, source="system")
        if not ls and self.api.connected and self.player.ready():
            state["running"] = True       # (the built-in player is ready to play, even with nothing playing)
            state["source"] = state["source"] or "api"
            state["account"] = state["account"] or self.api.account()
        state["setup"] = dict(self.setup, extOld=self.linked and self.link.version < EXTENSION_VERSION)
        state["linked"] = self.linked
        state["full"] = self.linked or self.api.connected  # playlists, search, shuffle, repeat, volume
        state["api"] = self.api.status()
        state["player"] = self.player.status()
        self._publish(state)

    def _api_state(self):
        """The API's view of the player, asked every 3 s (None: nothing active, or the API failed)."""
        if time.time() >= self.api_next:
            self.api_next = time.time() + 3
            try:
                self.api_state = self.api.state()
                self.api_at = time.time()
                self.api.error = None
            except ApiError as e:
                self.api_state = None
                if str(e) != "NO_ACTIVE_DEVICE":
                    self.api.error = str(e)
        return self.api_state

    def _publish(self, state):
        t = now_ms()
        state["at"] = t
        key = json.dumps({k: v for k, v in state.items() if k not in ("position", "at")}, sort_keys=True)
        predicted = None
        if self.last_pos:
            p, at = self.last_pos
            predicted = p + ((t - at) if self.current.get("playing") else 0)
        self.current = state
        if key != self.last_key or predicted is None or abs(predicted - state["position"]) > 1500:
            self.last_key = key
            self.last_pos = (state["position"], t)
            self.on_change(state)

    # ---- what the page can ask for
    def snapshot(self):
        return self.current

    def cover_bytes(self):
        return getattr(self.media, "cover", None)

    def command(self, cmd, arg=None):
        if self.linked:
            self.request(cmd, *([] if arg is None else [arg]))
        elif self.api.connected:
            try:
                self.api.command(cmd, arg, self.current)
            except ApiError as e:
                if self.player.enabled and self.player.state == "signin":
                    raise RuntimeError("Finish signing in to the built-in player in your browser first.")
                if self.player.enabled and self.player.error:
                    raise RuntimeError(self.player.error)
                # (e.g. no Premium: the basic buttons still work through the system's media controls)
                if cmd in self.BASIC and self.media and self.media.ok:
                    self.media.command(cmd, arg)
                else:
                    raise RuntimeError(str(e))
            self.api_next = time.time() + 0.6  # (Spotify needs a moment before it reports the change)
        elif cmd in self.LINK_ONLY:
            raise RuntimeError("This needs Spicetify or your Spotify account connected")
        else:
            if cmd == "toggle" and not self.running and start_hidden():  # nothing open: start Spotify minimized
                self._wait_for(lambda: self.linked or (self.media and self.media.ok and self.media.state()), 25)
                if self.linked:
                    return self.command(cmd, arg)
            if self.media and self.media.ok:
                self.media.command(cmd, arg)
            else:
                raise RuntimeError("Spotify isn't reachable")
        self.wake.set()
        return True

    def _wait_for(self, ok, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.running = spotify_running()
            if ok():
                return True
            time.sleep(0.5)
        return False

    def playlists(self):
        if self.linked:
            return self.request("playlists", timeout=20)
        try:
            return self.api.library()
        except ApiError as e:
            raise RuntimeError(str(e))

    def search(self, q):
        if self.linked:
            return self.request("search", q, timeout=15)
        try:
            return self.api.search(q)
        except ApiError as e:
            raise RuntimeError(str(e))

    def install_media_support(self):
        """Dev copy only (the exe has it built in): pip-installs the Windows media packages."""
        p = subprocess.run([sys.executable, "-m", "pip", "install", "--upgrade", *WIN_MEDIA_PACKAGES],
                           capture_output=True, text=True, timeout=600, creationflags=NO_WINDOW)
        if p.returncode:
            return False, (p.stdout + p.stderr)[-800:]
        self.media = WindowsMedia()
        self.check_setup()
        self.wake.set()
        return self.media.ok, "Installed." if self.media.ok else (self.media.error or "")
