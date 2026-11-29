#!/bin/sh
# Build dist/Tandem-<version>-x86_64.AppImage: a portable Python 3.12 (python-appimage) with Tandem installed in it.
# Usage: packaging/appimage/build.sh   (needs network the first time; downloads are cached in ~/.cache/tandem-appimage)
set -eu
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
HERE="$ROOT/packaging/appimage"
CACHE="${XDG_CACHE_HOME:-$HOME/.cache}/tandem-appimage"
PY_URL="https://github.com/niess/python-appimage/releases/download/python3.12/python3.12.15-cp312-cp312-manylinux2014_x86_64.AppImage"
TOOL_URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' "$ROOT/pyproject.toml")"
OUT="$ROOT/dist/Tandem-$VERSION-x86_64.AppImage"

mkdir -p "$CACHE" "$ROOT/dist"
[ -s "$CACHE/py.AppImage" ] || curl -fsSLo "$CACHE/py.AppImage" "$PY_URL"
[ -s "$CACHE/appimagetool" ] || curl -fsSLo "$CACHE/appimagetool" "$TOOL_URL"
chmod +x "$CACHE/py.AppImage" "$CACHE/appimagetool"

WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
cd "$WORK"
"$CACHE/py.AppImage" --appimage-extract >/dev/null
APPDIR="$WORK/squashfs-root"
PY="$APPDIR/opt/python3.12/bin/python3.12"

# Tandem and its dependencies, from this checkout
"$PY" -s -m pip install --no-cache-dir --no-warn-script-location --disable-pip-version-check -q "$ROOT"
find "$APPDIR" -name __pycache__ -type d -prune -exec rm -rf {} +

# Replace python's launcher, menu entry and icon with Tandem's
rm -f "$APPDIR/AppRun" "$APPDIR"/*.desktop "$APPDIR"/*.png "$APPDIR/.DirIcon" "$APPDIR"/usr/share/metainfo/*.xml
cp "$HERE/AppRun" "$APPDIR/AppRun" && chmod +x "$APPDIR/AppRun"
cp "$HERE/tandem.desktop" "$APPDIR/tandem.desktop"
cp "$ROOT/src/tandem/web/static/icon.svg" "$APPDIR/tandem.svg"
ln -s tandem.svg "$APPDIR/.DirIcon"

chmod -R a+rX "$APPDIR"
rm -f "$OUT"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$CACHE/appimagetool" --no-appstream "$APPDIR" "$OUT" >/dev/null
echo "$OUT"
