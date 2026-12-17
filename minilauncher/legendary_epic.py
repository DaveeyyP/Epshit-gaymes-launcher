"""Epic through Legendary (the open-source Epic client Heroic uses): sign-in check, your Epic
library, update checks, and the install/update job with live progress, pause and resume."""

import csv
import glob
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import threading

from .epic import EPIC_IMAGE_ORDER, epic_launch_uri


# Legendary is the open-source Epic client Heroic uses. With it the launcher downloads Epic
# updates itself, so it knows the exact progress.  pip install legendary-gl
NO_WINDOW = 0x08000000 if os.name == "nt" else 0       # CREATE_NO_WINDOW
NEW_CONSOLE = 0x00000010 if os.name == "nt" else 0     # CREATE_NEW_CONSOLE


FROZEN = getattr(sys, "frozen", False)  # running as the built .exe (no separate Python there)
HOME = os.path.expanduser("~")

# ---------- Linux: Heroic (the Epic/GOG launcher most Linux players use) is built on Legendary.
# If you use Heroic, the launcher shares its Epic sign-in and its installed games (same Legendary data),
# and starts Epic games through Heroic, which knows each game's Wine/Proton settings.
HEROIC_LEGENDARY_CONFIG = [os.path.join(HOME, ".config", "heroic", "legendaryConfig", "legendary"),
                           os.path.join(HOME, ".var", "app", "com.heroicgameslauncher.hgl", "config", "heroic",
                                        "legendaryConfig", "legendary")]
HEROIC_LEGENDARY_BIN = ["/opt/Heroic/resources/app.asar.unpacked/build/bin/*/linux/legendary",
                        "/opt/Heroic/resources/app.asar.unpacked/build/bin/linux/legendary",
                        "/usr/lib/heroic*/resources/app.asar.unpacked/build/bin/*/linux/legendary",
                        "/var/lib/flatpak/app/com.heroicgameslauncher.hgl/current/active/files/bin/heroic/resources/"
                        "app.asar.unpacked/build/bin/*/linux/legendary",
                        os.path.join(HOME, ".local/share/flatpak/app/com.heroicgameslauncher.hgl/current/active/files/"
                                           "bin/heroic/resources/app.asar.unpacked/build/bin/*/linux/legendary")]
USES_HEROIC = False


def _use_heroic_config():
    """Linux: no Legendary sign-in of our own but Heroic has one -> use Heroic's Legendary data."""
    global USES_HEROIC
    if os.name == "nt":
        return
    if os.environ.get("LEGENDARY_CONFIG_PATH"):
        USES_HEROIC = "heroic" in os.environ["LEGENDARY_CONFIG_PATH"]
        return
    if os.path.exists(os.path.join(HOME, ".config", "legendary", "user.json")):
        return
    for path in HEROIC_LEGENDARY_CONFIG:
        if os.path.isdir(path):
            os.environ["LEGENDARY_CONFIG_PATH"] = path  # (programs started from here inherit it too)
            USES_HEROIC = True
            return


_use_heroic_config()


def _legendary_binary():
    """A legendary program (Linux: on PATH, or the one Heroic ships), when the Python module isn't installed."""
    found = shutil.which("legendary")
    if found:
        return found
    for pattern in HEROIC_LEGENDARY_BIN:
        hits = [p for p in glob.glob(pattern) if os.access(p, os.X_OK)]
        if hits:
            return hits[0]
    return None


def legendary_module():
    return FROZEN or importlib.util.find_spec("legendary") is not None


def legendary_available():
    return legendary_module() or _legendary_binary() is not None


def legendary_cmd(*args):
    if FROZEN:  # the exe runs Legendary itself (launcher.py --legendary ...)
        return [sys.executable, "--legendary", *args]
    if importlib.util.find_spec("legendary") is not None:
        return [sys.executable, "-m", "legendary.cli", *args]
    return [_legendary_binary() or "legendary", *args]


def heroic_available():
    """Linux: is Heroic installed (normal or Flatpak)?"""
    if os.name == "nt":
        return False
    return bool(shutil.which("heroic") or os.path.isdir("/opt/Heroic")
                or os.path.isdir("/var/lib/flatpak/app/com.heroicgameslauncher.hgl")
                or os.path.isdir(os.path.join(HOME, ".local/share/flatpak/app/com.heroicgameslauncher.hgl")))


def heroic_launch_uri(app_name):
    return f"heroic://launch?appName={app_name}&runner=legendary"


def linux_launch_cmd(app_name):
    """Linux without Heroic: Legendary starts the Epic game through Wine (the launcher's own prefix)."""
    from .system import find_wine, wine_prefix
    wine = find_wine()
    if not wine:
        raise OSError("Epic games are Windows games: they need Wine on Linux. Install Heroic Games Launcher "
                      "(it sets everything up) or Wine, then try again.")
    return legendary_cmd("launch", app_name, "--wine", wine, "--wine-prefix", wine_prefix())


def legendary_run(*args, timeout=180):
    r = subprocess.run(legendary_cmd(*args), capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, creationflags=NO_WINDOW)
    return r.returncode, r.stdout, r.stderr


def legendary_account():
    """Display name of the signed-in Epic account, or None."""
    try:
        _, out, _ = legendary_run("status", "--offline", "--json", timeout=60)
        acc = json.loads(out[out.index("{"):]).get("account") or ""
        return None if acc.startswith("<") else acc
    except Exception:
        return None


# Runs with Legendary's own Epic sign-in (refreshed if needed) and asks Epic for your playtime,
# the same records the Epic launcher shows as "You've Played".
PLAYTIME_SCRIPT = r"""
import json, sys
from legendary.core import LegendaryCore
core = LegendaryCore()
try:
    signed_in = core.login()
except Exception:  # (no saved Epic sign-in on this PC)
    signed_in = False
if not signed_in:
    print("NOLOGIN")
    sys.exit(0)
account = core.lgd.userdata["account_id"]
r = core.egs.session.get(f"https://{core.egs._library_host}/library/api/public/playtime/account/{account}/all", timeout=30)
r.raise_for_status()
print("JSON" + json.dumps(r.json()))
"""


def legendary_playtimes():
    """{Epic app name: seconds played}, from Epic's own records. None if it can't be read."""
    try:
        if not legendary_module():  # (needs Legendary's Python code, not only the legendary program)
            return None
        cmd = [sys.executable, "--epic-playtime"] if FROZEN else [sys.executable, "-c", PLAYTIME_SCRIPT]
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=120, creationflags=NO_WINDOW)
        out = r.stdout
        items = json.loads(out[out.index("JSON") + 4:])
    except Exception:
        return None
    times = {}
    for it in items if isinstance(items, list) else []:
        app, secs = it.get("artifactId"), it.get("totalTime")
        if app and isinstance(secs, (int, float)) and secs > 0:
            times[app] = max(times.get(app, 0), int(secs))
    return times


def legendary_config_dir():
    return os.environ.get("LEGENDARY_CONFIG_PATH") or os.path.join(HOME, ".config", "legendary")


def legendary_installed_file():
    """Legendary's own list of installed games (installed.json), read directly: works offline and
    without Legendary itself. AppName -> {"name", "path", "dlc"}."""
    try:
        with open(os.path.join(legendary_config_dir(), "installed.json"), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {app: {"name": info.get("title") or app, "path": info.get("install_path") or "",
                  "dlc": bool(info.get("is_dlc"))}
            for app, info in data.items() if isinstance(info, dict)}


def scan_legendary():
    """Linux: Epic games installed with Legendary or Heroic, as library cards."""
    from .epic import epic_launch_uri
    return [dict(source="epic", source_id=app, name=i["name"], installed=True, install_dir=i["path"],
                 launch=epic_launch_uri(None, None, app), managed=True)
            for app, i in legendary_installed_file().items() if not i["dlc"] and i["path"]]


def legendary_installed(check_updates=False):
    """AppName -> {"update": bool, "path": install folder} for games Legendary manages."""
    args = ["list-installed", "--csv"] + (["--check-updates"] if check_updates else [])
    try:
        _, out, _ = legendary_run(*args, timeout=300)
    except Exception:
        out = ""
    result = {}
    rows = list(csv.reader(io.StringIO(out)))
    for row in rows[1:]:
        if len(row) >= 5:
            result[row[0]] = {"update": row[4].strip().lower() == "true",
                              "path": row[6] if len(row) > 6 else ""}
    if not result:  # Legendary couldn't answer (offline, no store data yet): its own list of installs
        result = {app: {"update": False, "path": i["path"]}
                  for app, i in legendary_installed_file().items() if not i["dlc"] and i["path"]}
    return result


def legendary_owned():
    """Every game in your Epic library, installed or not (needs you signed in)."""
    _, out, _ = legendary_run("list", "--json", timeout=600)
    items = json.loads(out[out.index("["):])
    owned = []
    for it in items:
        md = it.get("metadata") or {}
        if "mainGameItem" in md:
            continue  # DLC
        cats = [c.get("path") for c in md.get("categories") or []]
        if cats and "games" not in cats:
            continue  # tools like Unreal Engine
        attrs = md.get("customAttributes") or {}
        third = ((attrs.get("ThirdPartyManagedApp") or {}).get("value")
                 or (attrs.get("ThirdPartyManagedProvider") or {}).get("value"))
        images = {k.get("type"): k.get("url") for k in md.get("keyImages") or [] if k.get("url")}
        app, ns, item = it["app_name"], md.get("namespace"), md.get("id")
        owned.append(dict(
            source="epic", source_id=app, name=it.get("app_title") or app, installed=False,
            launch=epic_launch_uri(ns, item, app),
            install_dir="", folder_name=(attrs.get("FolderName") or {}).get("value") or app,
            third_party=third or "", image_urls=[images[t] for t in EPIC_IMAGE_ORDER if t in images]))
    return owned


def legendary_uninstall(app_name, install_dir, managed):
    """Deletes an Epic game's files with Legendary (linking the game to Legendary first if the
    Epic launcher installed it). Returns "" when it worked, otherwise what went wrong."""
    if not managed:
        legendary_run("import", app_name, install_dir, "--disable-check", "--skip-dlcs", "-y", timeout=900)
        if app_name not in legendary_installed():
            return "Legendary couldn't take over the game to uninstall it."
    _, out, err = legendary_run("uninstall", app_name, "-y", timeout=3600)
    if app_name in legendary_installed():
        errors = [ln.split(": ", 1)[-1] for ln in (out + err).splitlines() if "ERROR" in ln or "CRITICAL" in ln]
        return errors[-1] if errors else "Legendary couldn't uninstall the game."
    return ""


def legendary_resume_file(app_name):
    """Where Legendary keeps the 'continue later' data of a download."""
    base = os.environ.get("LEGENDARY_CONFIG_PATH") or os.path.join(os.path.expanduser("~"), ".config", "legendary")
    return os.path.join(base, "tmp", re.sub(r'[<>:"/\\|?*]', "", f"{app_name}.resume"))


class EpicUpdateJob(threading.Thread):
    """Installs or updates an Epic game with Legendary and reads the live progress.

    kind "install": downloads a new game into install_base.
    kind "update":  imports the game into Legendary first if needed, then updates it.
    Pausing stops Legendary; starting the same job again continues where it stopped.
    """

    VERIFY = re.compile(r"Verification progress: (\d+)/(\d+) \(([\d.]+)%\)")
    PROGRESS = re.compile(r"= Progress: ([\d.]+)% .*ETA: (\d+):(\d+):(\d+)")
    SPEED = re.compile(r"\+ Download\s*- ([\d.]+) MiB/s")
    ERROR = re.compile(r"(?:ERROR|CRITICAL|FATAL): (.+)")

    def __init__(self, app_name, install_dir, managed, repair, kind="update", install_base=None,
                 args=None, percent=None):
        super().__init__(daemon=True)
        self.app_name, self.install_dir = app_name, install_dir
        self.managed, self.repair = managed, repair
        self.kind, self.install_base = kind, install_base
        self.args = args          # Legendary command to run (set when continuing a paused job)
        self.state = "starting"   # starting, importing, verifying, downloading, done, failed, paused, cancelled
        self.percent = percent
        self.speed = 0.0          # bytes/s
        self.eta = None           # seconds
        self.error = ""
        self.proc = None
        self.cancelled = False
        self.paused = False

    def cancel(self):
        self.cancelled = True
        self._kill()

    def pause(self):
        self.paused = True
        self._kill()

    def _kill(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def resumed(self):
        """A new job that continues this (paused) one."""
        return EpicUpdateJob(self.app_name, self.install_dir, self.managed, self.repair, kind=self.kind,
                             install_base=self.install_base, args=self.args, percent=self.percent)

    def run(self):
        try:
            if self.args:
                args = self.args
            elif self.kind == "install":
                args = ["install", self.app_name, "--base-path", self.install_base]
            else:
                if not self.managed:
                    self.state = "importing"
                    legendary_run("import", self.app_name, self.install_dir,
                                  "--disable-check", "--skip-dlcs", "-y", timeout=900)
                    if self.app_name not in legendary_installed():
                        self.state, self.error = "failed", "Legendary couldn't import the game."
                        return
                    self.managed = True
                    self.repair = True  # files may be half-updated by Epic: check them all
                args = (["repair", self.app_name, "--repair-and-update"] if self.repair
                        else ["update", self.app_name])
            if self.cancelled or self.paused:
                self.state = "cancelled" if self.cancelled else "paused"
                return
            self.args = args
            self.state = "verifying" if "repair" in args else "downloading"
            self.proc = subprocess.Popen(legendary_cmd(*args, "-y", "--skip-sdl"),
                                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         creationflags=NO_WINDOW)
            finished = False
            buf = b""
            while True:
                chunk = self.proc.stdout.read1(4096) if hasattr(self.proc.stdout, "read1") else self.proc.stdout.read(4096)
                if not chunk:
                    break
                buf += chunk
                parts = re.split(rb"[\r\n]", buf)
                buf = parts.pop()
                for raw in parts:
                    finished |= self.parse(raw.decode("utf-8", "replace"))
            if buf:
                finished |= self.parse(buf.decode("utf-8", "replace"))
            code = self.proc.wait()
            if self.cancelled:
                self.state = "cancelled"
            elif self.paused:
                self.state, self.speed, self.eta = "paused", 0.0, None
            elif finished or code == 0 and not self.error:
                self.state, self.percent = "done", 100.0
            else:
                self.state = "failed"
                self.error = self.error or f"Legendary stopped (code {code})."
        except Exception as e:
            self.state, self.error = "failed", str(e)

    def parse(self, line):
        """Reads one line of Legendary's output. Returns True when the update finished."""
        if m := self.VERIFY.search(line):
            self.state, self.percent = "verifying", float(m.group(3))
        elif m := self.PROGRESS.search(line):
            self.state, self.percent = "downloading", float(m.group(1))
            h, mi, s = (int(x) for x in m.groups()[1:])
            self.eta = h * 3600 + mi * 60 + s
        elif m := self.SPEED.search(line):
            self.speed = float(m.group(1)) * 1024 * 1024
        elif ("Finished installation process" in line or "Download size is 0" in line
              or "nothing to do" in line):
            return True
        elif m := self.ERROR.search(line):
            self.error = m.group(1).strip()
        return False
