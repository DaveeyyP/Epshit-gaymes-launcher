"""Settings shared by every file: paths and sizes. (Colors are in web/style.css.)"""

import os

from .system import data_dir


# Discord activity: paste your Discord application's ID here (see discord.py). Empty = off.
DISCORD_APP_ID = "1582367671822061700"

APP_NAME = "Epshit Gaymes Launcher"  # data folder: %APPDATA%\\MiniLauncher (Windows), ~/.local/share/MiniLauncher (Linux)
DATA_DIR = data_dir()
DATA_FILE = os.path.join(DATA_DIR, "games.json")
COVER_DIR = os.path.join(DATA_DIR, "covers")
STEAM_APPS_CACHE = os.path.join(DATA_DIR, "steam_apps.json")  # Steam store answers: appid -> [type, name]
EPIC_MANIFESTS = r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Manifests"
EPIC_CATCACHE = r"C:\ProgramData\Epic\EpicGamesLauncher\Data\Catalog\catcache.bin"
RIOT_DATA = r"C:\ProgramData\Riot Games"
SOFTWARE_GENRES = {"51", "52", "53", "55", "56", "57", "58", "59", "60"}  # Steam's software genre ids
POLL_SECONDS = 5

# Where updates come from: the newest release on this GitHub repository
GITHUB_REPO = "DaveeyyP/Epshit-gaymes-launcher"

# Card size (cover is 2:3 like Epic/Steam library art); covers are served at 2x this size
CARD_W = 180
COVER_H = 270

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MiniLauncher/1.0"
