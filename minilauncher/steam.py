"""Steam: finding installed games, update progress, and Steam store lookups."""

import glob
import json
import os
import re
import threading
import time
import urllib.parse

import psutil

from . import crashlog

from .config import SOFTWARE_GENRES, STEAM_APPS_CACHE
from .utils import norm_name, http_get


HOME = os.path.expanduser("~")
# Linux: Steam's folder for the normal install, the Flatpak and the Snap (the first that exists)
LINUX_STEAM = [os.path.join(HOME, ".local", "share", "Steam"), os.path.join(HOME, ".steam", "steam"),
               os.path.join(HOME, ".steam", "debian-installation"),
               os.path.join(HOME, ".var", "app", "com.valvesoftware.Steam", ".local", "share", "Steam"),
               os.path.join(HOME, ".var", "app", "com.valvesoftware.Steam", "data", "Steam"),
               os.path.join(HOME, "snap", "steam", "common", ".local", "share", "Steam")]


def find_steam_path():
    if os.name != "nt":
        for p in LINUX_STEAM:
            if os.path.isdir(os.path.join(p, "steamapps")):
                return os.path.realpath(p)
        return None
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            return winreg.QueryValueEx(k, "SteamPath")[0].replace("/", "\\")
    except Exception:
        for p in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
            if os.path.isdir(p):
                return p
    return None


def steam_cmd(*args):
    """The command that runs Steam with these arguments (e.g. -applaunch 570), or None without Steam.
    Windows: steam.exe. Linux: steam, or the Flatpak / Snap one."""
    import shutil
    steam = find_steam_path()
    if not steam:
        return None
    if os.name == "nt":
        path = os.path.join(steam, "steam.exe")
        return [path, *args] if os.path.exists(path) else None
    if "com.valvesoftware.Steam" in steam and shutil.which("flatpak"):
        return ["flatpak", "run", "com.valvesoftware.Steam", *args]
    if "/snap/" in steam and shutil.which("snap"):
        return ["snap", "run", "steam", *args]
    exe = shutil.which("steam")
    return [exe, *args] if exe else None


def steam_manifests():
    """appid -> path of its appmanifest_*.acf, in every Steam library folder."""
    steam = find_steam_path()
    if not steam:
        return {}
    libs = {os.path.normcase(steam): steam}
    try:
        with open(os.path.join(steam, "steamapps", "libraryfolders.vdf"), encoding="utf-8", errors="ignore") as f:
            for p in re.findall(r'"path"\s+"([^"]+)"', f.read()):
                p = p.replace("\\\\", "\\")
                libs[os.path.normcase(p)] = p
    except OSError:
        pass
    out = {}
    for lib in libs.values():
        for acf in glob.glob(os.path.join(lib, "steamapps", "appmanifest_*.acf")):
            m = re.search(r"appmanifest_(\d+)\.acf$", acf)
            if m:
                out[m.group(1)] = acf
    return out


def scan_steam():
    """Installed Steam games."""
    games = []
    for appid, acf in steam_manifests().items():
        try:
            with open(acf, encoding="utf-8", errors="ignore") as f:
                txt = f.read()
        except OSError:
            continue

        def field(k):
            m = re.search(rf'"{k}"\s+"([^"]*)"', txt, re.I)
            return m.group(1) if m else None

        name, installdir = field("name"), field("installdir")
        if not (name and installdir):
            continue
        if appid == "228980" or "Redistributable" in name or name.startswith(("Proton", "Steam Linux Runtime")):
            continue
        steamapps = os.path.dirname(acf)
        games.append(dict(source="steam", source_id=appid, name=name, launch=f"steam://rungameid/{appid}",
                          install_dir=os.path.join(steamapps, "common", installdir)))
    return games


# e.g. "AppID 570 App update changed : Running Update,Downloading," or "AppID 570 state changed : Fully
# Installed,Update Running," (the wording varies between Steam versions and systems)
STATE_LINE = re.compile(r"AppID (\d+) (?:App )?(?:update|state) changed\s*:\s*(.*)", re.I)


def download_active(steam_path, appid, within=20):
    """Did Steam write into its download folder for this game in the last `within` seconds? (A sign that
    the download runs, independent of the log.) Looks at up to 3000 files."""
    folder = os.path.join(steam_path, "steamapps", "downloading", str(appid))
    newest, seen = 0.0, 0
    for root, dirs, files in os.walk(folder):
        for name in files:
            try:
                newest = max(newest, os.path.getmtime(os.path.join(root, name)))
            except OSError:
                pass
            seen += 1
            if seen >= 3000:
                break
        if seen >= 3000:
            break
    return newest and time.time() - newest < within


def steam_live_states(steam_path):
    """appid -> Steam's latest download state, e.g. "Running Update,Downloading,Staging" or "None".

    Steam's appmanifest files don't say whether a download is running or paused, but its
    content log records every change right away, so read the end of that log.
    """
    path = os.path.join(steam_path, "logs", "content_log.txt")
    states = {}
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 256 * 1024))
            tail = f.read().decode("utf-8", "replace")
    except OSError:
        return None
    for m in STATE_LINE.finditer(tail):
        states[m.group(1)] = m.group(2).strip()
    return states


class SteamProgress(threading.Thread):
    """Steam's update progress for each game.

    Steam only writes the downloaded amount to the game's appmanifest file when a download
    starts, pauses or finishes, not while it runs. So while Steam is downloading, the launcher
    starts from Steam's last saved number and adds the bytes this PC has received since then
    (the same thing Steam's own counter measures). Whenever Steam saves the file again, the
    estimate snaps back to Steam's real number.
    """

    def __init__(self):
        super().__init__(daemon=True)
        self.progress = {}  # appid -> dict(phase, percent or None, done, total, speed, running, first_install)
        self.est = {}       # appid -> (Steam's saved bytes, network counter then, file mtime)
        self.told_no_log = False

    @staticmethod
    def read(path):
        try:
            with open(path, encoding="utf-8", errors="ignore") as f:
                txt = f.read()
            mtime = os.path.getmtime(path)
        except OSError:
            return None

        def num(k):
            m = re.search(rf'"{k}"\s+"(\d+)"', txt)
            return int(m.group(1)) if m else 0

        return num("StateFlags"), num("BytesToDownload"), num("BytesDownloaded"), \
            num("BytesToStage"), num("BytesStaged"), mtime

    def run(self):
        manifests, found_at, steam_path = {}, None, None
        last_net, last_t, speed = psutil.net_io_counters().bytes_recv, time.monotonic(), 0.0
        while True:
            if found_at is None or time.monotonic() - found_at > 60:  # look for games every minute
                try:
                    manifests, found_at = steam_manifests(), time.monotonic()
                    steam_path = find_steam_path()
                except Exception:
                    steam_path = None
            states = steam_live_states(steam_path) if steam_path else None
            if states is None and steam_path and not self.told_no_log:
                self.told_no_log = True
                crashlog.log(f"steam: no content_log.txt in {steam_path}/logs (download state from files only)")
            # download speed of this PC, smoothed so the number doesn't jump around
            net, now = psutil.net_io_counters().bytes_recv, time.monotonic()
            raw = max(0, net - last_net) / max(0.001, now - last_t)
            speed = raw if speed == 0 else 0.6 * speed + 0.4 * raw
            last_net, last_t = net, now

            result = {}
            for appid, path in manifests.items():
                info = self.read(path)
                if not info:
                    continue
                flags, to_dl, dl, to_stage, staged, mtime = info
                if flags == 4 or (to_dl == 0 and to_stage == 0):
                    self.est.pop(appid, None)
                    continue  # fully installed, nothing pending
                running = False
                if states is not None and appid in states:
                    state = states[appid].lower()
                    running = "stopping" not in state and "suspended" not in state and any(
                        w in state for w in ("downloading", "running update", "update running", "staging"))
                running = running or bool(flags & 256)  # 256 = update running (Steam rarely writes this)
                if not running and steam_path:
                    running = bool(download_active(steam_path, appid))

                if running and to_dl and dl < to_dl:
                    base, net0, seen = self.est.get(appid, (None, None, None))
                    if base != dl or seen != mtime:  # Steam saved a new number: start from it
                        base, net0, seen = dl, net, mtime
                        self.est[appid] = (base, net0, seen)
                    dl = min(base + max(0, net - net0), to_dl)
                else:
                    self.est.pop(appid, None)

                if to_dl and dl < to_dl:
                    phase, done, total = "Downloading", dl, to_dl
                    percent = 100.0 * done / total
                elif to_stage and staged < to_stage and not running:
                    phase, done, total = "Installing", staged, to_stage
                    percent = 100.0 * done / total
                else:
                    # downloaded; Steam is installing and doesn't report how far it is
                    phase, done, total, percent = "Installing", to_dl, to_dl, None
                result[appid] = dict(phase=phase, percent=percent, done=done, total=total,
                                     speed=speed if running and phase == "Downloading" else 0.0,
                                     running=running,
                                     first_install=not flags & 4)  # 4 = "fully installed" before
            self.progress = result
            time.sleep(2)


def steam_search(name):
    """Find a Steam app id by game name (used for Epic and custom games)."""
    clean = re.sub(r"[®™©]", "", name).strip()
    url = ("https://store.steampowered.com/api/storesearch/?l=english&cc=US&term="
           + urllib.parse.quote(clean))
    data = http_get(url)
    if not data:
        return None
    try:
        items = json.loads(data).get("items", [])
    except Exception:
        return None
    want = norm_name(clean)
    for it in items:  # exact match first
        if norm_name(it.get("name")) == want:
            return str(it["id"])
    for it in items[:3]:  # then a close match
        n = norm_name(it.get("name"))
        if n and (n.startswith(want) or want.startswith(n)):
            return str(it["id"])
    return None


def find_local_steam_art(appid):
    steam = find_steam_path()
    if not steam:
        return None
    cache = os.path.join(steam, "appcache", "librarycache")
    hits = glob.glob(os.path.join(cache, f"{appid}_library_600x900*.jpg"))
    hits += glob.glob(os.path.join(cache, str(appid), "**", "library_600x900*.jpg"), recursive=True)
    return hits[0] if hits else None


def steam_app_details(appid):
    """(type, name) from Steam's store: type is 'game', 'application', 'dlc', ...;
    ('unknown', None) if Steam has no store info; None if offline or rate-limited."""
    data = http_get(f"https://store.steampowered.com/api/appdetails?appids={appid}&l=english")
    if not data:
        return None
    try:
        d = json.loads(data)[str(appid)]
    except Exception:
        return None
    if not d.get("success"):
        return "unknown", None  # delisted / region-locked
    info = d.get("data") or {}
    kind = info.get("type") or "unknown"
    # Some apps (e.g. Wallpaper Engine) are typed "game" by Steam but sit in its
    # Software genres: Animation & Modeling, Audio, Design, Photo Editing, Utilities, Video...
    genres = {str(x.get("id")) for x in info.get("genres") or []}
    if kind == "game" and genres & SOFTWARE_GENRES:
        kind = "application"
    return kind, info.get("name")


def steam_owned_appids():
    """App ids in your Steam library, installed or not.

    Steam keeps one small file per library app in userdata/<account>/config/librarycache.
    That list also has DLC, tools and soundtracks; the store type check filters those out.
    """
    steam = find_steam_path()
    if not steam:
        return []
    # the account that used Steam most recently
    configs = glob.glob(os.path.join(steam, "userdata", "*", "config", "localconfig.vdf"))
    if not configs:
        return []
    newest = max(configs, key=os.path.getmtime)
    cache = os.path.join(os.path.dirname(newest), "librarycache")
    ids = []
    for f in glob.glob(os.path.join(cache, "*.json")):
        name = os.path.splitext(os.path.basename(f))[0]
        if name.isdigit() and int(name) < 2 ** 31:  # bigger numbers are non-Steam shortcuts
            ids.append(name)
    return sorted(ids, key=int)


def parse_vdf(text):
    """Valve's text format ("key" "value" / "key" { ... }) -> nested dicts with lowercase keys."""
    root, stack, key = {}, [], None
    cur = root
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            j = i + 1
            buf = []
            while j < n and text[j] != '"':
                if text[j] == "\\" and j + 1 < n:
                    j += 1
                buf.append(text[j])
                j += 1
            token = "".join(buf)
            i = j + 1
            if key is None:
                key = token
            else:
                cur[key.lower()] = token
                key = None
        elif c == "{":
            new = {}
            cur[(key or "").lower()] = new
            stack.append(cur)
            cur, key = new, None
            i += 1
        elif c == "}":
            cur = stack.pop() if stack else root
            key = None
            i += 1
        elif c == "/" and text.startswith("//", i):
            i = text.find("\n", i)
            i = n if i < 0 else i
        else:
            i += 1
    return root


def steam_playtimes():
    """{appid: (seconds played, last played as unix time)} from Steam's own records on this PC
    (userdata/<account>/config/localconfig.vdf, the account that used Steam most recently)."""
    steam = find_steam_path()
    if not steam:
        return {}
    configs = glob.glob(os.path.join(steam, "userdata", "*", "config", "localconfig.vdf"))
    if not configs:
        return {}
    try:
        with open(max(configs, key=os.path.getmtime), encoding="utf-8", errors="replace") as f:
            data = parse_vdf(f.read())
    except OSError:
        return {}
    apps = (data.get("userlocalconfigstore", {}).get("software", {}).get("valve", {})
            .get("steam", {}).get("apps", {}))
    out = {}
    for appid, info in apps.items():
        if not isinstance(info, dict):
            continue
        try:
            minutes = int(info.get("playtime", 0) or 0)
            last = int(info.get("lastplayed", 0) or 0)
        except ValueError:
            continue
        if minutes or last:
            out[appid] = (minutes * 60, last)
    return out


def load_steam_details(appids, on_progress=None):
    """appid -> (type, name) from Steam's store, for these apps.

    Answers are saved in steam_apps.json so each app is only asked about once. It goes slowly
    on purpose: Steam's store blocks programs that ask too fast.
    """
    try:
        with open(STEAM_APPS_CACHE, encoding="utf-8") as f:
            cache = json.load(f)
    except Exception:
        cache = {}
    todo = [a for a in appids if a not in cache]
    for n, appid in enumerate(todo, 1):
        if on_progress:
            on_progress(n, len(todo))
        details = steam_app_details(appid)
        if details is None:  # offline, or Steam asked us to slow down: wait once, then go on
            time.sleep(30)
            details = steam_app_details(appid)
        if details is not None:
            cache[appid] = list(details)
        if n % 10 == 0 or n == len(todo):
            _save_json(STEAM_APPS_CACHE, cache)
        time.sleep(1.6)
    return {a: tuple(cache[a]) for a in appids if a in cache}


def _save_json(path, data):
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(data, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass
