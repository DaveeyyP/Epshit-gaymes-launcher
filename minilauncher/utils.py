"""Small helpers: formatting times and sizes, paths, web requests."""

import os
import re
import time
import urllib.request
from datetime import datetime

from .config import USER_AGENT


def fmt_time(sec):
    sec = int(sec or 0)
    h, m = sec // 3600, (sec % 3600) // 60
    if h:
        return f"{h}h {m}m"
    return f"{m}m"


def fmt_ago(ts):
    d = time.time() - ts
    if d < 120:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 2 * 86400:
        return "yesterday"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d")


def norm_dir(path):
    return os.path.normcase(os.path.normpath(path)).rstrip("\\/") + os.sep


def norm_name(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def fmt_size(n):
    n = float(n or 0)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit in ("B", "KB") else f"{n:.2f} {unit}"
        n /= 1024


def fmt_eta(sec):
    if sec is None:
        return ""
    h, m = int(sec // 3600), int(sec % 3600 // 60)
    return f"{h}h {m}m left" if h else (f"{m}m left" if m else "<1m left")


def http_get(url, timeout=10):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            if r.status == 200:
                return r.read()
    except Exception:
        pass
    return None
