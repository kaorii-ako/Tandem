#!/usr/bin/env bash
# Smoke-test a built Tandem (the AppImage, or the frozen folder's binary): it starts, answers /api/status,
# serves the app page, loads sqlite-vec, and stops cleanly when asked to quit.
#   scripts/smoke_test.sh build/Tandem-<version>-x86_64.AppImage
set -euo pipefail
BIN="$(readlink -f "$1")"
PORT="${PORT:-7898}"
export TANDEM_HOME="$(mktemp -d)"
export APPIMAGE_EXTRACT_AND_RUN=1   # works with or without FUSE
trap 'kill "$PID" 2>/dev/null || true; rm -rf "$TANDEM_HOME"' EXIT
fail() { echo "SMOKE FAIL: $*"; [ -f "$TANDEM_HOME/up.log" ] && tail -40 "$TANDEM_HOME/up.log"; exit 1; }

echo "== selftest (bundled files, sqlite-vec)"
"$BIN" selftest | tee "$TANDEM_HOME/selftest.json"
grep -q '"sqlite_vec": true' "$TANDEM_HOME/selftest.json" || fail "sqlite-vec did not load"
"$BIN" --version

echo "== start headless"
"$BIN" up --port "$PORT" > "$TANDEM_HOME/up.log" 2>&1 &
PID=$!
for i in $(seq 1 120); do
  curl -fsS -H "X-Tandem-Token: $(cat "$TANDEM_HOME/token" 2>/dev/null)" "http://127.0.0.1:$PORT/api/status" > "$TANDEM_HOME/status.json" 2>/dev/null && break
  kill -0 "$PID" 2>/dev/null || fail "the process exited while starting"
  sleep 0.5
done
[ -s "$TANDEM_HOME/status.json" ] || fail "/api/status never answered"
grep -q '"daemon":true' "$TANDEM_HOME/status.json" || fail "status says no daemon: $(cat "$TANDEM_HOME/status.json")"
echo "status: $(head -c 160 "$TANDEM_HOME/status.json")..."

echo "== serves the app"
CODE=$(curl -s -o "$TANDEM_HOME/page.html" -w '%{http_code}' -H "X-Tandem-Token: $(cat "$TANDEM_HOME/token" 2>/dev/null)" "http://127.0.0.1:$PORT/onboarding")
[ "$CODE" = 200 ] || fail "/onboarding returned $CODE"
grep -q "Set up Tandem" "$TANDEM_HOME/page.html" || fail "onboarding page content missing"
for f in app.html app.js core.js cards.js sheets.js overlay.js app.css fonts/atkinson-next-latin.woff2; do
  C=$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/static/$f")
  [ "$C" = 200 ] || fail "/static/$f returned $C"
done

echo "== the app window (built-in engine) opens the app"
QT_QPA_PLATFORM=offscreen timeout 120 "$BIN" window "http://127.0.0.1:$PORT/onboarding" --selftest \
  > "$TANDEM_HOME/window.log" 2>&1 || { tail -30 "$TANDEM_HOME/window.log"; fail "the app window did not load the app"; }
grep -q '"ok": true' "$TANDEM_HOME/window.log" || { tail -30 "$TANDEM_HOME/window.log"; fail "window self-test said no"; }
grep -o '"title": "[^"]*"' "$TANDEM_HOME/window.log"

echo "== stops cleanly (Quit Tandem)"
TOKEN="$(cat "$TANDEM_HOME/token")"
curl -fsS -X POST -H "X-Tandem-Token: $TOKEN" -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$PORT/api/quit" >/dev/null
for i in $(seq 1 40); do kill -0 "$PID" 2>/dev/null || break; sleep 0.25; done
if kill -0 "$PID" 2>/dev/null; then fail "still running 10 s after Quit"; fi
wait "$PID" && RC=0 || RC=$?
[ "$RC" = 0 ] || fail "exited with code $RC"

echo "== opened like a double-click: the launcher exits, the service keeps its files"
P2=$((PORT + 1))
TANDEM_NO_WINDOW=1 "$BIN" app --port "$P2" > "$TANDEM_HOME/app.log" 2>&1 || fail "tandem app failed: $(cat "$TANDEM_HOME/app.log")"
sleep 2  # the launcher has exited; an AppImage's mount for it is gone by now
for path in /onboarding /static/login.html /static/onboarding.js /api/status; do
  C=$(curl -s -o /dev/null -w '%{http_code}' -H "X-Tandem-Token: $(cat "$TANDEM_HOME/token" 2>/dev/null)" "http://127.0.0.1:$P2$path")
  [ "$C" = 200 ] || { tail -30 "$TANDEM_HOME/tandem.log" 2>/dev/null; fail "$path returned $C after the launcher exited"; }
done
TOKEN="$(cat "$TANDEM_HOME/token")"
curl -fsS -X POST -H "X-Tandem-Token: $TOKEN" -H 'Content-Type: application/json' -d '{}' "http://127.0.0.1:$P2/api/quit" >/dev/null
for i in $(seq 1 80); do pgrep -f "up --port $P2" >/dev/null || break; sleep 0.25; done  # until it has fully exited
pgrep -f "up --port $P2" >/dev/null && fail "the service started by the launcher still runs 20 s after Quit"
python3 - "$TANDEM_HOME/tandem.db" <<'PY' || fail "no clean stop in the audit log"
import sqlite3, sys
events = [r[0] for r in sqlite3.connect(sys.argv[1]).execute("SELECT event FROM audit_log ORDER BY id")]
assert "daemon_started" in events and events[-1] == "daemon_stopped", events[-5:]
print("audit log: daemon_started ... daemon_stopped")
PY
echo "SMOKE OK"
