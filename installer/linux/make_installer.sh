#!/usr/bin/env bash
# Builds the one-file Linux installer: EpshitGaymesLauncher-Linux-Installer.sh
# (the launcher's files packed inside a small script). Run from anywhere: bash installer/linux/make_installer.sh
set -euo pipefail
HERE="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
OUT="${1:-$ROOT/dist-installer}"
mkdir -p "$OUT"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
PKG="$TMP/epshit-gaymes-launcher"
mkdir -p "$PKG"
cp -r "$ROOT/launcher.py" "$ROOT/minilauncher" "$PKG/"
cp "$HERE/install_linux.sh" "$HERE/README_LINUX.txt" "$PKG/"
find "$PKG" -name __pycache__ -prune -exec rm -rf {} +
# the version number (from GitHub's build), so installed copies know when there's a newer one
if [ -n "${APP_VERSION:-}" ]; then printf 'VERSION = "%s"\n' "$APP_VERSION" > "$PKG/minilauncher/version.py"; fi
tar -czf "$TMP/app.tar.gz" -C "$TMP" epshit-gaymes-launcher

INSTALLER="$OUT/EpshitGaymesLauncher-Linux-Installer.sh"
cat > "$INSTALLER" <<'HEADER'
#!/usr/bin/env bash
# Epshit Gaymes Launcher - Linux installer. Run:  bash EpshitGaymesLauncher-Linux-Installer.sh
# Puts the launcher in ~/.local/share/MiniLauncher/app, then sets it up (no root needed).
set -euo pipefail
DEST="${XDG_DATA_HOME:-$HOME/.local/share}/MiniLauncher/app"
echo "Installing Epshit Gaymes Launcher to $DEST …"
rm -rf "$DEST.new" && mkdir -p "$DEST.new"
LINE=$(awk '/^__ARCHIVE_BELOW__$/ {print NR + 1; exit 0}' "$0")
tail -n +"$LINE" "$0" | tar -xz -C "$DEST.new" --strip-components=1
rm -rf "$DEST" && mv "$DEST.new" "$DEST"   # (an older version is replaced; your library and settings stay)
exec bash "$DEST/install_linux.sh"
__ARCHIVE_BELOW__
HEADER
cat "$TMP/app.tar.gz" >> "$INSTALLER"
chmod +x "$INSTALLER"
echo "Built: $INSTALLER ($(du -h "$INSTALLER" | cut -f1))"
