# Handoff history (v0.2 – v1.0.5, kept for reference; the current handoff is HANDOFF.md)
updated: 2026-11-29
status: docs/REDESIGN_SPEC.md built on branch `claude/minimal-ui` (pushed, not merged); next is testing on the laptop
and on a Windows PC

Read this first. It holds every decision the user made, so a fresh session (local or cloud) can continue without
asking again.

## Where things stand

- **Current UI:** a dark, Grok-inspired agent chat with searchable history on the left, live agent/model status in
  the header, and real task progress, approvals and reviewable changes inline in the conversation. Activity,
  Spaces, Memory and Settings remain available from the history sidebar; the conversation takes the full screen on
  phones.
- **New backend (additive, migration 9)**: chats (`threads`, `chat.thread_id`; old messages went into one chat
  titled "Earlier"), space `kind` and `tint`, task `criteria` ("done when"), `playbooks`. New endpoints:
  `GET/POST /api/threads`, `POST /api/threads/{id}`, `GET /api/chat?thread=`, `POST /api/tasks/{id}/cancel`,
  `GET /api/today?space=`, `GET/POST /api/playbooks`, `POST /api/playbooks/{id}[/delete]`, `GET/POST /api/profile`,
  `POST /api/profile/share`, `GET /api/stocks/analyze/{symbol}`, `GET /api/stocks/watchlist`,
  `GET /api/stocks/journal`, `GET /api/proposals/declined`, `GET /api/events` (Server-Sent Events, polling is the
  fallback), `POST /api/quit`. No existing route was removed or changed shape. `POST /api/chat` without a
  `thread_id` uses your latest chat, as before.
- **Daily use**: Today card per space kind from real data only (lines are left out when a source isn't connected);
  quick capture in Life ("remind me …" / "todo …": a Linear issue after one approval, or a local reminder);
  "done when" lines (commands must pass in the sandbox; plain lines are ticked by the local model and never
  escalate); About you (procedural memory from the person only, private by default, safety eval covers rewrite
  attempts from a file); `/analyze`, `/compare`, `/watchlist`, `/journal` (numbers from code, chart as inline SVG);
  playbooks (three examples ship switched off); weekly goal check-in agent template (created paused); quiet hours
  for reports and ideas (`proactive.quiet_hours`, default 22:00-08:00); declined-idea feedback in Settings ›
  Advanced; agent reports and the desk summary now arrive as chat messages in their space.
- **Visual system**: rewritten (DESIGN.md, PRODUCT.md, `.impeccable/design.json`). Dark default, light theme,
  one accent, contrast table in DESIGN.md. The concourse band, gate numeral and split-flap are gone.
- **Windows**: kill switch works without SIGUSR1 (flag file + 0.1 s daemon poll; a test measures the halt under
  one second), child processes run in their own group and stop with `taskkill /T` then `/F`, managed llama.cpp
  picks Windows CUDA/Vulkan/CPU zips and verifies the SHA-256 GitHub publishes (it now refuses unverified builds
  on every OS), start at login uses Task Scheduler (falls back to the per-user Run key), `tandem app --install`
  makes a Start menu shortcut with Windows' own scripting host, Edge is the app window, data in `%APPDATA%\Tandem`,
  one daemon per data folder (file lock), **Quit Tandem** in the menu / `tandem stop`. The Anthropic-account
  sign-in is hidden on Windows (no `ant` build); API key and Google Cloud work. Without Git, a sandbox now fails
  with "install Git for Windows" instead of crashing.
- **Downloads**: `packaging/tandem.spec` (PyInstaller one-folder), `packaging/linux/` (AppRun, desktop entry, icon),
  `packaging/windows/tandem.iss` (Inno Setup, per-user), `scripts/build_appimage.sh`, `scripts/smoke_test.sh`,
  `scripts/build_windows.ps1`, `.github/workflows/release.yml` (tags `v*` and Run workflow). Version comes from
  `pyproject.toml` (now 0.2.0). On Windows the console command is `tandem.com` next to the windowed `Tandem.exe`
  (Windows file names ignore case, so `tandem.exe` can't sit next to `Tandem.exe`; `.com` is found first in a
  terminal, like Visual Studio's devenv.com).
- **AppImage built and smoke-tested in the cloud session** (Ubuntu 24.04 container, so glibc 2.39; CI builds the
  release one on Ubuntu 22.04): `Tandem-0.2.0-x86_64.AppImage`, 31,631,864 bytes,
  SHA-256 `5babe1771dcdf79d5414716d0e0a2c18d272e0c6a46bb45019ba886d787bd131`. Smoke test: `selftest` (bundled files,
  sqlite-vec v0.1.9 loads), `up` answers `/api/status`, serves `/onboarding` and every static file, **Quit**
  stops it with exit 0 and `daemon_stopped` last in the audit log; `--appimage-extract-and-run` works without FUSE.
- **Tests** (at the time): 272 passed, 1 skipped (podman) on Linux (baseline was 227 passed, 1 skipped). GitHub Actions does run
  on this repository now (runs 29-33+), on ubuntu-latest and windows-latest; the first Windows run found 15
  failures, fixed in commit 22f6a9f (see "Windows" below for the current state).
- **UI check**: `scripts/ui_check.py` passes at 1440, 1024 and 390 px in dark and light: no console errors, no
  failed `/api` requests, no horizontal overflow, no serious or critical axe-core issues on 26 screens per
  combination (156 screenshots), plus 26 scripted flows. Every screenshot was looked at.

## Coverage checklist: the old app → where it lives now

| Feature (README "The app", before) | Where it is now |
|---|---|
| Chat: ask in plain words, local model first | The main screen (composer at the bottom; centered when the chat is empty) |
| Pick a folder | Composer "+" › Folder (pill), `/repo`; sharing folders: Settings › Folders |
| Private / Plan first / Claude reviews | Composer "+" menu (removable pills) |
| Choose a space | Top-bar space name, the space pill, "+" › Space, Ctrl/Cmd+1-9, palette |
| Who is working and why Claude stepped in | Route line under each reply; Details expands the attempts |
| Inline OK before outside effects | Approval card in the reply; also Activity › Needs you |
| Changed files, Review / Apply to folder / Discard | Changes card in the reply (per-file diff, criteria); Activity row detail |
| Ideas from the proactive loop | Idea card in the chat; Activity › Needs you; feedback history in Settings › Advanced |
| Use Claude for this (held tasks) | Claude card in the reply; Activity › Needs you; `/claude <id>`; Telegram `/claude` |
| Tasks: every task with attempts and diffs | Activity sheet (needs-you count, menu › Activity, `/tasks`, palette, `#tasks`) |
| Approval queue | Activity › Needs you (`/approvals`) |
| Audit log + Verify chain | Settings › Advanced |
| Spaces with agents, memory, accounts, alerts | Pick: space switcher; manage: Settings › Spaces and agents (`/spaces`, `#spaces`) |
| Stocks: watchlist, price alerts, paper desk | `/stocks`, `/analyze`, `/compare`, `/watchlist`, `/journal` cards; desk summary card in the Stocks chat; watchlist, alerts, rules, run now, reset: Settings › Stocks (`#stocks`) |
| Models: what's running, last test, Get and use | Settings › Models (`/models`, `#models`); model name in the composer and the running popover |
| Memory: search, teach standing instructions | Settings › Memory (`/memory`, `#memory`), with About you (`/about` asks in chat) |
| Settings: harness, Claude on/off, sign-in, ask-first, caps | Settings › General |
| Alerts, connected accounts | Settings › Alerts, Settings › Connected accounts |
| Proactive ideas on/off | Settings › Advanced (with quiet hours) |
| Keep awake, desktop control | Settings › General |
| Account (public mode), People | Settings › Account (`/account`, `#account`), Settings › People (admins) |
| Stop all agents (sidebar) | Top bar, always visible, one click; Ctrl/Cmd+Shift+.; `/stop`; red strip with Resume |
| Engine dot and spend (sidebar foot) | Running indicator popover in the top bar; top of Settings › General |
| Onboarding | `/onboarding`, restyled, same flow; ends with "Open Tandem" |
| Sign in (public mode) | `/login`, restyled |
| `dashboard.html` | Removed (unused); `/dashboard` redirects to `/app#tasks`, which opens Activity |

## How to run the UI check

```sh
uv pip install playwright            # uses the system Chromium at /opt/pw-browsers/chromium (CHROMIUM=... to change)
.venv/bin/python scripts/ui_check.py # all widths and themes, then the flows; ~10 minutes
ONLY=screens VIEWS=1440-dark .venv/bin/python scripts/ui_check.py   # one combination, quicker
ONLY=flows .venv/bin/python scripts/ui_check.py
.venv/bin/python scripts/demo_server.py --home /tmp/tandem-demo --port 7799   # click around by hand
```

It starts `scripts/demo_server.py` (fake model, seeded spaces, chats, a real sandbox diff, an approval, a held
task, an idea, stock bars, paper trades; connectors answer canned text unless `--no-connectors`). axe-core is
fetched once with `npm pack` into `scripts/.cache/` (or set `AXE_JS`). Screenshots go to `ui-shots/` (gitignored).

## Test on the laptop (in this order)

1. `git checkout claude/minimal-ui && uv venv -p 3.12 && uv pip install -e '.[dev]' && .venv/bin/pytest -q`.
2. `tandem app`: the existing database migrates (your old chat appears as one chat titled "Earlier"). Check the
   Life, Dev and Stocks spaces' Today cards with your real accounts connected; a disconnected one must show nothing.
3. A real local model: send a task with a `done when` command (for example `` `pytest -q` ``) in a Dev chat; a
   failing command must fail the attempt and keep Apply off.
4. Quick capture in Life with Linear connected: "remind me to …" shows one approval card; approving creates the issue.
5. `/analyze NVDA` against live Yahoo prices (needs network to query1.finance.yahoo.com).
6. Real Claude sign-in and the ask-first card ("Use Claude for this") on a task the local model can't finish.
7. Real alerts: a report during quiet hours must not buzz the phone but must appear in the chat.
8. The AppImage on Bazzite: download it from a release (or `scripts/build_appimage.sh` on an Ubuntu 22.04 box or
   toolbox), `chmod +x`, double-click: the window opens, closing it leaves agents running, menu › Quit Tandem stops
   it. Then `./Tandem-*.AppImage app --install` and open it from the app menu.

## This pass (after the independent review)

- **Command cards are messages.** `POST /api/chat/card` runs `/today`, `/stocks`, `/analyze`, `/compare`, `/watchlist`
  and `/journal` through the same code as the GET routes (the numbers never come from a model) and saves the card in the
  chat (`chat.kind` / `chat.data`); a reload shows it again. A card typed into a new chat starts its own chat.
- **Today is never stale.** The 60 s cache now carries a revision built from the writes that can change the card
  (relevant audit events, task state, approval state), so a decided approval, an applied diff or a finished agent
  report shows on the next read — including writes made by the daemon or another process, not just the web API.
- **Renaming a chat is not an event.** It still renames and is still in the audit log, but it no longer appears on the
  `/api/events` stream.
- **Spaces keep one order.** They are listed by creation time with `rowid` as the tie-break, so spaces created in the
  same millisecond no longer swap places and Ctrl/Cmd+1..9 always picks the same one.
- **Windows smoke test:** `tandem stop --port <port>` in `scripts/build_windows.ps1`; the daemon the test starts
  listens on the test port, not the configured default, so the old call left it running and failed the build.
- Tests: 279 passed, 1 skipped on Linux (`ci` run 46249273879: ubuntu-latest and windows-latest both green). UI
  check: 156 screenshots, 0 axe issues, 0 errors. Release build (manual `workflow_dispatch` on 18beaba): Windows
  installer + portable zip and the AppImage all green.

### The independent review: every finding and what was done

A separate agent that had not seen the work checked items 1-11 of the goal. Verdicts: 1-5, 7, 9, 11 pass;
6 and 8 partial; 10 failed only on the Windows release build. Its findings, most important first:

1. Windows release build broken (`uv venv` has no pip). **Fixed** (install with uv); the release workflow then built and
   smoke-tested the installer, portable zip and AppImage.
2. Stop all agents announced success even when `/api/kill` failed. **Fixed**: it says "Stop failed" and shows why.
3. Phone tap targets under 44px (needs-you count, brand, chips, pills, reply actions, inputs). **Fixed**, and
   `scripts/ui_check.py` now fails on any visible control under 44x44 at 390px.
4. Suggestion chips were not per space. **Fixed**: approvals and held tasks are filtered to the current space; the
   Dev watcher chip shows only in Dev spaces, the brief only in Life, the watchlist only in Stocks. `/api/board` rows
   gained a `space_id` field (additive).
5. Command cards vanished on reload. **Fixed** (`POST /api/chat/card`, see above). The interview and "save as
   playbook" cards stay in the page only: they are forms, and what they save is kept.
6. Today's cache was never cleared. **Fixed** (revisioned cache, see above).
7. Ideas appeared at the bottom of every chat. **Fixed**: shown in your newest chat only, and always in Activity.
8. A playbook's done-when lines stuck to the next message. **Fixed**: folder and lines are restored after it runs.
9. No `/compare` test or screens. **Fixed**: `test_command_cards_are_saved_in_the_chat_and_compare_two`, and the flows
   in `ui_check.py` run `/compare`, `/watchlist` and `/journal` and check them against the API.
10. Temporary branch trigger in `release.yml`. **Removed.**
11. Chat renames reached admins on the event stream. **Fixed** (renames are no longer stream events).

### The second review: checking the fixes above

A second agent that had not seen the work re-checked the fixes. Verdicts: Today freshness, the event stream, Stop all
agents, phone tap targets, per-space chips, ideas in the newest chat, space order and the release trigger pass;
command cards and playbooks partial. Its findings and what was done:

1. A playbook with no done-when lines sent your pending lines with it, then put them back on your next message.
   **Fixed**: the playbook's own lines (or none) go with it, and yours stay for your next message.
2. `/today` was still a page-only card that vanished on reload, against the spec. **Fixed**: `/today` goes through
   `POST /api/chat/card` too (open to everyone, built for that person and space only) and is saved in the chat.
   Tests: `test_today_card_is_saved_in_the_chat_for_anyone`, and a reload flow in `ui_check.py`.
3. The "Stop all agents failed" note was hidden by the refresh straight after. **Fixed**: it is a note in the chat
   that stays.
4. "Newest chat" (where ideas show) did not update after you posted in an older chat. **Fixed**: the chat list reloads
   after every send.
5. The stocks lines on Today could be up to 60 s old after a watchlist, alert, position or trade change. **Fixed**:
   those tables are part of the cache revision. Test: `test_today_stocks_lines_follow_the_watchlist`.
6. The phone tap-target check only looked at controls on screen and skipped whole containers. **Fixed**: it checks
   every rendered control, scrolled or not, and only exempts links inside running text (WCAG 2.5.8's inline
   exception), code and the audit table. Nothing failed under the stricter check.

After these fixes: 281 passed, 1 skipped; routing and safety evals 42 passed; `ui_check.py` all checks passed
(156 screenshots, all viewed uncropped, including the full-height onboarding pages).

### The final review: items 1-10 against the spec, at 4802b00

A third agent that had not seen the work checked every item against the spec and the code. Verdicts: 1, 2, 3, 5, 7,
8, 9 and 10 pass; 4 and 6 partial. It measured every color token in both themes (all AA). Findings and what was done:

1. Changes could not be applied or discarded from Activity. **Fixed**: `GET /api/tasks/{id}` adds a `view` field
   (the chat card's data) and the task detail in Activity shows the same Review / Apply / Discard card. Flow in
   `ui_check.py`; test `test_task_detail_carries_the_card_view_for_activity`.
2. The example playbooks could never be turned on in the app. **Fixed**: Settings › Memory lists your playbooks with
   Turn on/off, Rename and Delete. Flow in `ui_check.py` turns an example on.
3. Playbooks were not reloaded when you switched space. **Fixed** (`setSpace` reloads them).
4. A playbook name could resolve to someone else's copy, so `/api/playbooks/standup` 404ed for most people in public
   mode. **Fixed**: the lookup filters by visibility and prefers your own; covered in
   `test_playbooks_crud_examples_and_isolation`.
5. On Windows, stopping child processes ran `taskkill` synchronously from the event loop, so several stops queued up.
   **Fixed**: `kill_tree` starts `taskkill` and moves on (`stop_tree`, used outside the loop, still waits). Tests:
   `test_kill_tree_on_windows_never_blocks_the_event_loop`, and
   `test_kill_switch_halts_running_commands_in_under_a_second`, which cancels four running shell commands and measures
   the halt (it runs on windows-latest in CI too).
   That measured test caught a real problem on windows-latest: starting `taskkill` without waiting and then killing
   the shell orphaned the grandchild, which kept the output pipe open, so the halt took 59 s. Now
   `procs.kill_tree_async` runs `taskkill /T /F` in a worker thread before the parent is killed: the event loop stays
   free, stops run side by side (`test_kill_tree_async_on_windows_runs_stops_side_by_side`), and the measured halt
   passes on windows-latest.
6. The server applied changes even when a done-when command had failed. **Fixed**: `POST /api/tasks/{id}/apply`
   answers 409 unless `{"force": true}` ("Apply anyway" sends it), and logs `applied_despite_failed_criteria`.
   `tandem apply` on the command line is unchanged: you are looking at the diff there yourself.
   Tests and the demo server now never fetch live market data (CI has network access, so the stale-bar refresh in
   item 8 pulled real prices into a test).
7. A `#chat/<id>` link you can't see retried forever. **Fixed**: a 404 starts a new chat with a note.
8. `/analyze` used stored bars however old. **Fixed**: it refreshes when the last bar is older than the latest
   finished session (`desk.stale`, `desk.last_session_day`; test `test_analysis_refreshes_bars_that_are_behind_the_last_close`).
9. Uninstall left `{app}` on the per-user PATH and ignored `TANDEM_HOME`. **Fixed** in `tandem.iss`: PATH is cleaned
   up; the data folder is `TANDEM_HOME` if set, and is only offered for deletion when it holds `tandem.db`.
   (Inno Setup compiles this on windows-latest in the release workflow; not compiled in the cloud session.)
10. Stale numbers in this file. **Fixed** below.

### Later review rounds (after 4802b00)

- Re-review of the fixes: CLI `tandem apply` now needs `--force` after a failed done-when command; playbook renames
  can't duplicate a name; reloads can't race; the harness kills its direct child if taskkill fails; the changes card
  updates itself after Apply/Discard (also in Activity); stale bars are refetched at most hourly.
- Real-Windows checks in the release build (`scripts/windows_integration.ps1`, run 46268805143 and later): managed
  llama.cpp installs (SHA-256 checked), serves a model, answers a completion and stops; start at login registers a
  Task Scheduler logon task for `Tandem.exe up`, running it starts Tandem, and it unregisters cleanly.
- Thread safety (found by the UI check and a review): the one SQLite connection is shared by the web thread pool and
  the daemon. Every statement and transaction now holds the connection's re-entrant lock (`db.Conn`, `db.tx`), so the
  audit hash chain stays intact under load and `lastrowid` is always right; name checks plus inserts for playbooks,
  spaces and a space's chat are one transaction. Test: `test_the_shared_connection_is_safe_across_threads`.
- At 658c9b1: 291 passed, 1 skipped; evals 42 passed; `ui_check.py` all checks passed (three clean runs in a row).
  AppImage rebuilt and smoke-tested on 658c9b1: 31,648,252 bytes, SHA-256
  `a929a51b634e9843311ddb4ccb26bd0bf32faaac47b0ff8dde9c24334c92be48` (SMOKE OK). Check the latest `release` run in Actions.
- The final review of the lock found two items, fixed in b4eedbd: another process (a `tandem` CLI command) holding the
  write lock no longer blocks other threads (SQLite's own busy wait is 50 ms; `Conn.execute` and `db.tx()` retry for up
  to 10 s with the connection lock released; test `test_another_process_holding_the_write_lock_never_stalls_other_threads`),
  and the app no longer waits after the last failed `/api/auth/me`.

### Final review against items 1-10 (at b4eedbd)

A last independent reviewer checked every goal item against the spec: all ten PASS (item 10 from the code and the
release runs; it could not run Windows itself). Its findings, fixed in c758fd4:

1. A COMMIT that failed (a deferred foreign key, a full disk) left the shared connection inside the transaction, so
   later writes silently joined it. **Fixed**: a failed COMMIT rolls back (`db._commit`); test
   `test_a_failed_commit_never_leaves_the_connection_inside_a_transaction`.
2. ROLLBACK after SQLite had already ended the transaction hid the real error. **Fixed**: ROLLBACK only when one is open.
3. Resume and Activity › Stop said they worked even when the call failed. **Fixed**: they say "Resume failed" /
   "Stop failed" instead.
4. Known limit, not fixed: a write on the daemon's event-loop thread still waits (up to 10 s) while *another process*
   holds the write lock, and the kill-file poll waits with it. CLI writes are short, so this is rare; moving the
   daemon's writes off the loop (`asyncio.to_thread`) would remove it.

## v0.3.1: the window on Bazzite

First run of the v0.3.0 window on a real Bazzite laptop: a dock icon but no window on Wayland, and X11 aborted with
"Could not initialize GLX". The OpenGL the bundled Qt finds doesn't match every system's drivers. **Fixed**: on Linux
the window draws in software by default (`QT_QUICK_BACKEND=software`, `QT_XCB_GL_INTEGRATION=none`, Chromium
`--disable-gpu`); confirmed working on that laptop. This only concerns the window: llama.cpp is a separate program
and still uses the GPU. `TANDEM_WINDOW_GPU=1` turns GPU drawing back on; Windows keeps GPU drawing.

Also from that test: an old v0.2.0 service was still holding port 7777, so the new window showed its errors, and
after it was stopped the window sat on an error page. **Fixed**: a page that fails to load retries every 2 s; a check
every 5 s restarts the service if it is gone and reloads once it answers (tested by killing the service under an
open window: it was back within 10 s); opening Tandem again also reloads a window that shows an error.

## v0.3.0: Tandem's own app window

Tandem now opens in a native window with a built-in Chromium engine (PySide6 / QtWebEngine), like Discord or Slack,
instead of a browser tab or a borrowed browser's app window. `src/tandem/system/window.py`; `tandem window [url]`.
- One window per data folder (a local socket): opening Tandem again brings it to the front.
- Links to other sites (and `target=_blank`) open in the default browser; Tandem's own pages stay in the window.
- Window size and position are kept (`app-window/window.ini`); storage (theme etc.) in `app-window/storage`.
- Ctrl+R / F5 reload, Ctrl+= / Ctrl+- / Ctrl+0 zoom, Ctrl+Q closes the window (the service keeps running).
- `desktop.open_window` uses it whenever the engine is present (always in the packaged app); from source it needs
  `uv pip install -e '.[desktop]'`, else the old browser app window. `TANDEM_BROWSER_WINDOW=1` forces the old way.
- On Windows the window runs from the windowed `Tandem.exe` (no console flash); from an AppImage through the
  AppImage file (same mount rule as the service).
- Size: the engine is about 200 MB uncompressed. The PyInstaller spec keeps only the 22 Qt libraries it needs (from
  ldd), English-only engine locale, no dev tools and no bundled GTK: AppImage 167 MB (was 31 MB).
- Checks: `tandem window URL --selftest` loads the page offscreen, checks the title, saves a screenshot; it runs in
  `scripts/smoke_test.sh` and `scripts/build_windows.ps1`. The Linux runner installs the usual desktop libraries
  (libegl1, libnss3, ...) for it. Tests in `tests/test_windows.py`.
- Not checked on a real desktop yet: Wayland vs X11 on Bazzite, the Chromium sandbox as a normal user (it is only
  turned off when running as root), HiDPI scaling.

## v0.2.1: the AppImage service lost its files

Found on a real Bazzite laptop with v0.2.0: double-clicking the AppImage opened "Internal Server Error". The launcher
started the background service from inside its own temporary mount (`/tmp/.mount_*`), and that mount is removed when
the launcher exits, so the service lost its files (`FileNotFoundError: .../static/onboarding.html`). The smoke test
missed it because it ran `up` in the foreground. **Fixed**: `desktop.daemon_argv` starts the service through the
AppImage file itself (`$APPIMAGE up`), which gets its own mount. `scripts/smoke_test.sh` now also opens Tandem the way a
double-click does (`TANDEM_NO_WINDOW=1 ... app`), waits for the launcher to exit, and then loads pages. Test:
`test_an_appimage_starts_its_service_through_the_appimage_file`. Windows is unaffected (no mount).

## Final verification (commit c758fd4, the code as shipped)

- A last independent reviewer checked goal items 1-10 against the spec on the final code (c758fd4): all ten PASS, no
  bugs against the spec; 293 passed, 1 skipped; evals 42 passed; every color token meets AA in both themes.

- c758fd4 itself was re-reviewed by an independent agent: no bugs (COMMIT/ROLLBACK handling correct in both branches,
  lock always released, busy retry unaffected). One small note left as is: after a failed Stop in Activity the
  button stays disabled until the row refreshes (sheets.js: capture `e.currentTarget` before the await).
- The Windows kill switch test (`test_kill_switch_halts_a_running_agent_in_under_a_second_without_sigusr1`, and
  `test_kill_switch_halts_running_commands_in_under_a_second`) runs on windows-latest in every release run's
  "Test suite first" step (pyproject `testpaths = ["tests", "evals"]`), so it passed on c758fd4 in run 46288485063.

- Tests: 293 passed, 1 skipped (baseline 227 passed, 1 skipped); routing and safety evals 42 passed.
- `scripts/ui_check.py` on c758fd4: all checks passed, 156 screenshots at 1440, 1024 and 390 px in dark and light, all
  viewed uncropped; no serious or critical axe issues, console errors, failed `/api` calls or overflow.
- `release` runs on the branch (Run workflow, so publish is skipped): 46272418760 (658c9b1) and 46287541194 (b4eedbd)
  green, each running the tests on both OSes, building and smoke-testing the Windows installer, the portable zip and
  the AppImage, and the real-Windows checks (managed llama.cpp, start at login); and 46288485063 on c758fd4, green.
- AppImage built and smoke-tested in the cloud session on c758fd4: `Tandem-0.2.0-x86_64.AppImage`, 31,648,248 bytes,
  SHA-256 `250c9f3196c9c0be86b0144522bd0a40befcb2e2fd49869bd7a77e7c4450102c` (selftest with sqlite-vec, `/api/status`,
  serves the app, stops cleanly).

## Windows: what CI checks, and what to check on a real Windows PC

CI (`.github/workflows/ci.yml`) runs the whole suite on windows-latest on every push, including the measured kill
switch test and the process-group test. `release.yml` builds the installer and portable zip on windows-latest and
smoke-tests the frozen `tandem.com` (selftest with sqlite-vec, `/api/status`, the app page, kill switch seen by the
daemon, `tandem stop`). Still to check by hand on a Windows 10/11 PC:

1. Run `Tandem-<version>-windows-x64-setup.exe` as a normal user (no admin prompt). Tick "Start Tandem when I sign
   in". Tandem appears in the Start menu with its icon; it opens in an Edge app window.
2. Onboarding detects the GPU (NVIDIA via nvidia-smi) and RAM; Models › Get and use downloads the Windows llama.cpp
   zip (CUDA for NVIDIA, Vulkan for AMD/Intel) and a model, starts it, and the probe passes. Note: the asset names
   for the pinned tag are in `catalog.yaml` (`llamacpp.windows` can override them) and were not checked against a
   real release from the cloud.
3. Send a task, then press Stop all agents while it runs: the reply says halted within a second. `tandem kill` in a
   terminal (it resolves to `tandem.com`) does the same.
4. Task Manager: stopping a model (Settings › Models › Stop) leaves no `llama-server.exe` behind.
5. Sign out and in: Tandem starts by itself (Task Scheduler task "Tandem", or the Run key if scheduling was denied).
   `tandem service status` says which.
6. A Dev task on a git folder with a `` `python -m pytest -q` `` done-when line: the command runs (quotes intact).
7. Uninstall from Settings › Apps: it asks whether to delete `%APPDATA%\Tandem` and keeps it when you say No.
8. The portable zip: unzip, run `Tandem.exe`; `tandem.com doctor` in that folder.

## Decisions (from the user)
- **Reference:** Linger (github.com/simplexai-labs/linger) and LifeOS (github.com/danielmiessler/LifeOS): ideas
  only. No code, branding, look, wording or colors from Linger; none of LifeOS's invented terms in the UI. Both are
  credited in DESIGN.md as inspirations.
- **UI:** the user's latest request for a Grok-style dark agent bot supersedes the earlier collaboration workspace.
  Keep Tandem's own branding and capabilities, center the conversation, and show real agent execution rather than
  simulated activity.
- **Downloads:** Windows installer + portable Tandem.exe; Linux x86_64 AppImage (Bazzite and Ubuntu 22.04+).
- **Alerts:** Discord DM (bot), Telegram bot, phone push via ntfy. DM when the system or a task has a problem, an
  approval is waiting, or Claude is needed.
- **Autonomy:** runs on its own for reads, fixes, tests, drafts and branches. Asks for a yes before sending
  email/messages, pushing to main, deleting, spending money or trading.
- **Claude usage:** as low as possible, only after the user says yes for that task.
- **Local model:** Qwen3.6-35B-A3B on an RTX 5060 laptop (8 GB VRAM) + 30 GB RAM, Tandem-managed llama.cpp.
- **Accounts:** GitHub, Google (Gmail/Drive/Calendar/Classroom), Linear team KAO, Notion, Composio.
- **Stocks:** watchlist, price/news alerts, built-in paper trading only, Martin Luk / Ariel Hernandez styles as a
  fixed rule reading of third-party summaries, labeled as such. Not investment advice.
- **Spaces + agents**, **public multi-user mode**, **ship in working, tested slices**: unchanged.

## Gotchas
- Cloud sessions can't reach the user's local model, llama.cpp or files; write code + tests there, test on the laptop.
- Never store secrets in tandem.yaml: only env var names.
- `owner_id` NULL means the local user or the system.
- In the app's JS, capture `e.currentTarget` before any `await`. Use `fill(el, ...)` (core.js), not
  `replaceChildren`, when a child can be null: replaceChildren prints "null".
- CSS class names are global: `.route` is onboarding's step strip, `.routeline` is the chat's route line; `.plain`
  vs `.plainlist`; `.plus` (diff counts) vs `.plusbtn`; `.space` is gone (use `.spaceblock`).
- A held task that gets "Use Claude" restarts at rung 1 (local) before Claude; that is the existing ladder.
- Windows: `os.kill(pid, 0)` terminates a process; use `system/procs.pid_alive`. Patch `procs.WINDOWS` or
  `config._on_windows` in tests, never `os.name` (pathlib breaks).
- appimagetool needs `desktop-file-validate` (desktop-file-utils).

## Files that matter
- `src/tandem/web/static/`: `app.html`, `app.css`, `core.js` (helpers, Markdown, diffs), `overlay.js` (sheet,
  popover), `cards.js` (inline cards, chart, Today), `sheets.js` (Activity, Settings), `app.js` (top bar, chat,
  composer, slash commands, palette, routing, SSE)
- `src/tandem/threads.py`, `today.py`, `criteria.py`, `capture.py`, `playbooks.py`, `profile.py`,
  `stocks/analysis.py`: the new backend; `web/app.py` routes
- `src/tandem/system/procs.py` (processes, locks, Windows memory), `resources.py` (bundled files), `service.py`,
  `desktop.py`, `llamacpp.py`, `killswitch.py`, `daemon.py`
- `packaging/`, `scripts/build_appimage.sh`, `scripts/smoke_test.sh`, `scripts/build_windows.ps1`,
  `scripts/ui_check.py`, `scripts/demo_server.py`, `.github/workflows/`
