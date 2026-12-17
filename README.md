# Epshit Gaymes Launcher

**Peak.**

All your games in one place: Steam, Epic Games, Riot, Rockstar and your own games, with cover art,
playtime tracking, downloads, Discord activity, themes and animated backgrounds.

## Download

Get the newest version from **[Releases](../../releases/latest)**:

| System  | File | How |
|---------|------|-----|
| Windows | `EpshitGaymesLauncher-Windows-Setup.exe` | Run it and follow the setup. No admin rights needed. |
| Linux   | `EpshitGaymesLauncher-Linux-Installer.sh` | In a terminal: `bash EpshitGaymesLauncher-Linux-Installer.sh` |

**Linux notes:** works on any distro with Python 3.9+. Epic games are easiest with
[Heroic Games Launcher](https://heroicgameslauncher.com): sign in to Epic there once, and this launcher uses
Heroic's sign-in and installed games. Windows games run through Wine. Riot and Rockstar are Windows-only.

Your library, playtime and settings are kept in `%APPDATA%\MiniLauncher` (Windows) or
`~/.local/share/MiniLauncher` (Linux). Updating or uninstalling the launcher keeps them.
Each person signs in with their own Epic account; sign-ins are never part of the launcher's files.

## Building it yourself

- **Windows:** double-click `installer/windows/build_installer.bat` (the installer step needs
  [Inno Setup 6](https://jrsoftware.org/isdl.php)).
- **Linux:** `bash installer/linux/make_installer.sh`, or run straight from this folder:
  `bash installer/linux/install_linux.sh`.
- **Both, automatically:** push a version tag (`git tag v1.0.1 && git push origin v1.0.1`) and GitHub
  builds both installers and publishes them under Releases.

---
*A fan-made parody project. Not affiliated with or endorsed by Epic Games, Valve, Riot Games or Rockstar Games.*
