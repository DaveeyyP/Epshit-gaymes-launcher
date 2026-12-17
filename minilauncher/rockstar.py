"""Rockstar Games Launcher: your Rockstar games and how to start them.

Installed games: the Rockstar launcher records each one in the Windows registry
(HKEY_LOCAL_MACHINE\\SOFTWARE\\WOW6432Node\\Rockstar Games\\<game>, value InstallFolder).
Not installed: Rockstar's own game list is encrypted, but every Rockstar game you've played
keeps a folder in Documents\\Rockstar Games, so those are listed as not installed.
"""

import glob
import os
import re

NOT_GAMES = {"Launcher", "Rockstar Games Social Club", "Social Club"}
NOT_THE_GAME = ("unins", "crash", "setup", "redist", "vc_", "dxsetup", "launcher", "error")
# folder names Rockstar uses -> the games' full names
FULL_NAMES = {
    "GTA V": "Grand Theft Auto V", "GTAV": "Grand Theft Auto V",
    "GTAV Enhanced": "Grand Theft Auto V Enhanced", "GTA V Enhanced": "Grand Theft Auto V Enhanced",
    "GTA IV": "Grand Theft Auto IV", "GTAIV": "Grand Theft Auto IV",
    "Bully": "Bully: Scholarship Edition", "LA Noire": "L.A. Noire",
}
DEFAULT_LAUNCHER = r"C:\Program Files\Rockstar Games\Launcher\Launcher.exe"


def game_exe(folder):
    """The program that starts a Rockstar game. Their 'Play...' programs (PlayGTAV.exe,
    PlayRDR2.exe) open the Rockstar launcher by themselves; otherwise take the biggest .exe."""
    exes = [e for e in glob.glob(os.path.join(folder, "*.exe"))
            if not any(w in os.path.basename(e).lower() for w in NOT_THE_GAME)]
    play = [e for e in exes if os.path.basename(e).lower().startswith("play")]
    if play:
        return play[0]
    return max(exes, key=os.path.getsize) if exes else None


def game_id(name):
    """Same id for a game whether it was found in the registry or in Documents."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


def installed_games():
    """(full name, install folder) for each installed Rockstar game, plus the launcher's path."""
    try:
        import winreg
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Rockstar Games")
    except (ImportError, OSError):
        return [], DEFAULT_LAUNCHER
    games, launcher = [], DEFAULT_LAUNCHER
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, name) as key:
                    folder = os.path.normpath(winreg.QueryValueEx(key, "InstallFolder")[0])
            except OSError:
                continue
            if name == "Launcher":
                launcher = os.path.join(folder, "Launcher.exe")
            elif name not in NOT_GAMES and os.path.isdir(folder):
                games.append((FULL_NAMES.get(name, name), folder))
    return games, launcher


def played_games():
    """Full names of the Rockstar games that have a folder in Documents\\Rockstar Games."""
    names = []
    for docs in (os.path.join(os.path.expanduser("~"), "Documents"),
                 os.path.join(os.path.expanduser("~"), "OneDrive", "Documents")):
        for folder in glob.glob(os.path.join(docs, "Rockstar Games", "*")):
            name = os.path.basename(folder)
            if os.path.isdir(folder) and name not in NOT_GAMES:
                names.append(FULL_NAMES.get(name, name))
    return names


def scan_rockstar():
    installed, launcher = installed_games()
    games = {}
    for name, folder in installed:
        exe = game_exe(folder)
        if exe:
            games[game_id(name)] = dict(source="rockstar", source_id=game_id(name), name=name,
                                        install_dir=folder, launch="", launch_cmd=[exe])
    if os.path.exists(launcher):
        for name in played_games():
            # not installed: "Install" opens the Rockstar launcher
            games.setdefault(game_id(name), dict(source="rockstar", source_id=game_id(name), name=name,
                                                 installed=False, install_dir="", launch="",
                                                 launch_cmd=[launcher]))
    return list(games.values())
