Epshit Gaymes Launcher on Linux
================================

Install (any distro, no root needed):
  1. Open a terminal in this folder.
  2. Run:   bash install_linux.sh
  3. Start it from your app menu (Games -> Epshit Gaymes Launcher).

The script sets up its own Python environment (~/.local/share/MiniLauncher/venv), so nothing
system-wide changes. If it asks for a small system library (libxcb-cursor), say yes or run the
command it shows. Run it again any time you get new launcher files.

What works:
  - Steam games (normal Steam, Flatpak or Snap Steam), Steam playtime and download progress
  - Epic games: easiest with Heroic Games Launcher. Sign in to Epic in Heroic once; this launcher
    then uses Heroic's sign-in and installed games, and starts Epic games through Heroic
    (with Heroic's Wine/Proton settings). Without Heroic: Legendary + Wine.
  - Windows games and setup files: run with Wine (Heroic's or Lutris's Wine is used if you have one)
  - Linux games and installers (.sh / .run): run as they are
  - Discord activity (normal, Flatpak, Snap Discord and Vesktop)
  - Deleting games puts them in the Trash
Riot and Rockstar games are Windows-only launchers: those parts stay empty on Linux.

Your data (library, playtime, settings): ~/.local/share/MiniLauncher
Problems: ~/.local/share/MiniLauncher/errors.log has the details.
