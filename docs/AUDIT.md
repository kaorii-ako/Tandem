# Tandem audit (v1.0.5 → `claude/astar`), 2026-12-05

Ranked by how much each one hurts a real user. File and line references point at v1.0.5 (`main` at 9d7abab)
unless the status says otherwise. Method: read the code against THREAT_MODEL.md and docs/ARCHITECTURE.md, ran
the test suite and `scripts/ui_check.py`, and used the app on the Bazzite desktop (GNOME, Wayland, RX 6800 XT).

## Critical

| # | Finding | Where | Status |
| --- | --- | --- | --- |
| C1 | A podman sandbox could write the sandbox's `.git/hooks/*` or set `core.fsmonitor` in `.git/config`. Tandem then ran `git diff` / `git add` on the host in that folder, so code from inside the container ran on the host as you. Breaks THREAT_MODEL's "the container is the boundary". | `src/tandem/sandbox.py` (git calls on the sandbox folder) | Fixed bf6c654: the git dir lives outside the mount (`--separate-git-dir`), git runs with `GIT_DIR`/`GIT_WORK_TREE`; test for worktree, copy and empty sandboxes |

## High

| # | Finding | Where | Status |
| --- | --- | --- | --- |
| H1 | Local reads (`GET /api/*`, the app page) needed no token; the page embedded the token. Any local process, or a container on `--network=host`, could read it and approve its own requests. | `src/tandem/web/app.py` auth middleware | Fixed 0753056: token header or HttpOnly SameSite=Strict cookie from a one-time 2-minute `/open?code=` link |
| H2 | No way to update: users stay on old builds with known bugs. | (missing) | Fixed 250e4ce: signed auto-update with rollback |
| H3 | `tandem up` with a managed model blocked serving until llama.cpp finished loading (tens of seconds on a 35B model); the window showed "not responding". | `src/tandem/cli.py` `cmd_up` | Fixed 22e6423 |
| H4 | `tandem stop` ignored a service started with `up --port`, and a stale `daemon.pid` reused by another program could be killed. | `src/tandem/cli.py`, `src/tandem/system/procs.py` | Fixed 22e6423 (`home/daemon.port`, `procs.pid_runs` checks `/proc/<pid>/cmdline`) |
| H5 | A typo in `tandem.yaml`, a corrupt `tandem.db` or a database from a newer Tandem gave a Python traceback (CLI) or a blank 500 (app). | `src/tandem/config.py` `load`, `src/tandem/db.py` `connect` | Fixed 2e677ae: plain message, CLI exit 2, 503 page; newer DB refused instead of half-migrated |
| H6 | One exception in the daemon loop ended the loop: scheduled agents and the proactive loop stopped silently. | `src/tandem/daemon.py` run loop | Fixed 2e677ae: the pass is logged (`daemon_error`) and the loop continues |
| H7 | Chat history silently stopped at the newest 80 messages; older ones could not be reached. | `src/tandem/web/app.py:971`, `src/tandem/web/static/app.js:327` | Fixed ebed022: "Show earlier messages" |
| H8 | Local model server errors reached the user raw: `error: InternalServerError('Error code: 500 - {...}')`, and failed the task instead of moving up the ladder. This is what the 32k-context out-of-memory crash looked like. | `src/tandem/models/local.py:66-71` | Fixed ebed022 |

## Medium

| # | Finding | Where | Status |
| --- | --- | --- | --- |
| M1 | The chat rebuilt every message every 2 s poll: lost text selection, reset `<details>`, re-announced everything to screen readers, slow on long chats. | `src/tandem/web/static/app.js` `renderChat` | Fixed cb310fd: keyed `reconcile`, only changed cards rebuild; `#convo` aria-live off with one-time status announcements |
| M2 | Failed actions claimed success (cancel, profile save), and unhandled promise rejections failed silently. | `app.js`, `sheets.js` | Fixed cb310fd |
| M3 | In public mode every action was logged as `human:ui`, not the signed-in person. | `src/tandem/web/app.py` (39 call sites) | Fixed 4bf150f (`actor()`) |
| M4 | URL fetch allowed CGNAT (100.64/10), IPv4-mapped loopback (`::ffff:127.0.0.1`) and some link-local addresses. DNS rebinding is still possible (noted in the code). | `src/tandem/tools/builtin.py` `_check_url` | Fixed 4bf150f (`not ip.is_global`) |
| M5 | llama.cpp install accepted a live digest that differed from the pinned one; model downloads went ahead without a published SHA-256. | `src/tandem/system/llamacpp.py` | Fixed 4bf150f: refused |
| M6 | Onboarding hid Back after a failed save; a failed settings load silently started from defaults. | `src/tandem/web/static/onboarding.js:717, :750` | Fixed ebed022 |
| M7 | Idea (proposal) cards rendered inside the 30 px avatar column: one letter per line. | `src/tandem/web/static/app.js` `renderChat` | Fixed 250e4ce |
| M8 | Onboarding step 2 can't be passed without a working local model, so a machine with no GPU or no model can't finish setup in the app (the CLI `tandem init` can). | `onboarding.js:141` | Open: deliberate in v1.0 (agents need a model); revisit with a "Claude only" path |

## Low

| # | Finding | Where | Status |
| --- | --- | --- | --- |
| L1 | Popovers trap focus but didn't say `aria-modal`. | `src/tandem/web/static/overlay.js:37` | Fixed ebed022 |
| L2 | Touch targets under 44 px on coarse pointers. | `src/tandem/web/static/app.css` | Fixed cb310fd |
| L3 | `core.js` showed `undefined` when a failed request had no detail. | `src/tandem/web/static/core.js` | Fixed cb310fd |
| L4 | Command palette kept `aria-activedescendant` pointing at a removed option. | `app.js` palette | Fixed cb310fd |
| L5 | `tandem.yaml` was written in place: a crash mid-write left a truncated file. | `src/tandem/config.py` `save` | Fixed 2e677ae (atomic replace) |
| L6 | Onboarding header broke the wordmark into "Tande / m" at the window's minimum width (380 px), found at 2× scale on the desktop. `ui_check.py` tested 390 px, not the real minimum. | `src/tandem/web/static/app.css:838` | Fixed: no wrap; `ui_check.py` now tests 380 px and checks the wordmark is one line |
| L7 | Two installs with different data folders (say the AppImage and the Flatpak) on the same port: the second one's window treats the first one's service as its own (`desktop.up` accepts 401) and opens it. | `src/tandem/system/desktop.py:71` | Open: rare; the fix is a per-install identity in `/api/onboarding/state` |
| L8 | Choosing Quit in the app window stopped the service, then the window's 5 s health check started it again. | `src/tandem/system/window.py` health check | Fixed ecba25c: the window quits with the service |

## Measured

| | v1.0.5 | `claude/astar` |
| --- | --- | --- |
| Tests (pytest incl. evals) | 333 passed, 1 skipped | 363 passed, 1 skipped |
| Service ready | 0.6 s | 0.6 s |
| Cold start to loaded window | 0.9–1.7 s | 0.9–1.7 s |
| Memory: service / window process / renderer | ~104 / ~294 / ~120 MB | same |
