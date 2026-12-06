# Handoff: Tandem A* pass (branch `claude/astar`)

Older handoff notes (v0.2 to v1.0.5, decisions from the user, gotchas, file map) are in
[docs/HANDOFF_HISTORY.md](docs/HANDOFF_HISTORY.md). They still hold.

## Branches (checked 2026-12-05 against `main` at 9d7abab, v1.0.5)

Nothing was deleted.

| Branch | State | Notes |
| --- | --- | --- |
| `autonomy` | merged | in main |
| `claude-code-hardened` | superseded | same content landed as dfc5447 (#13) |
| `claude/minimal-ui` | landed | Flatpak 25.08 commit cherry-picked as dcb6bb1 on `claude/astar` |
| `claude/vibrant-bohr-6g3vc0` | superseded | older UI direction, replaced by the Grok-style chat UI; don't land |
| `feat/onboarding-context-updates` | partly useful | its AppImage self-updater draft (`system/updater.py`) informed the new updater (URL allow-list, size cap, staging, smoke run); its onboarding/context changes were not landed |
| `feature/claude-code-backend` | merged | |
| `fix/claude-code-retry` | merged | |
| `fix/flatpak-hardware-detection` | merged | |
| `fix/stale-daemon-pid-v1.0.0` | merged | |
| `copilot/fix-build-windows-job` | merged | |
| `copilot/grok-style-agent-chat` | merged | |

## Where things stand

Commits on `claude/astar`, each with tests passing:

1. dcb6bb1 Flatpak runtime 25.08 (24.08 is end of life).
2. bf6c654 **Critical:** a podman sandbox could write the sandbox's `.git/hooks` or `core.fsmonitor`, then Tandem's
   own `git` on the host would run it. The sandbox's git dir now lives outside the mounted folder.
3. 9089987 Hidden window debug flags for real-desktop tests (`TANDEM_WINDOW_DEBUG`, `TANDEM_WINDOW_WORKSPACE`).
4. 0753056 **High:** local reads needed no token, so a container on `--network=host` (or any local process) could
   read the page, get the token and approve its own requests. Reads now need the token header or an HttpOnly
   SameSite=Strict cookie set by a one-time 2-minute `/open?code=` link.
5. 22e6423 The service answers before a managed model finishes loading; `tandem stop` finds an `up --port` service;
   a stale pid that now belongs to something else is never killed.
6. 2e677ae A broken `tandem.yaml`, a corrupt database or a database from a newer version now gives a plain message
   (CLI exit 2, a 503 page in the app) instead of a traceback; the daemon loop survives one failing pass.
7. cb310fd Chat updates only the cards that changed (was a full rebuild every 2 s); screen readers aren't flooded;
   failed actions say they failed.
8. 4bf150f Audit log names the real person in public mode; URL fetch blocks every non-global address (CGNAT,
   IPv4-mapped loopback, metadata); llama.cpp and model downloads refuse a missing or mismatched checksum.
9. 250e4ce **Signed auto-update** (section below). Also fixed idea cards rendering in the avatar column.
10. ebed022 "Show earlier messages" for long chats (history stopped at 80); plain local-model errors with a next
    step; onboarding says when it can't save or load; popovers `aria-modal`.
11. 2c227f6 docs/AUDIT.md.
12. ecba25c **Tray icon** (status, approvals waiting, Stop all agents, Quit) and **desktop notifications** for new
    approvals and finished / failed / held tasks, silent in quiet hours. Closing the window keeps Tandem in the
    tray. Fixed: Quit inside the window stopped the service and the window's health check restarted it.
13. b82bc54 Onboarding wordmark wrapped at the window's 380 px minimum (found at 2× scale).
14. 7c4d4ee Agent diffs carried `__pycache__/*.pyc` after the agent ran tests (found on a real Dev task).
15. e348d1d An available update showed only inside the newest chat, not on the new-chat screen the app opens on.
16. b6c1dc0 After an update the open window restarts into the new build (it kept the old code and page).
17. 0f389a8 A refused download (bad checksum) was re-downloaded every minute; now it waits for the next check.
18. af2e98b Flatpak updates never switched: the finisher lost `TANDEM_HOME`, waited on a pid from another sandbox,
    and the window restarted the old build inside its own sandbox.
19. d2420d4 The keep-awake inhibitor outlived Tandem: `systemd-inhibit … sleep infinity` stayed after a crash,
    update or kill, blocking sleep for good (25 orphans found on this desktop, up to 6 h old). It now runs
    `tail --pid=<tandem>` (`caffeinate -w` on macOS) and ends with Tandem.
20. 8f3ee8a **Health and backups** in Settings: health checks with fix buttons, backup / restore, "Report a
    problem" zip without secrets, "Export this chat" as Markdown; `tandem doctor` / `backup` / `restore` / `report`.
21. Fixes from the first independent review (below): restore staging, non-Latin chat export, "Update now" hold,
    read-only / cross-filesystem AppImage swap, updates off never downloads, stable/beta channel, Windows CI.
22. Fixes from the second review: skipped version + Update now, beta tags and pre-release flag, install_failed.

Full audit with every finding and its status: [docs/AUDIT.md](docs/AUDIT.md).

Tests: **333 passed, 1 skipped** at the start → **383 passed, 1 skipped** now. `scripts/ui_check.py`: all checks
passed (165 screenshots) (all widths and themes; screenshots looked at).

## Auto-update

How it works: README › Updates. Code: `src/tandem/system/updater.py`, `scripts/sign_release.py`,
`scripts/fake_release_server.py`, `tests/test_updater.py`, the `publish` job in `.github/workflows/release.yml`.

Decisions:
- **One signed manifest** (`latest.json` + `latest.json.sig`, Ed25519 via `cryptography`) rather than minisign:
  no new dependency, and the manifest carries each file's size and SHA-256, so one signature covers everything.
  Each file also gets a `.sig` for people who verify by hand.
- **No zsync / AppImageUpdate delta info.** The AppImage is ~150 MB and updates are rare; zsync needs
  `appimageupdatetool` or its library in the AppImage and a second signing path. Not worth it now.
- **Health check:** the finisher (`tandem update --finish`, run by the new build) waits up to 120 s for
  `/api/status` to report the new version; otherwise it stops the service, restores the previous build and the
  database backup, restarts, and leaves a "went back to" card in the chat. The failed version is skipped
  until you choose it again.
- **Migrations are tried first (AppImage only):** before anything is replaced the new AppImage runs
  `selftest --db <copy of your db>`, so a migration error leaves the running version untouched. Flatpak and Windows
  installers can't be run beside the old version, so they rely on the health check and rollback after the restart.
- **Beta releases:** tag `vX.Y.Z-beta.N` (or `-rc.N`) with `X.Y.ZbN` / `X.Y.ZrcN` in pyproject.toml; the release
  workflow marks tags with a `-` as pre-releases, so only the beta channel sees them.
- **Idle:** auto mode installs after 10 minutes with no running task and no pending approval. "Update now" cancels
  running agents (they're requeued after the restart) and holds new ones. It does not wait for pending approvals:
  it is your explicit override (the brief: "or let me pick Update now"), and approvals survive the restart. If the
  update can't happen after all (download failed, no longer installable), the hold is released on the next pass.
- **Channel:** `updates.channel: stable | beta`. Stable reads `releases/latest/download/latest.json`; beta reads the
  releases list (with its own ETag) and takes the newest non-draft release that has a `latest.json`.
- **AppImage swap** copies the new build to `<AppImage>.new` beside the old one in the prepare step, so the swap is
  a same-folder rename; a read-only folder or other write failure stops there with "download it yourself".
- **`TANDEM_UPDATE_KEY` / `TANDEM_UPDATE_URL` stay honoured in packaged builds** (the review suggested source-only).
  The real-desktop AppImage and Flatpak update tests depend on them, and anything that can set the service's
  environment can already replace its PATH or the binary, so they add no new trust.
- **Audit log** gets `update_available`, `update_rejected`, `update_downloaded`, `update_started`,
  `update_applied`, `update_failed`, `update_rolled_back`, `update_scheduled`. It is written with a plain
  sqlite connection so a rolled-back database is never migrated forward again by the audit write.

Still to do for auto-update:
- Flatpak repository (OSTree on GitHub Pages + `.flatpakref`, GPG signed) so `flatpak update` and Discover /
  GNOME Software update it. Today the Flatpak installs the verified bundle itself via `flatpak-spawn --host`.
- Real-desktop run of the AppImage and Flatpak update paths against the fake release server (section 5 below).

## A* checklist

- [x] Every test and eval passes on Linux and Windows CI, with tests for everything added or fixed
      (383 passed / 1 skipped locally; CI run 47598803002 green on ubuntu and windows)
- [ ] No crash, traceback or blank screen a normal user can reach (first run, offline, no GPU, no model, corrupt
      or old database): config/DB done; first-run offline / no GPU still to walk through by hand
- [x] Every error says what happened and what to do next (model server, config, database, onboarding, updates)
- [x] Startup to usable window under 3 s on this desktop: 0.9–1.7 s (before and after)
- [x] Kill switch, approvals, sandbox, "never real money": untouched or stronger (sandbox git dir, token-locked reads)
- [x] `scripts/ui_check.py` passes at every width and theme, screenshots looked at
- [x] README and docs match the app (both reviewers' doc mismatches fixed: migration trial AppImage-only,
      Update now overrides approvals, beta channel documented)

## Real-desktop testing (section 5)

Rules: only on workspace 2 (the user works on workspace 1). Test data in `~/tandem-test-home`, port 7790. The
user's own Tandem (port 7777) and llama-server (port 8080) are left alone.

Session: GNOME on Wayland. Getting a window onto workspace 2: `QT_QPA_PLATFORM=xcb TANDEM_WINDOW_WORKSPACE=1`
(the window sets `_NET_WM_DESKTOP` before it maps; moving it after it opens doesn't work on Wayland).

Results (2026-12-05):

| Flow | Result |
| --- | --- |
| AppImage build | Built in a podman `ubuntu:22.04` container (glibc 2.35, as CI): `Tandem-1.0.5-x86_64.AppImage`, 174 MB. The script's last smoke step needs host `python3`, which the bare container lacks; CI has it. |
| AppImage first run from nothing | Launcher returned in 1.46 s, onboarding loaded 2.27 s after launch, on workspace 2. Hardware read correctly (Ryzen 5 9600X, RX 6800 XT 16 GB, podman sandbox). It adds itself to the app menu: that overwrote the real `~/.local/share/applications/tandem.desktop`; restored to the user's `~/Downloads/Tandem-1.0.2-x86_64.AppImage` entry with that AppImage's own `app --install`. |
| Window: opens, reopen, close, Quit | Opens as a real window (not only a dock icon), 0.5–1.5 s. Closing it leaves the service and the tray running; `tandem app` brings the same window back on workspace 2; tray Quit stops window and service. |
| Service killed under the window | Window recovers in ~9 s and stays signed in. |
| X11 vs Wayland | Tested under XWayland (`QT_QPA_PLATFORM=xcb`), which is what lets a script place it on workspace 2. Not tested native Wayland: a double-click opens it on the current workspace, and the user asked for workspace 2 only; no ydotool. |
| Chromium sandbox | On, as a normal user: the renderer runs in its own user namespace with a seccomp filter; no `--no-sandbox`. |
| HiDPI | The monitor is 1920×1080 at scale 1. Emulated 2× (`QT_SCALE_FACTOR=2`): crisp text, `dpr 2.0`; found the onboarding wordmark wrapping at 380 px (fixed b82bc54). |
| Tray and notifications (GNOME + AppIndicator) | Tray item registers with GNOME's StatusNotifierWatcher; tooltip "Tandem: idle"; menu Idle / N need your OK / Open / Stop all agents / Quit. A new approval produced one "Tandem needs your OK" notification, a held task "Task needs Claude". Tray Stop all agents engaged the kill switch in 18 ms. |
| Kill switch during a running task | 9–12 ms from the request until no task runs (2–3 ms server side), 3 runs, with the task mid model call. |
| Real model, Dev task | Used the user's running llama-server (qwen3.6-35B-A3B, 32k ctx) as a client: it already holds ~13 GB of 16 GB VRAM, so a second Tandem-managed llama.cpp would not fit and stopping the user's server was out of bounds. Passing "done when": done in 12 s, clean diff. Impossible "done when" (`test 1 = 2`): fails plainly after the local attempts. GPU busy up to 99% (sysfs `gpu_busy_percent`; no radeontop/amdgpu_top on the host). VRAM peaked at 16,360 of 16,368 MiB: at 32k context this model sits at the edge of the card. Found and fixed: diffs included `__pycache__/*.pyc` (7c4d4ee). The model twice satisfied a contradictory check by gaming it (counter, special case): a "done when" proves only what it checks. |
| Migration on a copy of `~/.tandem` | Copy without models (56 MB), DB via SQLite backup API, kill switch engaged and managed model off in the copy. New version opened it: 3 chats / 13 messages, 4 spaces, 17 tasks, 19 memories all there; schema v10 (no migration on this branch); audit chain verified intact. Copy left at `~/tandem-test-copy`. |

| Flatpak build and install | Built with `scripts/build_flatpak.sh` (org.flatpak.Builder, runtime 25.08), installed `--user`, its smoke test passed (selftest, service, window inside the sandbox, host git). Its tray item registers after adding `--talk-name=org.kde.StatusNotifierWatcher`. |
| Real auto-update, AppImage | Fake GitHub release server on 127.0.0.1:7795, releases signed with the real key. 1.0.5 → 1.0.6 in 44 s (download, DB backup, selftest on a copy, swap, restart, health check); chats kept; `Tandem.AppImage.previous` kept. 1.0.6 → 1.0.7 → 1.0.8: the window restarted itself into the new build and showed "Tandem updated to 1.0.8". |
| Tampered release | One byte changed in the 1.0.9 AppImage: refused, "the download doesn't match the release's checksum; deleted it", 1.0.8 kept running. Found it was re-downloaded every minute (fixed 0f389a8). |
| Failed health check → rollback | An honest, signed 1.0.9 whose service can't start: installed, didn't come up within 120 s, rolled back to 1.0.8 by itself (206 s in all), data intact, audit chain verified, 1.0.9 marked skipped, the window said "Tandem went back to 1.0.8 because version 1.0.9 didn't start properly." |
| Real auto-update, Flatpak | First try 1.0.6 → 1.0.7 installed the new commit but kept running 1.0.6 with no error (three causes, fixed af2e98b; it created one empty folder `~/.tandem/updates` in the real data folder, removed). Retest with af2e98b builds: 1.0.10 → 1.0.11 in ~20 s, health check passed, "Tandem updated to 1.0.11" card shown, `can_rollback` true. The window didn't reopen by itself in this run only because the test forced `QT_QPA_PLATFORM=xcb` while the Flatpak has just `fallback-x11` (a harness artifact; `flatpak override --user --socket=x11` for the test). |
| 30-minute soak | Service, window on workspace 2, scheduled task every 3 min on the real model: 11 tasks done, 0 failed, service RSS 107→109 MB, window ~300 MB flat, renderer 255→263 MB, file handles flat (13–16 / 98–100), `/api/status` 5–7 ms throughout, no errors in the log. |

| Health and backups, by hand | On the 7790 test service: checks showed the RX 6800 XT (16 GB), 564 GB free, podman, model answering. Back up now → 168 KB zip, downloaded through the page. Make a report → zip downloaded. Restore → the service exited, the next start put the backup in place before opening the database (`restore_done` logged, audit chain ok, old data in `before-restore-*`). No page errors. |

**Cleanup done:** test Flatpak uninstalled (and its `tandem-origin` remote and override), test AppImages and
bundles deleted, every test service, window and the fake release server stopped (by PID; your Tandem on 7777 and
llama-server on 8080 untouched), and the app-menu entry put back to your `~/Downloads/Tandem-1.0.2-x86_64.AppImage`.
Left for you to look at: `~/tandem-test-home` (test data folders: `fp` Flatpak, `upd` AppImage update, backups,
reports, `before-restore-*`, window screenshots in `fpshots`), `~/tandem-test-copy` (the migration copy) and
`~/tandem-test-build` (6.3 GB of build trees; safe to delete).

## Section 4: built and skipped

- Built: tray + notifications (12), health panel, backup / restore, chat export, report a problem (20), long-chat
  "Show earlier messages" (10).
- Skipped **global quick-capture hotkey**: GNOME on Wayland gives apps no reliable global-shortcut API (the portal
  isn't implemented there), so it would work only on KDE or X11. The tray and Ctrl+Shift+O cover most of it.
- Skipped **model management**: it already exists (Settings › Models shows installed models, VRAM/RAM use and
  hardware-based recommendations).
- **M8** stays open: `configured` means "a local model is chosen", so skipping step 2 would loop back to
  onboarding. A Claude-only setup path is a design change; `tandem init` covers it today.

## Ask the user

- Add the GitHub Actions secret **`TANDEM_UPDATE_SIGNING_KEY`** (repo Settings › Secrets and variables › Actions).
  Its value is the one line in `~/.local/share/tandem-release/update-signing.key` on the Bazzite desktop (mode
  0600, never committed). Without it the release job fails on purpose. Keep a copy of that file somewhere safe:
  if it is lost, installed copies can't verify new releases.
- 25 orphaned keep-awake processes from older builds are still running on this desktop (`systemd-inhibit … --who=Tandem
  … sleep infinity`). They can't be told apart from your own Tandem's, so they were left alone. Once your Tandem
  runs this branch: `pkill -f "systemd-inhibit.*Tandem is working"`.
- Merging `claude/astar`, tagging the release, and anything for the Flatpak repository (GitHub Pages, GPG key).

## Independent review (section 6)

Round 1 (fresh Opus reviewer, read-only, HEAD 9adc46f): **not A*.** Checklist 1 FAIL (Windows CI: 4 failures),
2 PARTIAL, 3 PASS, 4 PARTIAL (not timed by the reviewer), 5 PARTIAL, 6 FAIL, 7 PARTIAL; update a PASS, b PASS,
c PARTIAL, d PARTIAL, e PARTIAL, f PARTIAL (no channel), g PASS, h PASS, i PASS (Linux). Fixed in commit 21:

| Finding | Fix |
| --- | --- |
| Windows restore could install a damaged DB (connection left open, stage not removed) | `closing()`; `finish_restore` re-checks integrity and drops a bad stage |
| Chat export 500 on non-Latin titles | ASCII `filename` + `filename*=UTF-8''` |
| "Update now" could hold tasks forever | hold released when the update can't proceed |
| AppImage swap across filesystems / read-only folder retried forever | staged beside the target; failure stops retries until the next check |
| No stable/beta channel | `updates.channel`, Settings select |
| Windows CI ran shell-script fake AppImages | those 3 tests skip on Windows |
| README claimed Flatpak/Windows try migrations first; "never while an approval is waiting" | README corrected (AppImage only; Update now overrides) |
| ui_check lacked Health and backups, Export | flow 13c |
| Problem report didn't scrub strings in lists; mode off still downloaded | both fixed, with tests |
| `TANDEM_UPDATE_KEY` override in packaged builds | kept, reason under Auto-update |

Round 2 (second fresh Opus reviewer on commit 21; Windows CI run 47598803002 green on both jobs): items 1, 2, 4,
6, 7, 8 PASS; 3 and 5 PARTIAL; signed manifest, task-running guard, backup/rollback, ETag/audit/offline PASS;
deliberate decisions judged reasonable. Fixed in commit 22:

| Finding | Fix |
| --- | --- |
| MAJOR: `tandem update` on a skipped version held tasks forever | Update now / Tonight clear the skip; hold also released when the version is skipped |
| MAJOR: beta channel had nothing to pick up; `-beta.N` tags rejected as "not a version" | workflow marks `-` tags as pre-releases; `version_key` orders a/b/rc below the final, tag and PEP 440 spellings equal |
| HANDOFF claimed migration trial for every package | qualified: AppImage only |
| A failed install hid "Update now" until the next check | separate `install_failed` flag; the button stays |
| Partial `<AppImage>.new` left on a failed copy | removed |
| Damaged staged restore discarded silently | message on stderr (service log), `tandem restore` exits 1 |
| Beta list with no manifest logged `update_rejected` each check | plain error, no rejection |

Not fixed: `migration-check.db` stays in `~/.tandem/updates` if preparing fails after the self-test (overwritten on
the next try; harmless).

## Next

1. Owner steps under "Ask user" (secret, merge, tag, Flatpak repo).
