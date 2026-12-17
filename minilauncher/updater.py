"""Updates: on startup the launcher asks GitHub for the newest release; if it's newer, it downloads that
system's installer, checks it, installs it quietly and restarts. Library and settings stay (they're in
the data folder, not the program folder). Running from source files ("dev") never updates itself."""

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
    if IS_WIN:
        # Inno Setup, silent: same install folder (same app id), closes the launcher if it's still open,
        # and starts it again when done (the [Run] entry for silent installs in the .iss)
        subprocess.Popen([path, "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"],
                         creationflags=0x00000008 | 0x00000200, close_fds=True)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
        return
    log = os.path.join(tempfile.gettempdir(), "epshit-gaymes-update.log")
    script = (f"while kill -0 {os.getpid()} 2>/dev/null; do sleep 0.5; done; "
              f"bash {shlex.quote(path)} > {shlex.quote(log)} 2>&1 < /dev/null; "
              f"exec {shlex.quote(LINUX_COMMAND)}")
    subprocess.Popen(["bash", "-c", script], start_new_session=True, stdin=subprocess.DEVNULL,
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
