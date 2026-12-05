#!/usr/bin/env bash
# Build Tandem-<version>-x86_64.flatpak from the frozen app (build/dist/Tandem, made by scripts/build_appimage.sh),
# install it like a user would, and smoke-test it. Install on Bazzite/Fedora/any Flatpak system by double-clicking
# the file (Discover / GNOME Software), or: flatpak install --user Tandem-<version>-x86_64.flatpak
# Needs: flatpak and network access to Flathub (the runtime and org.flatpak.Builder come from there).
set -euo pipefail
cd "$(dirname "$0")/.."
ROOT="$PWD"
APP=io.github.kaorii_ako.Tandem
VERSION="$(sed -n 's/^version = "\(.*\)"/\1/p' pyproject.toml)"
OUT="$ROOT/build/Tandem-$VERSION-x86_64.flatpak"
[ -x build/dist/Tandem/tandem ] || { echo "build the frozen app first: scripts/build_appimage.sh"; exit 1; }

echo "== runtime"
flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak install --user -y --noninteractive flathub org.freedesktop.Platform//25.08 org.freedesktop.Sdk//25.08 \
  org.flatpak.Builder

echo "== build"
sed -i "s|<release version=\"[^\"]*\" date=\"[^\"]*\"/>|<release version=\"$VERSION\" date=\"$(date +%F)\"/>|" \
  packaging/flatpak/$APP.metainfo.xml
rm -rf build/flatpak-build build/flatpak-repo
flatpak run org.flatpak.Builder --user --force-clean --disable-rofiles-fuse --repo=build/flatpak-repo \
  build/flatpak-build packaging/flatpak/$APP.yml
flatpak build-bundle --runtime-repo=https://dl.flathub.org/repo/flathub.flatpakrepo build/flatpak-repo "$OUT" "$APP"
(cd build && sha256sum "$(basename "$OUT")" > "$(basename "$OUT").sha256")
echo "built $OUT ($(du -h "$OUT" | cut -f1))"

echo "== install it like a user, then smoke-test"
flatpak uninstall --user -y --noninteractive "$APP" >/dev/null 2>&1 || true
flatpak install --user -y --noninteractive "$OUT"
export TANDEM_HOME="$(mktemp -d -p "$HOME" .tandem-flatpak-smoke.XXXX)"  # inside home: the app can see it
PORT=7899
fail() { echo "FLATPAK SMOKE FAIL: $*"; tail -40 "$TANDEM_HOME/up.log" 2>/dev/null; exit 1; }
trap 'flatpak kill "$APP" >/dev/null 2>&1 || true; rm -rf "$TANDEM_HOME"' EXIT
flatpak run --env=TANDEM_HOME="$TANDEM_HOME" "$APP" selftest | tee "$TANDEM_HOME/selftest.json"
grep -q '"sqlite_vec": true' "$TANDEM_HOME/selftest.json" || fail "sqlite-vec did not load"
flatpak run --env=TANDEM_HOME="$TANDEM_HOME" "$APP" up --port "$PORT" > "$TANDEM_HOME/up.log" 2>&1 &
for i in $(seq 1 120); do
  curl -fsS -H "X-Tandem-Token: $(cat "$TANDEM_HOME/token" 2>/dev/null)" "http://127.0.0.1:$PORT/api/status" > "$TANDEM_HOME/status.json" 2>/dev/null && break
  sleep 0.5
done
grep -q '"daemon":true' "$TANDEM_HOME/status.json" || fail "/api/status never answered"
CODE=$(curl -s -o /dev/null -w '%{http_code}' -H "X-Tandem-Token: $(cat "$TANDEM_HOME/token" 2>/dev/null)" "http://127.0.0.1:$PORT/onboarding")
[ "$CODE" = 200 ] || fail "/onboarding returned $CODE"
echo "== the app window, inside the sandbox"
flatpak run --env=TANDEM_HOME="$TANDEM_HOME" --env=QT_QPA_PLATFORM=offscreen "$APP" \
  window "http://127.0.0.1:$PORT/onboarding" --selftest > "$TANDEM_HOME/window.log" 2>&1 || true
grep -q '"ok": true' "$TANDEM_HOME/window.log" || { tail -30 "$TANDEM_HOME/window.log"; fail "the window did not load the app"; }
echo "== host tools from inside the sandbox (git runs on the system)"
flatpak run --command=git "$APP" --version || fail "git through flatpak-spawn failed"
TOKEN="$(cat "$TANDEM_HOME/token")"
curl -fsS -X POST -H "X-Tandem-Token: $TOKEN" -H 'Content-Type: application/json' -d '{}' \
  "http://127.0.0.1:$PORT/api/quit" >/dev/null
for i in $(seq 1 40); do curl -s "http://127.0.0.1:$PORT/api/status" >/dev/null || break; sleep 0.25; done
echo "FLATPAK SMOKE OK"
