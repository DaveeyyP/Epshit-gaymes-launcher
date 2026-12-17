#!/usr/bin/env bash
# Installs Epshit Gaymes Launcher on Linux (any distro): run  bash install_linux.sh  in this folder.
# - Its own Python environment in ~/.local/share/MiniLauncher/venv (nothing system-wide changes)
# - The window: your system's GTK web engine if it has one, otherwise Qt's (downloaded with pip)
# - A command (epshit-gaymes-launcher) and an entry in your app menu
# Run it again after updating the launcher's files; it only adds what's missing.
set -euo pipefail

HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
# the launcher's files: next to this script (installer / download), or two folders up (the repository)
[ -f "$HERE/launcher.py" ] || HERE="$(cd "$HERE/../.." && pwd)"
[ -f "$HERE/launcher.py" ] || { echo "launcher.py not found next to this script."; exit 1; }
DATA="${XDG_DATA_HOME:-$HOME/.local/share}"
VENV="$DATA/MiniLauncher/venv"
BIN="$HOME/.local/bin/epshit-gaymes-launcher"

say() { printf '\n\033[1;35m%s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31m%s\033[0m\n' "$*"; exit 1; }

PY="$(command -v python3 || true)"
[ -n "$PY" ] || fail "Python 3 is needed. Install it with your package manager (package name: python3), then run this again."
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || fail "Python 3.9 or newer is needed (you have $("$PY" --version))."
"$PY" -c 'import venv, ensurepip' 2>/dev/null || fail "Python's venv module is missing.
  Debian/Ubuntu/Mint:  sudo apt install python3-venv
  Fedora:              sudo dnf install python3
  Arch:                (included in python)
Then run this again."

# The window needs a web engine. Qt's (from pip) uses ~200 MB less memory with this launcher than GTK's
# WebKit, so it's the default; GTK's is used if Qt can't be installed. To pick GTK: ML_WEB=gtk bash <this>
HAS_GTK=no
if "$PY" -c "import gi; gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.1')" 2>/dev/null \
   || "$PY" -c "import gi; gi.require_version('Gtk','3.0'); gi.require_version('WebKit2','4.0')" 2>/dev/null; then
  HAS_GTK=yes
fi
GUI=qt
[ "${ML_WEB:-}" = gtk ] && [ "$HAS_GTK" = yes ] && GUI=gtk
if [ -x "$VENV/bin/python" ] && [ -f "$VENV/.gui" ] && [ "$(cat "$VENV/.gui")" != "$GUI" ]; then
  rm -rf "$VENV"  # the web engine changed: start fresh
fi

say "Setting up the launcher's Python environment ($GUI window)…"
if [ ! -x "$VENV/bin/python" ]; then
  if [ "$GUI" = gtk ]; then "$PY" -m venv --system-site-packages "$VENV"; else "$PY" -m venv "$VENV"; fi
fi
echo "$GUI" > "$VENV/.gui"
"$VENV/bin/python" -m pip install --upgrade --quiet pip
if [ "$GUI" = qt ] && ! "$VENV/bin/python" -m pip install --upgrade --quiet "pywebview[qt]" psutil pillow legendary-gl; then
  [ "$HAS_GTK" = yes ] || fail "Installing Qt failed. Alternatively install your distro's GTK WebKit for Python, then run this again:
  Debian/Ubuntu:  sudo apt install python3-gi gir1.2-webkit2-4.1
  Fedora:         sudo dnf install python3-gobject webkit2gtk4.1
  Arch:           sudo pacman -S python-gobject webkit2gtk-4.1"
  say "Qt couldn't be installed: using GTK's WebKit instead."
  GUI=gtk
  rm -rf "$VENV" && "$PY" -m venv --system-site-packages "$VENV" && echo gtk > "$VENV/.gui"
  "$VENV/bin/python" -m pip install --upgrade --quiet pip
fi
if [ "$GUI" = gtk ]; then
  "$VENV/bin/python" -m pip install --upgrade --quiet pywebview psutil pillow legendary-gl
fi

# Qt's X11 window support needs one small system library that some distros don't install by default
if [ "$GUI" = qt ] && ! ldconfig -p 2>/dev/null | grep -q "libxcb-cursor.so.0"; then
  say "One system library is missing: libxcb-cursor (Qt needs it for the window)."
  if command -v apt-get >/dev/null; then CMD="sudo apt install libxcb-cursor0"
  elif command -v dnf >/dev/null; then CMD="sudo dnf install xcb-util-cursor"
  elif command -v pacman >/dev/null; then CMD="sudo pacman -S xcb-util-cursor"
  elif command -v zypper >/dev/null; then CMD="sudo zypper install libxcb-cursor0"
  else CMD="(install xcb-util-cursor / libxcb-cursor0 with your package manager)"; fi
  echo "Install it with:   $CMD"
  if [ -t 0 ] && [ "${CMD#sudo}" != "$CMD" ]; then
    read -r -p "Run that now? [Y/n] " ans
    if [ -z "$ans" ] || [ "${ans,,}" = y ]; then $CMD || echo "(That didn't work: please install it yourself.)"; fi
  fi
fi

say "Adding the command and the app menu entry…"
mkdir -p "$(dirname "$BIN")" "$DATA/applications" "$DATA/icons/hicolor/256x256/apps"
cat > "$BIN" <<EOF
#!/usr/bin/env bash
export PYWEBVIEW_GUI=$GUI
# Qt: native Wayland window when the desktop uses Wayland (X11 otherwise)
[ "$GUI" = qt ] && [ -n "\${WAYLAND_DISPLAY:-}" ] && export QT_QPA_PLATFORM="\${QT_QPA_PLATFORM:-wayland;xcb}"
exec "$VENV/bin/python" "$HERE/launcher.py" "\$@"
EOF
chmod +x "$BIN"
"$VENV/bin/python" - "$HERE/minilauncher/web/logo.png" "$DATA/icons/hicolor/256x256/apps/epshit-gaymes-launcher.png" <<'EOF'
import sys
from PIL import Image
img = Image.open(sys.argv[1]).convert("RGBA")
img.thumbnail((256, 256))
canvas = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
canvas.paste(img, ((256 - img.width) // 2, (256 - img.height) // 2), img)
canvas.save(sys.argv[2])
EOF
cat > "$DATA/applications/epshit-gaymes-launcher.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Epshit Gaymes Launcher
Comment=All your games in one place
Exec="$BIN"
Icon=epshit-gaymes-launcher
Terminal=false
Categories=Game;
EOF
command -v update-desktop-database >/dev/null && update-desktop-database "$DATA/applications" >/dev/null 2>&1 || true
command -v gtk-update-icon-cache >/dev/null && gtk-update-icon-cache -q "$DATA/icons/hicolor" >/dev/null 2>&1 || true

say "Done!"
echo "Start it from your app menu (Games → Epshit Gaymes Launcher), or run: $BIN"
command -v wine >/dev/null || [ -d "$HOME/.config/heroic" ] || [ -d "$HOME/.var/app/com.heroicgameslauncher.hgl" ] || echo "
Tip: Epic games and Windows setups need Wine. The easiest way: install Heroic Games Launcher
(it brings its own Wine/Proton) and sign in to Epic there. This launcher then uses Heroic's sign-in and games."
command -v playerctl >/dev/null || echo "
Tip: for the Music player (Spotify), install playerctl, for example: sudo apt install playerctl
(Fedora: sudo dnf install playerctl, Arch: sudo pacman -S playerctl)"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "(~/.local/bin isn't in your PATH: use the app menu, or run $BIN)";; esac
