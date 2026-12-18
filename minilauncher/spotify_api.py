"""The music player through Spotify's official Web API, with your own Spotify account.

Works with any Spotify app (also the Microsoft Store one, which Spicetify can't change). Needs:
  - a free "app" of yours on developer.spotify.com (its Client ID is pasted into the launcher once),
    with the redirect URI  http://127.0.0.1:47854/callback  (Spotify's rules: the app owner has Premium,
    and up to five people can use it; you add them in the dashboard);
  - Spotify Premium for controlling playback (Spotify's rule for its API).
Sign-in happens in your browser on Spotify's own page (PKCE: no password or secret passes through the
launcher). The tokens stay in your data folder (spotify_api.json).
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from . import crashlog
from .config import DATA_DIR
from .system import open_uri

CALLBACK_PORT = 47854
REDIRECT_URI = f"http://127.0.0.1:{CALLBACK_PORT}/callback"
STORE_FILE = os.path.join(DATA_DIR, "spotify_api.json")
SCOPES = ("user-read-playback-state user-modify-playback-state user-read-currently-playing "
          "playlist-read-private playlist-read-collaborative user-library-read")
API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
DASHBOARD = "https://developer.spotify.com/dashboard"


class ApiError(RuntimeError):
    pass


def _biggest(images):
    images = [i for i in (images or []) if i and i.get("url")]
    if not images:
        return None
    return max(images, key=lambda i: (i.get("width") or 0))["url"]


class SpotifyAPI:
    def __init__(self):
        self.lock = threading.Lock()
        self.data = {}
        self.signing_in = False
        self.error = None            # the last problem, shown in the player
        self.backoff_until = 0       # (Spotify said "too many requests")
        self.user = None
        try:
            with open(STORE_FILE, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass

    # ---- what the player shows
    @property
    def client_id(self):
        return self.data.get("client_id") or ""

    @property
    def connected(self):
        return bool(self.data.get("refresh_token"))

    def status(self):
        return {"clientId": bool(self.client_id), "connected": self.connected, "signingIn": self.signing_in,
                "error": self.error, "redirect": REDIRECT_URI}

    def _save(self):
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = STORE_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f)
        os.replace(tmp, STORE_FILE)

    def set_client_id(self, cid):
        cid = (cid or "").strip()
        if not (len(cid) == 32 and all(c in "0123456789abcdefABCDEF" for c in cid)):
            raise ApiError("That doesn't look like a Client ID (32 letters and numbers, from your app's page).")
        with self.lock:
            self.data = {"client_id": cid}
            self.error = None
            self._save()

    def reset(self):
        """Forgets the Client ID too (to use another app)."""
        with self.lock:
            self.data = {}
            self.user = None
            self.error = None
            self._save()

    def sign_out(self):
        with self.lock:
            self.data = {"client_id": self.client_id} if self.client_id else {}
            self.user = None
            self._save()

    # ---- signing in (in the browser, on Spotify's own page)
    def sign_in(self):
        """Opens Spotify's sign-in page and waits (up to 5 minutes) for it to come back. Returns (ok, text)."""
        if not self.client_id:
            return False, "Paste your app's Client ID first."
        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        state = secrets.token_urlsafe(16)
        got = {}

        class Callback(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                url = urllib.parse.urlparse(self.path)
                if url.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                q = urllib.parse.parse_qs(url.query)
                if q.get("state", [""])[0] == state:
                    got.update(code=q.get("code", [None])[0], error=q.get("error", [None])[0])
                ok = bool(got.get("code"))
                page = ("<h2>Connected to Spotify ✔</h2><p>You can close this tab and go back to the launcher.</p>" if ok
                        else "<h2>Not connected</h2><p>Spotify didn't allow it. Go back to the launcher to try again.</p>")
                body = (f"<html><body style='font-family:Segoe UI,sans-serif;background:#121212;color:#fff;"
                        f"text-align:center;padding-top:15vh'>{page}</body></html>").encode()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        try:
            server = http.server.HTTPServer(("127.0.0.1", CALLBACK_PORT), Callback)
        except OSError:
            return False, f"Port {CALLBACK_PORT} is busy (is another sign-in open?). Try again in a moment."
        server.timeout = 1
        self.signing_in = True
        try:
            open_uri(ACCOUNTS + "/authorize?" + urllib.parse.urlencode({
                "client_id": self.client_id, "response_type": "code", "redirect_uri": REDIRECT_URI,
                "code_challenge_method": "S256", "code_challenge": challenge, "state": state, "scope": SCOPES}))
            end = time.time() + 300
            while not got and time.time() < end:
                server.handle_request()
        finally:
            server.server_close()
            self.signing_in = False
        if not got:
            return False, "Spotify's sign-in page didn't come back (it waits 5 minutes)."
        if not got.get("code"):
            return False, ("Spotify said no: " + (got.get("error") or "?") + ".\n\nIf it says the redirect URI isn't "
                           f"allowed: add {REDIRECT_URI} to your app in the Spotify dashboard (exactly like that).")
        try:
            tokens = self._token({"grant_type": "authorization_code", "code": got["code"],
                                  "redirect_uri": REDIRECT_URI, "code_verifier": verifier})
        except ApiError as e:
            return False, str(e)
        with self.lock:
            self._keep(tokens)
        self.error = None
        try:
            self.user = self.get("/me")
        except ApiError:
            pass
        name = (self.user or {}).get("display_name") or "your account"
        return True, f"Connected to Spotify as {name}."

    def _token(self, form):
        form = dict(form, client_id=self.client_id)
        req = urllib.request.Request(ACCOUNTS + "/api/token", data=urllib.parse.urlencode(form).encode(),
                                     headers={"Content-Type": "application/x-www-form-urlencoded"})
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                info = json.loads(e.read())
                text = info.get("error_description") or info.get("error") or str(e)
            except ValueError:
                text = str(e)
            raise ApiError(f"Spotify sign-in failed: {text}")
        except (OSError, ValueError) as e:
            raise ApiError(f"Couldn't reach Spotify: {e}")

    def _keep(self, tokens):
        self.data["access_token"] = tokens["access_token"]
        self.data["expires"] = time.time() + int(tokens.get("expires_in", 3600)) - 60
        if tokens.get("refresh_token"):
            self.data["refresh_token"] = tokens["refresh_token"]
        self._save()

    def _access(self):
        with self.lock:
            if not self.connected:
                raise ApiError("Not connected to Spotify")
            if self.data.get("access_token") and time.time() < self.data.get("expires", 0):
                return self.data["access_token"]
            try:
                self._keep(self._token({"grant_type": "refresh_token", "refresh_token": self.data["refresh_token"]}))
            except ApiError as e:
                if "invalid_grant" in str(e) or "revoked" in str(e).lower() or "expired" in str(e).lower():
                    # (Spotify's sign-ins expire after a while: sign in again)
                    self.data = {"client_id": self.client_id}
                    self._save()
                    self.error = "Your Spotify sign-in expired: sign in again."
                raise
            return self.data["access_token"]

    # ---- calls
    def call(self, method, path, body=None, query=None):
        if time.time() < self.backoff_until:
            raise ApiError("Spotify asked to slow down: try again in a few seconds.")
        url = API + path + ("?" + urllib.parse.urlencode(query) if query else "")
        for attempt in (1, 2):
            req = urllib.request.Request(url, method=method,
                                         data=json.dumps(body).encode() if body is not None else (b"" if method in ("PUT", "POST") else None),
                                         headers={"Authorization": "Bearer " + self._access(), "Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    raw = r.read()
                    try:
                        return json.loads(raw) if raw.strip() else None
                    except ValueError:
                        return None  # (some player commands answer "OK" with plain text: it worked)
            except urllib.error.HTTPError as e:
                try:
                    info = json.loads(e.read() or b"{}").get("error") or {}
                except ValueError:
                    info = {}
                reason, message = info.get("reason", ""), info.get("message", str(e))
                if e.code == 401 and attempt == 1:
                    with self.lock:
                        self.data["expires"] = 0  # (refresh and try once more)
                    continue
                if e.code == 429:
                    self.backoff_until = time.time() + int(e.headers.get("Retry-After", "5") or 5)
                    raise ApiError("Spotify asked to slow down: try again in a few seconds.")
                if reason == "PREMIUM_REQUIRED" or (e.code == 403 and "premium" in message.lower()):
                    raise ApiError("Controlling Spotify through its API needs Spotify Premium.")
                if reason == "NO_ACTIVE_DEVICE" or (e.code == 404 and path.startswith("/me/player")):
                    raise ApiError("NO_ACTIVE_DEVICE")
                if e.code == 403:
                    raise ApiError("Spotify refused it (403). If your account isn't the app's owner, it has to "
                                   "be added under User Management in your Spotify app's dashboard.")
                raise ApiError(f"Spotify: {message}")
            except (OSError, socket.timeout) as e:
                raise ApiError(f"Couldn't reach Spotify: {e}")

    def get(self, path, **query):
        return self.call("GET", path, query=query or None)

    # ---- the player
    def state(self):
        """What's playing (None when nothing is: no active device)."""
        p = self.get("/me/player")
        if not p:
            return None
        item = p.get("item") or {}
        track = None
        if item:
            is_ad = p.get("currently_playing_type") == "ad"
            track = {"uri": item.get("uri"), "title": item.get("name") or "",
                     "artist": ", ".join(a.get("name", "") for a in item.get("artists") or []) or
                               (item.get("show") or {}).get("name", ""),
                     "album": (item.get("album") or {}).get("name", ""),
                     "cover": _biggest((item.get("album") or {}).get("images") or item.get("images")),
                     "duration": item.get("duration_ms") or 0, "isAd": is_ad}
        elif p.get("currently_playing_type") == "ad":
            track = {"uri": None, "title": "", "artist": "", "album": "", "cover": None, "duration": 0, "isAd": True}
        device = p.get("device") or {}
        return {"track": track, "playing": bool(p.get("is_playing")), "position": int(p.get("progress_ms") or 0),
                "shuffle": p.get("shuffle_state"),
                "repeat": {"off": 0, "context": 1, "track": 2}.get(p.get("repeat_state"), 0),
                "volume": (device.get("volume_percent") / 100) if device.get("volume_percent") is not None else None,
                "context": (p.get("context") or {}).get("uri")}

    prefer_device = None  # the built-in player's name, when it's on (builtin_player.py)
    wake_device = None    # starts something to play on (the built-in player, or Spotify minimized); set by spotify.py

    def _this_pc(self):
        """The device to play on when nothing is playing: the built-in player if it's on, else the Spotify app
        on this computer."""
        devices = (self.get("/me/player/devices") or {}).get("devices") or []
        if self.prefer_device:
            mine = next((d for d in devices if d.get("name") == self.prefer_device), None)
            if mine:
                return mine
        name = socket.gethostname().lower()
        for d in devices:
            if d.get("type") == "Computer" and d.get("name", "").lower() == name:
                return d
        return next((d for d in devices if d.get("type") == "Computer"), devices[0] if devices else None)

    def _player(self, method, path, body=None, query=None):
        try:
            return self.call(method, path, body, query)
        except ApiError as e:
            if str(e) != "NO_ACTIVE_DEVICE":
                raise
            device = self._this_pc()
            if (not device or (self.prefer_device and device.get("name") != self.prefer_device)) and self.wake_device and self.wake_device():
                for _ in range(20):  # (it takes a few seconds to show up in your account)
                    device = self._this_pc()
                    if device and (not self.prefer_device or device.get("name") == self.prefer_device):
                        break
                    time.sleep(1)
            if not device:
                raise ApiError("Spotify isn't open on any device: start Spotify first.")
            return self.call(method, path, body, dict(query or {}, device_id=device["id"]))

    def transfer(self, device_id, play=True):
        """Moves what's playing to another device (and keeps it playing)."""
        return self.call("PUT", "/me/player", {"device_ids": [device_id], "play": play})

    def find_device(self, name=None, seconds=0):
        """A device by name, or the Spotify app on this computer; waits up to `seconds` for it to show up."""
        end = time.time() + seconds
        while True:
            devices = (self.get("/me/player/devices") or {}).get("devices") or []
            hit = next((d for d in devices if d.get("name") == name), None) if name else None
            if not name:
                pc = socket.gethostname().lower()
                hit = next((d for d in devices if d.get("type") == "Computer" and d.get("name", "").lower() == pc and d.get("name") != self.prefer_device), None)
            if hit or time.time() >= end:
                return hit
            time.sleep(1)

    def command(self, cmd, arg=None, current=None):
        current = current or {}
        if cmd == "toggle":
            return self._player("PUT", "/me/player/pause" if current.get("playing") else "/me/player/play")
        if cmd == "next":
            return self._player("POST", "/me/player/next")
        if cmd == "previous":
            return self._player("POST", "/me/player/previous")
        if cmd == "seek":
            return self._player("PUT", "/me/player/seek", query={"position_ms": int(max(0, arg or 0))})
        if cmd == "shuffle":
            return self._player("PUT", "/me/player/shuffle", query={"state": "true" if arg else "false"})
        if cmd == "repeat":
            return self._player("PUT", "/me/player/repeat", query={"state": ("off", "context", "track")[max(0, min(2, int(arg or 0)))]})
        if cmd == "volume":
            return self._player("PUT", "/me/player/volume", query={"volume_percent": int(max(0, min(1, float(arg or 0))) * 100)})
        if cmd == "play":
            uri = str(arg or "")
            kind = uri.split(":")[1] if uri.count(":") >= 2 else ""
            if kind == "track":
                body = {"uris": [uri]}
            elif kind in ("album", "artist", "playlist", "show", "user"):  # (user: Liked Songs)
                body = {"context_uri": uri}
            else:
                raise ApiError("bad uri")
            return self._player("PUT", "/me/player/play", body)
        raise ApiError("unknown command")

    def _pages(self, path, limit=50, pages=10):
        """Every item of a paged list (up to limit * pages)."""
        out, offset = [], 0
        for _ in range(pages):
            page = self.get(path, limit=limit, offset=offset) or {}
            out += [x for x in page.get("items") or [] if x]
            if not page.get("next"):
                break
            offset += limit
        return out

    def library(self):
        """Your library: Liked Songs, your playlists (yours and followed ones) and saved albums."""
        out, notes = [], []
        try:
            liked = self.get("/me/tracks", limit=1) or {}
            if not self.user:
                self.user = self.get("/me") or {}
            if self.user.get("id"):
                out.append({"uri": f"spotify:user:{self.user['id']}:collection", "name": "Liked Songs", "kind": "liked",
                            "owner": f"{liked.get('total', 0)} songs", "image": None})
        except ApiError as e:
            notes.append(f"liked songs: {e}")
        try:
            lists = self._pages("/me/playlists")
            notes.append(f"{len(lists)} playlists")
            for p in lists:
                if p.get("uri"):
                    out.append({"uri": p["uri"], "name": p.get("name") or "", "image": _biggest(p.get("images")),
                                "kind": "playlist", "owner": (p.get("owner") or {}).get("display_name") or ""})
        except ApiError as e:
            notes.append(f"playlists: {e}")
        try:
            albums = self._pages("/me/albums", pages=4)
            notes.append(f"{len(albums)} albums")
            for x in albums:
                a = x.get("album") or {}
                if a.get("uri"):
                    out.append({"uri": a["uri"], "name": a.get("name") or "", "image": _biggest(a.get("images")),
                                "kind": "album", "owner": ", ".join(r.get("name", "") for r in a.get("artists") or [])})
        except ApiError as e:
            notes.append(f"albums: {e}")
        crashlog.log("spotify api library: " + ", ".join(notes))
        if not out and any(":" in n for n in notes):
            raise ApiError("Spotify didn't send your library: " + "; ".join(n for n in notes if ":" in n))
        return out

    def search(self, q):
        r = self.get("/search", q=str(q)[:200], type="track,artist,playlist", limit=10) or {}
        items = lambda key: [x for x in ((r.get(key) or {}).get("items") or []) if x]
        return {
            "tracks": [{"uri": t["uri"], "name": t.get("name") or "", "duration": t.get("duration_ms") or 0,
                        "artist": ", ".join(a.get("name", "") for a in t.get("artists") or []),
                        "image": _biggest((t.get("album") or {}).get("images"))} for t in items("tracks")],
            "artists": [{"uri": a["uri"], "name": a.get("name") or "", "image": _biggest(a.get("images"))} for a in items("artists")],
            "playlists": [{"uri": p["uri"], "name": p.get("name") or "", "image": _biggest(p.get("images")),
                           "owner": (p.get("owner") or {}).get("display_name") or ""} for p in items("playlists")],
        }

    def account(self):
        if self.user is None:
            try:
                self.user = self.get("/me") or {}
            except ApiError:
                return None
        return {"name": self.user.get("display_name") or self.user.get("id"), "product": None}

