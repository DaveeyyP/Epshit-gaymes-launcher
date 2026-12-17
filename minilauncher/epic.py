"""Epic Games: finding installed games and Epic's own cover art."""

import base64
import glob
import json
import os
import re
import threading

from .config import EPIC_MANIFESTS, EPIC_CATCACHE


# Epic's cover pictures, best first: tall box art, then wide ones
EPIC_IMAGE_ORDER = ["DieselGameBoxTall", "OfferImageTall", "Thumbnail", "DieselGameBox", "OfferImageWide"]


def epic_launch_uri(namespace, item_id, app):
    """Link that makes the Epic launcher start (or offer to install) a game."""
    if namespace and item_id:
        return f"com.epicgames.launcher://apps/{namespace}%3A{item_id}%3A{app}?action=launch&silent=true"
    return f"com.epicgames.launcher://apps/{app}?action=launch&silent=true"


def scan_epic():
    """Installed Epic games (from the Epic launcher's own records)."""
    games = {}
    # Games being installed/updated have their manifest in Manifests\Pending
    paths = [(p, False) for p in glob.glob(os.path.join(EPIC_MANIFESTS, "*.item"))]
    paths += [(p, True) for p in glob.glob(os.path.join(EPIC_MANIFESTS, "Pending", "*.item"))]
    for path, pending in paths:
        try:
            with open(path, encoding="utf-8") as f:
                m = json.load(f)
        except Exception:
            continue
        name, app, loc = m.get("DisplayName"), m.get("AppName"), m.get("InstallLocation")
        if not (name and app and loc) or not os.path.isdir(loc):
            continue  # also skips games whose folder was deleted (e.g. uninstalled with Legendary)
        main = m.get("MainGameAppName")
        if main and main != app:  # DLC
            continue
        cats = m.get("AppCategories") or []
        if cats and "games" not in cats:  # e.g. Unreal Engine
            continue
        uri = epic_launch_uri(m.get("CatalogNamespace"), m.get("CatalogItemId"), app)
        updating = pending or bool(m.get("bIsIncompleteInstall"))
        if app in games:  # listed in both folders: it's updating
            games[app]["updating"] = games[app]["updating"] or updating
            continue
        games[app] = dict(source="epic", source_id=app, name=name, launch=uri,
                          install_dir=loc, updating=updating)
    return list(games.values())


_epic_catalog = None
_epic_catalog_lock = threading.Lock()


def epic_catalog():
    """Epic's local catalog cache (base64 JSON): catalog item id -> item info."""
    global _epic_catalog
    with _epic_catalog_lock:
        if _epic_catalog is None:
            _epic_catalog = {}
            try:
                with open(EPIC_CATCACHE, "rb") as f:
                    items = json.loads(base64.b64decode(f.read()))
                for it in items:
                    if it.get("id"):
                        _epic_catalog[it["id"]] = it
            except Exception:
                pass
        return _epic_catalog


def epic_cover_urls(g):
    """Epic's own box art for an Epic game, tall images first."""
    if g.get("image_urls"):  # games from your Epic library list already carry their images
        return list(g["image_urls"])
    m = re.search(r"apps/([^%/?]+)%3A([^%/?]+)%3A", g.get("launch", ""))
    if not m:
        return []
    item = epic_catalog().get(m.group(2))
    if not item:
        return []
    imgs = {k.get("type"): k.get("url") for k in item.get("keyImages", []) if k.get("url")}
    return [imgs[t] for t in EPIC_IMAGE_ORDER if t in imgs]
