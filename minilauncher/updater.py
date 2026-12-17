"""Updates: on startup the launcher asks GitHub for the newest release; if it's newer, it downloads that
system's installer, checks it, installs it quietly and restarts. Library and settings stay (they're in
the data folder, not the program folder). Running from source files ("dev") never updates itself."""

import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import urllib.request

from .config import GITHUB_REPO, USER_AGENT
from .system import IS_WIN, HOME
from .version import VERSION

API = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
ASSET = "EpshitGaymesLauncher-Windows-Setup.exe" if IS_WIN else "EpshitGaymesLauncher-Linux-Installer.sh"
LINUX_COMMAND = os.path.join(HOME, ".local", "bin", "epshit-gaymes-launcher")


def parse(version):
    """'v1.0.12' -> (1, 0, 12); None for 'dev' or nonsense."""
    nums = re.findall(r"\d+", version or "")
    return tuple(int(n) for n in nums[:4]) if nums else None


def can_update():
    """Only installed copies update themselves: never the source files you're working on."""
    if parse(VERSION) is None:
        return False
    if IS_WIN:
        return bool(getattr(sys, "frozen", False))
    return os.path.exists(LINUX_COMMAND)


def check():
    """The newest release if it's newer than this one: {"version", "url", "size", "digest"}, else None."""
    req = urllib.request.Request(API, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=15) as r:
        data = json.load(r)
    tag = data.get("tag_name") or ""
    if data.get("draft") or data.get("prerelease") or not parse(tag) or not parse(VERSION):
        return None
    if parse(tag) <= parse(VERSION):
        return None
    asset = next((a for a in data.get("assets") or [] if a.get("name") == ASSET), None)
    if not asset:
        return None  # (the build for this system isn't attached yet)
    return {"version": tag.lstrip("v"), "url": asset["browser_download_url"], "size": asset.get("size"),
            "digest": asset.get("digest") or ""}


def download(info, progress=None):
    """Downloads the installer and checks it (size, and GitHub's SHA-256 when it lists one). Returns its path."""
    path = os.path.join(tempfile.gettempdir(), f"{info['version']}-{ASSET}")
    sha = hashlib.sha256()
    done = 0
    req = urllib.request.Request(info["url"], headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r, open(path + ".part", "wb") as f:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            sha.update(chunk)
            done += len(chunk)
            if progress and info.get("size"):
                progress(done / info["size"])
    if info.get("size") and done != info["size"]:
        os.remove(path + ".part")
        raise OSError("The download was incomplete. Try again later.")
    want = info.get("digest", "")
    if want.startswith("sha256:") and want[7:].lower() != sha.hexdigest():
        os.remove(path + ".part")
        raise OSError("The downloaded update didn't match GitHub's checksum, so it wasn't installed.")
    os.replace(path + ".part", path)
    return path


def apply(path):
    """Starts the installer so it runs after the launcher closes, and the launcher starts again after it.
    The caller then closes the launcher."""
    log = os.path.join(tempfile.gettempdir(), "epshit-gaymes-update.log")
    if IS_WIN:
        # A hidden PowerShell waits until this launcher has really exited (its files are locked while it
        # runs, and a silent installer quietly gives up on locked files), then runs Inno Setup silently:
        # same install folder (same app id), and it starts the launcher again when done (the .iss [Run]).
        q = lambda v: "'" + str(v).replace("'", "''") + "'"
        ps = (f"$p = Get-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
              f"if ($p -and -not $p.WaitForExit(30000)) {{ Stop-Process -Id {os.getpid()} -Force; Start-Sleep 2 }}; "
              f"Start-Process -FilePath {q(path)} -ArgumentList "
              f"'/VERYSILENT', '/SUPPRESSMSGBOXES', '/NORESTART', '/CLOSEAPPLICATIONS', {q(f'/LOG=\"{log}\"')}")
        # (passed encoded, so spaces or quotes in the user's folder names can't break the command)
        encoded = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
        subprocess.Popen(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                          "-WindowStyle", "Hidden", "-EncodedCommand", encoded],
                         creationflags=0x08000000 | 0x00000200, close_fds=True)  # NO_WINDOW | NEW_PROCESS_GROUP
        return
    script = (f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.5; done; "
              f"bash {shlex.quote(path)} > {shlex.quote(log)} 2>&1 < /dev/null; "
              f"exec {shlex.quote(LINUX_COMMAND)}")
    subprocess.Popen(["bash", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
