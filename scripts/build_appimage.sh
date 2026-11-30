#!/usr/bin/env bash
# Build Tandem-<version>-x86_64.AppImage and smoke-test it. Works without CI.
#   scripts/build_appimage.sh            # build + smoke test
#   SKIP_SMOKE=1 scripts/build_appimage.sh
# Build on the oldest distro you want to support (CI uses Ubuntu 22.04, glibc 2.35): the AppImage runs on that
# glibc and newer (Bazzite/Fedora, Ubuntu 22.04+). Needs: python3.12 (or uv), curl, desktop-file-validate
# (apt install desktop-file-utils / dnf install desktop-file-utils). No root and no FUSE needed to build.
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml | head -1)"
ARCH=x86_64
OUT="$ROOT/build/Tandem-$VERSION-$ARCH.AppImage"
APPIMAGETOOL_VERSION="${APPIMAGETOOL_VERSION:-1.9.0}"
mkdir -p build

echo "== Python environment"
if [ ! -x build/venv/bin/python ]; then
  if command -v uv >/dev/null; then uv venv -q -p 3.12 build/venv; else python3.12 -m venv build/venv; fi
fi
PY="$ROOT/build/venv/bin/python"
if command -v uv >/dev/null; then
  uv pip install -q --python "$PY" ".[desktop]" "pyinstaller>=6.10"
else
  "$PY" -m pip install -q ".[desktop]" "pyinstaller>=6.10"
fi

echo "== Freeze with PyInstaller (one folder)"
rm -rf build/dist build/work build/AppDir
"$PY" -m PyInstaller --noconfirm --log-level WARN --distpath build/dist --workpath build/work packaging/tandem.spec

echo "== Check the frozen folder before packing"
build/dist/Tandem/tandem selftest >/dev/null

echo "== AppDir"
APPDIR="$ROOT/build/AppDir"
mkdir -p "$APPDIR/usr/lib/tandem" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/256x256/apps"
cp -a build/dist/Tandem/. "$APPDIR/usr/lib/tandem/"
cp packaging/linux/AppRun "$APPDIR/AppRun"
chmod +x "$APPDIR/AppRun"
cp packaging/linux/tandem.desktop "$APPDIR/tandem.desktop"
cp packaging/linux/tandem.desktop "$APPDIR/usr/share/applications/tandem.desktop"
cp packaging/linux/tandem.png "$APPDIR/tandem.png"
cp packaging/linux/tandem.png "$APPDIR/usr/share/icons/hicolor/256x256/apps/tandem.png"
ln -sf tandem.png "$APPDIR/.DirIcon"

command -v desktop-file-validate >/dev/null || { echo "install desktop-file-utils (appimagetool needs desktop-file-validate)"; exit 1; }
desktop-file-validate "$APPDIR/tandem.desktop"

echo "== appimagetool $APPIMAGETOOL_VERSION"
TOOL="$ROOT/build/appimagetool-$APPIMAGETOOL_VERSION-$ARCH.AppImage"
if [ ! -x "$TOOL" ]; then
  curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-$ARCH.AppImage"
  chmod +x "$TOOL"
fi
# no FUSE in containers and CI: run the tool from its own extracted copy
ARCH=$ARCH APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT" >/dev/null
( cd build && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256" )
echo "built $OUT ($(du -h "$OUT" | cut -f1))"
cat "$OUT.sha256"

if [ "${SKIP_SMOKE:-}" = "1" ]; then exit 0; fi
exec scripts/smoke_test.sh "$OUT"
