"""Cover art: downloading covers, and placeholders for games without one."""

import colorsys
import io
import json
import os
import queue
import re
import threading
import urllib.parse
import zlib

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from .config import COVER_DIR, CARD_W, COVER_H
from .utils import http_get, norm_name
from .epic import epic_cover_urls
from .steam import steam_search, find_local_steam_art
from .riot import riot_icon_path


def cover_path(gid):
    return os.path.join(COVER_DIR, f"{gid}.jpg")


PORTRAIT_URLS = [
    "https://shared.steamstatic.com/store_item_assets/steam/apps/{a}/library_600x900_2x.jpg",
    "https://shared.steamstatic.com/store_item_assets/steam/apps/{a}/library_600x900.jpg",
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{a}/library_600x900.jpg",
]


WIDE_URLS = [
    "https://shared.steamstatic.com/store_item_assets/steam/apps/{a}/header.jpg",
    "https://cdn.cloudflare.steamstatic.com/steam/apps/{a}/header.jpg",
]


def make_portrait(img):
    """Turn any picture into a 600x900 cover. Wide images get a blurred backdrop."""
    img = img.convert("RGB")
    w, h = img.size
    if h / w >= 1.3:
        return ImageOps.fit(img, (600, 900), Image.LANCZOS)
    bg = ImageOps.fit(img, (600, 900), Image.LANCZOS).filter(ImageFilter.GaussianBlur(28))
    bg = ImageEnhance.Brightness(bg).enhance(0.45)
    fg = img.resize((600, max(1, int(h * 600 / w))), Image.LANCZOS)
    bg.paste(fg, (0, (900 - fg.height) // 2))
    return bg


def save_cover(img, dest):
    os.makedirs(COVER_DIR, exist_ok=True)
    make_portrait(img).save(dest, "JPEG", quality=90)
    return dest


def download_cover(urls, dest):
    for url in urls:
        data = http_get(url, timeout=20)
        if not data:
            continue
        try:
            return save_cover(Image.open(io.BytesIO(data)), dest)
        except Exception:
            continue
    return None


# "Stream Train Playtest", "X Demo", "X - Public Test" ... -> the main game "Stream Train", "X"
SIDE_VERSION = re.compile(r"\s*[-–:]?\s*\b(playtest|demo|beta|test server|public test(?: server)?|pts|prologue)\b.*$", re.I)


def main_title(name):
    return SIDE_VERSION.sub("", re.sub(r"[®™©]", "", name or "")).strip() or name


def steam_store_art(appid):
    """Cover addresses from Steam's store service. Newer games keep their art under a code
    (steam/apps/<id>/<code>/library_600x900.jpg) that only this service reports."""
    q = json.dumps({"ids": [{"appid": int(appid)}], "context": {"language": "english", "country_code": "US"},
                    "data_request": {"include_assets": True}}, separators=(",", ":"))
    data = http_get("https://api.steampowered.com/IStoreBrowseService/GetItems/v1/?input_json=" + urllib.parse.quote(q),
                    timeout=15)
    try:
        items = json.loads(data)["response"]["store_items"]
        assets = items[0].get("assets") or {}
    except Exception:
        return []
    fmt = assets.get("asset_url_format")
    if not isinstance(fmt, str) or "${FILENAME}" not in fmt:
        return []
    return ["https://shared.steamstatic.com/store_item_assets/" + fmt.replace("${FILENAME}", assets[k])
            for k in ("library_capsule_2x", "library_capsule", "header", "main_capsule")
            if isinstance(assets.get(k), str) and assets[k]]


def steam_cover(appid, dest):
    return (download_cover([u.format(a=appid) for u in PORTRAIT_URLS], dest)   # older games: fixed address
            or download_cover(steam_store_art(appid), dest)                     # newer games: ask the store
            or download_cover([u.format(a=appid) for u in WIDE_URLS], dest))


def copy_cover(src, dest):
    try:
        return save_cover(Image.open(src), dest)
    except Exception:
        return None


def fetch_cover(g, borrow=None):
    """Downloads or finds a cover for a game. Returns the saved path, or None.
    borrow(g) -> the cover file of the same game from another store in the library (or the main game
    of a playtest/demo), if there is one."""
    dest = cover_path(g["id"])

    if g["source"] == "riot":  # Riot keeps no cover art on your PC: the same game on Epic/Steam first
        path = borrow and borrow(g)
        if path and copy_cover(path, dest):
            return dest

    if g["source"] == "epic":
        path = download_cover(epic_cover_urls(g), dest)
        if path:
            return path

    appid = g["source_id"] if g["source"] == "steam" else None
    if appid:
        local = find_local_steam_art(appid)
        if local and copy_cover(local, dest):
            return dest
        if steam_cover(appid, dest):
            return dest
    elif g["source"] != "riot":
        found = steam_search(g["name"])
        if found and steam_cover(found, dest):
            return dest

    # a playtest / demo: the main game's cover from the library, or from Steam
    path = borrow and borrow(g)
    if path and copy_cover(path, dest):
        return dest
    main = main_title(g["name"])
    if norm_name(main) != norm_name(g["name"]) or g["source"] == "riot":
        found = steam_search(main)
        if found and found != appid and steam_cover(found, dest):
            return dest

    if g["source"] == "riot":  # last: a cover made from the game's icon
        icon = riot_icon_path(g["source_id"])
        if icon:
            try:
                return save_cover(cover_from_icon(Image.open(icon), g["name"]), dest)
            except Exception:
                pass
    return None


class CoverFetcher(threading.Thread):
    """Downloads covers one at a time in the background; results go to self.results."""

    def __init__(self, borrow=None):
        super().__init__(daemon=True)
        self.borrow = borrow
        self.jobs = queue.Queue()
        self.results = queue.Queue()
        self.pending = set()

    def request(self, g):
        if g["id"] in self.pending:
            return
        self.pending.add(g["id"])
        self.jobs.put(dict(g))

    def run(self):
        while True:
            g = self.jobs.get()
            try:
                path = fetch_cover(g, self.borrow)
            except Exception:
                path = None
            self.results.put((g["id"], path))


def load_font(size):
    for f in ("segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(f, size)
        except Exception:
            continue
    return ImageFont.load_default()


def cover_from_icon(icon, name):
    """A 600x900 cover made from a game's icon: its colours blurred behind, icon and name on top."""
    icon = icon.convert("RGBA")
    W, H = 600, 900
    flat = Image.new("RGB", icon.size, (20, 20, 26))
    flat.paste(icon, mask=icon.split()[3])
    bg = ImageOps.fit(flat, (W, H)).filter(ImageFilter.GaussianBlur(60))
    bg = ImageEnhance.Brightness(ImageEnhance.Color(bg).enhance(1.4)).enhance(0.55)
    shade = Image.linear_gradient("L").resize((W, H)).point(lambda v: int(v * 0.75))
    bg = Image.composite(Image.new("RGB", (W, H), (10, 10, 14)), bg, shade)
    big = icon.resize((300, 300), Image.LANCZOS)
    bg.paste(big, ((W - 300) // 2, 230), big)
    d = ImageDraw.Draw(bg)
    font = load_font(46)
    tw = d.textlength(name, font=font)
    if tw > W - 60:
        font = load_font(int(46 * (W - 60) / tw))
        tw = d.textlength(name, font=font)
    d.text(((W - tw) / 2, 600), name, font=font, fill=(245, 245, 250))
    return bg


def make_placeholder(name):
    """Gradient card with the game's name, colored by a hash of the name."""
    W, H = CARD_W * 2, COVER_H * 2
    hue = (zlib.crc32(name.encode("utf-8")) % 360) / 360
    top = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.55, 0.45))
    bot = tuple(int(c * 255) for c in colorsys.hsv_to_rgb(hue, 0.6, 0.12))
    mask = Image.linear_gradient("L").resize((W, H))
    img = Image.composite(Image.new("RGB", (W, H), bot), Image.new("RGB", (W, H), top), mask)

    d = ImageDraw.Draw(img)
    font = load_font(34)
    words, lines, line = re.sub(r"[®™©]", "", name).split(), [], ""
    for wd in words:
        test = (line + " " + wd).strip()
        if d.textlength(test, font=font) <= W - 48 or not line:
            line = test
        else:
            lines.append(line)
            line = wd
    if line:
        lines.append(line)
    lines = lines[:5]
    lh = 44
    y = (H - lh * len(lines)) // 2
    for ln in lines:
        tw = d.textlength(ln, font=font)
        d.text(((W - tw) / 2, y), ln, font=font, fill=(245, 245, 250))
        y += lh
    return img


def cover_jpeg(g, scale=2.0):
    """The cover as JPEG bytes for the page, at `scale` x the card size (the page asks for its screen's
    sharpness: 1x on a normal screen keeps 4x less picture data in the window's memory than 2x):
    the downloaded or chosen picture, or a placeholder with the game's name."""
    img = None
    path = cover_path(g["id"])
    if os.path.exists(path):
        try:
            img = Image.open(path).convert("RGB")
        except Exception:
            img = None
    if img is None:
        img = make_placeholder(g["name"])
    out = io.BytesIO()
    size = (round(CARD_W * scale), round(COVER_H * scale))
    ImageOps.fit(img, size, Image.LANCZOS).save(out, "JPEG", quality=88 if scale > 1.4 else 90)
    return out.getvalue()
