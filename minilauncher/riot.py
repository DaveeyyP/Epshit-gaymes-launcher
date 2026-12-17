"""Riot Games: your Riot games (League of Legends, VALORANT, ...) and how to start them.

Riot keeps a folder per game in C:\\ProgramData\\Riot Games\\Metadata. A game whose
product_settings.yaml points to an existing folder is installed; the others are listed as
not installed, and "Install" opens the Riot Client for them.
"""

import glob
import json
import os
import re

from .config import RIOT_DATA

RIOT_PRODUCTS = {
    "league_of_legends": "League of Legends",
    "valorant": "VALORANT",
    "teamfighttactics": "Teamfight Tactics",
    "bacon": "Legends of Runeterra",
    "lion": "2XKO",
}


def riot_icon_path(source_id):
    """Riot keeps a 256x256 icon of each game (e.g. Metadata/valorant.live/valorant.live.ico)."""
    path = os.path.join(RIOT_DATA, "Metadata", source_id, f"{source_id}.ico")
    return path if os.path.exists(path) else None


def riot_client_path():
    """RiotClientServices.exe, which can start any Riot game."""
    try:
        with open(os.path.join(RIOT_DATA, "RiotClientInstalls.json"), encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    path = data.get("rc_default") or data.get("rc_live")
    return os.path.normpath(path) if path and os.path.exists(path) else None


def scan_riot():
    client = riot_client_path()
    if not client:
        return []
    games = []
    for folder in glob.glob(os.path.join(RIOT_DATA, "Metadata", "*.*")):
        base = os.path.basename(folder)                  # e.g. "valorant.live"
        product, _, patchline = base.partition(".")
        if product not in RIOT_PRODUCTS or patchline not in ("live", "pbe"):
            continue
        path = ""
        try:
            with open(os.path.join(folder, f"{base}.product_settings.yaml"), encoding="utf-8") as f:
                m = re.search(r'^product_install_full_path:\s*"([^"]+)"', f.read(), re.M)
            if m and os.path.isdir(m.group(1)):
                path = os.path.normpath(m.group(1))
        except OSError:
            pass
        if patchline != "live" and not path:
            continue  # don't list test versions (PBE) you don't have
        name = RIOT_PRODUCTS[product] + ("" if patchline == "live" else f" ({patchline.upper()})")
        games.append(dict(source="riot", source_id=base, name=name, installed=bool(path),
                          install_dir=path, launch="",
                          launch_cmd=[client, f"--launch-product={product}", f"--launch-patchline={patchline}"]))
    return games
