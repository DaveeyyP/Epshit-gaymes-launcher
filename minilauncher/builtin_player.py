"""The built-in player: plays Spotify without the Spotify app (Spotify Premium).

It runs librespot (an open-source Spotify player, github.com/librespot-org/librespot) in the background,
with no window. In Spotify it shows up as a speaker called "Epshit Gaymes Launcher", like a phone or a
smart speaker would; the launcher's music player controls it through your Spotify account (spotify_api.py).

The first time, librespot opens Spotify's own sign-in page in your browser (the launcher never sees your
password); its saved sign-in (credentials.json in the data folder's "spotify_player" folder) is used
after that. Uses about 20-40 MB of memory, instead of the Spotify app's few hundred."""

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time

from .config import DATA_DIR
from .system import IS_WIN
from . import crashlog

NAME = "Epshit Gaymes Launcher"   # the speaker's name in Spotify
HOME = os.path.join(DATA_DIR, "spotify_player")
SETTINGS = os.path.join(HOME, "settings.json")
LOG = os.path.join(HOME, "player.log")
EXE = "librespot.exe" if IS_WIN else "librespot"


def find_engine():
    """librespot, as shipped with the launcher (minilauncher/bin), or one installed on the system."""
    here = os.path.dirname(os.path.abspath(__file__))
    for base in (getattr(sys, "_MEIPASS", None), here):
        if base:
            for p in (os.path.join(base, "bin", EXE), os.path.join(base, "minilauncher", "bin", EXE)):
                if os.path.isfile(p):
                    return p
    return shutil.which("librespot")


class BuiltinPlayer:
    BLOCKED = ("Spotify won't give the built-in player your songs: it refuses the decryption keys for this account. "
               "This is a known problem with the open-source player (mostly newer Spotify accounts), not something "
               "the launcher can fix. Music plays through Spotify in the background instead.")

    def __init__(self, on_change, on_blocked=None):
        self.on_change = on_change
        self.on_blocked = on_blocked  # called when Spotify refuses this account's songs (see _line)
        self.key_errors = 0
        self.engine = find_engine()
        self.proc = None
        self.lock = threading.Lock()
        self.state = "off"           # off / starting / signin / ready / error
        self.error = None
        self.signin_url = None
        self.crashes = []
        self.wanted = False          # we want it running (turned on)
        self.enabled = self._load().get("enabled", False)

    # ---- settings
    def _load(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _save(self):
        os.makedirs(HOME, exist_ok=True)
        with open(SETTINGS, "w", encoding="utf-8") as f:
            json.dump({"enabled": self.enabled}, f)

    def signed_in(self):
        return os.path.isfile(os.path.join(HOME, "credentials.json"))

    def status(self):
        return {"available": bool(self.engine), "enabled": self.enabled, "state": self.state,
                "error": self.error, "signedIn": self.signed_in(), "name": NAME, "canOpenSignin": bool(self.signin_url)}

    def ready(self):
        return self.state == "ready" and self.proc is not None and self.proc.poll() is None

    # ---- on / off
    def turn_on(self):
        self.enabled = True
        self._save()
        self.start()

    def turn_off(self):
        self.enabled = False
        self._save()
        self.stop()

    def sign_out(self):
        """Forgets librespot's saved sign-in (and turns the player off)."""
        self.turn_off()
        try:
            os.remove(os.path.join(HOME, "credentials.json"))
        except OSError:
            pass
        self._set("off")

    def autostart(self):
        """At the launcher's start: only if it's on and already signed in (never opens a browser by itself)."""
        if self.enabled and self.signed_in():
            self.start()

    def start(self):
        with self.lock:
            if not self.engine or (self.proc and self.proc.poll() is None):
                return
            os.makedirs(HOME, exist_ok=True)
            self.wanted = True
            self.error = None
            self.signin_url = None
            self.key_errors = 0
            args = [self.engine, "--name", NAME, "--device-type", "computer", "--cache", HOME,
                    "--disable-audio-cache", "--disable-discovery", "--enable-oauth",
                    "--bitrate", "320", "--backend", "rodio", "--initial-volume", "60"]
            log = open(LOG, "w", encoding="utf-8", errors="replace")
            kw = {"creationflags": 0x08000000} if IS_WIN else {"start_new_session": True}  # (no console window)
            try:
                self.proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, **kw)
            except OSError as e:
                log.close()
                self._set("error", f"The built-in player couldn't start: {e}")
                return
            log.close()
            self._set("starting")
            threading.Thread(target=self._watch, args=(self.proc,), daemon=True, name="builtin-player").start()

    def stop(self):
        with self.lock:
            self.wanted = False
            p, self.proc = self.proc, None
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        self._set("off")

    def open_signin(self):
        """Opens Spotify's sign-in page again (if the browser tab was closed)."""
        if self.signin_url:
            from .system import open_uri
            open_uri(self.signin_url)

    def wait_ready(self, seconds=15):
        end = time.time() + seconds
        while time.time() < end:
            if self.ready():
                return True
            if self.state in ("error", "off", "signin"):
                return False
            time.sleep(0.3)
        return self.ready()

    # ---- watching its log
    def _set(self, state, error=None):
        changed = (state, error) != (self.state, self.error)
        self.state, self.error = state, error
        if changed:
            self.on_change()

    def _watch(self, proc):
        pos = 0
        while proc.poll() is None:
            time.sleep(0.5)
            try:
                with open(LOG, encoding="utf-8", errors="replace") as f:
                    f.seek(pos)
                    new = f.read()
                    pos = f.tell()
            except OSError:
                continue
            for line in new.splitlines():
                self._line(line)
        # it ended
        if proc is not self.proc:
            return  # (stopped on purpose, or replaced)
        tail = ""
        try:
            with open(LOG, encoding="utf-8", errors="replace") as f:
                tail = f.read()[-3000:]
        except OSError:
            pass
        crashlog.log(f"built-in player ended (code {proc.returncode}): " + " | ".join(tail.strip().splitlines()[-4:]))
        why = self._reason(tail)
        if why:
            if "Premium" in why:  # (it can't work with this account: off, until you turn it on again)
                self.enabled = False
                self._save()
            self._set("error", why)
            return
        now = time.time()
        self.crashes = [t for t in self.crashes if now - t < 600] + [now]
        if self.wanted and len(self.crashes) <= 3:
            time.sleep(2)
            self.proc = None
            self.start()  # (a network hiccup: start again)
        else:
            self._set("error", "The built-in player keeps stopping. Details are in errors.log.")

    def _line(self, line):
        m = re.search(r"Browse to:\s*(?:\x1b\]8;;)?(https://\S+?)(?:\x1b|\s|$)", line)
        if m:
            self.signin_url = m.group(1)
            self._set("signin")
        elif "Authenticated as" in line:
            self._set("ready")
        elif "error audio key" in line:
            # Spotify refused a song's key; twice in a row (no song loaded in between): it refuses them all
            self.key_errors += 1
            if self.key_errors == 2:
                crashlog.log("built-in player: Spotify refuses the audio keys for this account (librespot #1649)")
                threading.Thread(target=self._blocked, daemon=True).start()
        elif ") loaded" in line:
            self.key_errors = 0
        elif re.search(r"Failed to get Spotify access token|Premium|Bad credentials|LoginFailed", line):
            self.error = self._reason(line) or self.error

    def _blocked(self):
        self.enabled = False
        self._save()
        self.stop()
        self._set("error", self.BLOCKED)
        if self.on_blocked:
            self.on_blocked()

    @staticmethod
    def _reason(text):
        if re.search(r"[Pp]remium", text):
            return "The built-in player needs Spotify Premium."
        if "Failed to get Spotify access token" in text:
            return "Signing in didn't finish. Click “Sign in again” and allow it on Spotify's page."
        if re.search(r"Bad credentials|LoginFailed|BadCredentials", text):
            return "Spotify didn't accept the saved sign-in. Click “Sign in again”."
        if re.search(r"No such device|output device|NoDevice|DeviceNotAvailable", text):
            return "The built-in player found no sound output (headphones or speakers)."
        return None
