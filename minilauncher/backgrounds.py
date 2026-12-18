"""Your own backgrounds: videos (looping, muted) and pictures, kept in the data folder's "backgrounds"
folder (%APPDATA%\\MiniLauncher\\backgrounds on Windows). The page plays them from /bg/<file>."""

import os
import re
import shutil
import subprocess

from .config import DATA_DIR
from .system import IS_WIN

BG_DIR = os.path.join(DATA_DIR, "backgrounds")
BUILTIN_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web", "videos")  # the launcher's own (name: "@file")
VIDEOS = (".mp4", ".m4v", ".webm", ".mov")
PICTURES = (".gif", ".jpg", ".jpeg", ".png", ".webp")
TYPES = {".mp4": "video/mp4", ".m4v": "video/mp4", ".webm": "video/webm", ".mov": "video/quicktime",
         ".gif": "image/gif", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}
FILE_TYPES = [("Videos and pictures", " ".join("*" + e for e in VIDEOS + PICTURES)),
              ("Videos", " ".join("*" + e for e in VIDEOS)), ("Pictures", " ".join("*" + e for e in PICTURES))]


def kind(name):
    ext = os.path.splitext(name)[1].lower()
    return "video" if ext in VIDEOS else "picture" if ext in PICTURES else None


def listing():
    """Your backgrounds, oldest first: [{file, name, kind}]."""
    try:
        names = [n for n in os.listdir(BG_DIR) if kind(n) and os.path.isfile(os.path.join(BG_DIR, n))]
    except OSError:
        return []
    names.sort(key=lambda n: os.path.getmtime(os.path.join(BG_DIR, n)))
    return [dict(file=n, name=os.path.splitext(n)[0].replace("_", " "), kind=kind(n)) for n in names]


def path_of(file):
    """The full path of one of your backgrounds ("name.mp4") or of the launcher's own videos ("@name.webm"),
    or None (no other files can be reached this way)."""
    folder = BG_DIR
    if file and file.startswith("@"):
        folder, file = BUILTIN_DIR, file[1:]
    if not file or os.path.basename(file) != file or not kind(file):
        return None
    p = os.path.join(folder, file)
    return p if os.path.isfile(p) else None


def needs_converting(src):
    """Linux's web engine (Qt) can't play MP4/MOV (H.264) videos, only WebM: those are converted with
    ffmpeg, when it's installed."""
    return (not IS_WIN and os.path.splitext(src)[1].lower() in (".mp4", ".m4v", ".mov")
            and bool(shutil.which("ffmpeg")))


def add(src):
    """Copies a video or picture into the backgrounds folder (on Linux, MP4s become WebM).
    Returns its file name."""
    base, ext = os.path.splitext(os.path.basename(src))
    ext = ext.lower()
    if ext not in TYPES:
        raise ValueError("That's not a video or picture the launcher can show.")
    convert = needs_converting(src)
    if convert:
        ext = ".webm"
    base = re.sub(r"[^\w\- ]+", "", base).strip()[:60] or "background"
    os.makedirs(BG_DIR, exist_ok=True)
    name, n = base + ext, 2
    while os.path.exists(os.path.join(BG_DIR, name)):
        name, n = f"{base} {n}{ext}", n + 1
    tmp = os.path.join(BG_DIR, name + ".part")
    if convert:  # fast VP8, no sound (backgrounds are muted), at most 1920 pixels wide
        r = subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", src, "-an", "-c:v", "libvpx",
                            "-deadline", "realtime", "-cpu-used", "8", "-b:v", "6M", "-crf", "10",
                            "-vf", "scale='min(1920,iw)':-2", "-f", "webm", tmp],
                           stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800)
        if r.returncode:
            try:
                os.remove(tmp)
            except OSError:
                pass
            raise RuntimeError("converting the video failed: " + r.stderr.decode(errors="replace").strip()[-200:])
    else:
        shutil.copyfile(src, tmp)
    os.replace(tmp, os.path.join(BG_DIR, name))
    return name


def remove(file):
    if file.startswith("@"):
        return  # (the launcher's own videos stay)
    p = path_of(file)
    if p:
        os.remove(p)
