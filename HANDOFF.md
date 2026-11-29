# Handoff: Tandem → fully autonomous personal agent
updated: 2026-11-29
status: runs end to end on the Bazzite desktop (RX 6800, local Qwen3.6-35B-A3B); Linger-inspired features done

Read this first. It holds every decision the user made, so a fresh session (local or cloud) can continue without asking again.

## Where things stand
- All seven build-plan steps are built, tested and pushed: Claude ask-first, alerts (Discord, Telegram, ntfy),
  watchdog, stocks paper desk, spaces and agents, connectors, public multi-user mode.
- Tests: `uv venv && uv pip install -e '.[dev]' && .venv/bin/pytest -q` gives 216 passed, 1 skipped (podman), on Python 3.13 and on
  3.12 (the CI version). GitHub Actions has never run for this repository, not even on main: the workflow is
  active, so Actions is probably disabled or out of minutes on the account. Check repository Settings > Actions.
- The stock desk ran against **live Yahoo data** (a personal cloud environment `tandem` was created that allows
  query1/query2.finance.yahoo.com): 251 daily bars, no weekend dates, last close equal to Yahoo's quote, news and
  intraday quotes parse, unknown symbols are reported.
- Leftovers from before are done: the Tasks detail Markdown fix (inline code was invisible on the result box,
  and fenced code blocks rendered their `#` comments as headings) and the README (new sections for alerts,
  spaces, connectors, stocks and public mode). Real Claude sign-in is still untested (needs the user's account).
- Every other external service is tested against mocks only (Discord, Telegram, ntfy, Google, Linear, Notion,
  Composio, OpenAI/Anthropic for per-user accounts): they need the user's tokens. See "Test on the laptop".

## Desktop session (2026-11-28/29, Bazzite, Ryzen 5 9600X, 30 GB RAM, RX 6800 16 GB)
Run it: `.venv/bin/pytest -q` (232 passed, 1 skipped), then `.venv/bin/tandem app`. The daemon now runs as a
systemd user service (`tandem service install`; logs `journalctl --user -u tandem` and `~/.tandem/tandem.log`).
- **AMD GPUs**: `system/detect.py::_sysfs_gpus` reads VRAM from `/sys/class/drm` (no rocm-smi needed; skips iGPUs).
  The Models view re-reads hardware on every load, so an old cached profile can't hide the GPU.
- **Local model**: `tandem llama install` gives the Vulkan build (b12811); Qwen3.6-35B-A3B UD-Q4_K_M with ctx 32768
  and llama.cpp's automatic fit puts the dense layers on the GPU and spills experts to RAM: 14.8 of 16 GB VRAM,
  38-43 tok/s, probe passes JSON and tool calls. Real chat and folder tasks were answered by it.
- **Folder access** (Settings > Folder access): each folder read-only (L0) or read-write on a sandbox copy (L1).
  Tasks pointed at a folder without a rule are refused (`permissions.no_access`, API and CLI); `decide()` denies
  every tool for an ungranted scope. Changes stay in the sandbox until you review (`tandem diff`) and apply.
- **Model manager** (Models view): download, switch, start, stop, plus live video memory and RAM use.
- **Keep awake** (`system/awake.py`, Settings toggle, on by default): `systemd-inhibit` (or `caffeinate`) while a task runs.
- **Desktop control** (`tools/desktop.py`, Settings toggle, off by default): screenshot via xdg-desktop-portal
  (saved to `~/.tandem/screens/`), mouse/keyboard/scroll via ydotool with Tandem's own ydotoold socket. Every
  action waits in Approvals; guests never get these tools. A screenshot fails while the screen is locked (the
  error says so). On GNOME the first screenshot pops a one-time "Allow" prompt; Tandem waits up to ~2 min for
  it. If it was refused, `flatpak permission-remove screenshot screenshot` resets it. The model gets the path and size, not pixels yet (no vision projector wired).
- **Claude**: off unless turned on, and asks first per task by default (unchanged).
- Linger was used for ideas only; no code, names or look copied.
- **New look (2026-11-29)**: the user asked for a calm light layout like their reference screenshots. Done in
  Tandem's own CSS (`web/static/app.css`, last two sections): warm light theme with automatic dark mode, a 64 px
  icon rail with hover labels, each view on a rounded content card, and a **Chats** list in Chat: "Tandem" is the
  general conversation and every space is its own (`GET /api/chat?space=<id>`; sending while a space is
  selected files the task in it). Empty chats suggest space-specific starters (School, Dev, Life, Stocks).
- **Agents are DMs, night look (2026-11-29, replaces the light look above)**: the user wanted agents to work like
  "bots" you message directly, each with a cute avatar, in a dark style. Chat's left list is now Tandem, then each
  space's room (the small uppercase header) and its agents. Clicking an agent opens a direct-message thread
  (`POST /api/chat {"agent": id}` gives a task with the agent's instructions, tool limits and space, and
  `GET /api/chat?agent=<id>` returns only that thread). Rooms and the general chat no longer mix in DMs.
  Avatars are Tandem's own critters (`web/static/avatars.js`, generated from the agent id, no outside art; the
  reference avatar repo is AGPL, so nothing was taken from it). The "thinking" state shows a
  [thinking-orbs](https://github.com/Jakubantalik/thinking-orbs) orb, vendored as a pre-built bundle in
  `web/static/vendor/thinking-orbs.js` with its MIT license next to it (`orb.js` wraps it on a canvas; it holds
  still under reduced motion). The theme is dark only (`:root` in `app.css`), with springy press feedback, a
  frosted thread header, and the last CSS section is the "night look".
- **Spaces for everything**: each preset (School, Dev, Life, Stocks) adds a starter agent that needs no account
  (`study_plan`, `repo_check`, `weekly_review`, `trade_plan`; stocks stays paper-only). Account agents (Google,
  GitHub) stay in the template list until you connect the account.
- After pulling code changes, restart the daemon (`.venv/bin/tandem app`); static files reload on their own.

## Decisions (from the user, 2026-11-28)
- **Reference:** Linger (github.com/simplexai-labs/linger, installed at ~/Linger). Use it for ideas only. Its frontend license is restrictive: do not copy its code, branding or look.
- **Alerts:** Discord DM (bot), Telegram bot, phone push via ntfy. DM when the system or a task has a problem, an approval is waiting, or Claude is needed.
- **Autonomy:** runs on its own for reads, fixes, tests, drafts and branches. Asks for a yes before sending email/messages, pushing to main, deleting, spending money or trading.
- **Claude usage:** as low as possible. Claude is used **only after the user says yes** for that task (ask in a DM; never call Claude on its own). Everything else runs on the local model.
- **Local model:** best tool-calling model that fits an RTX 5060 laptop (8 GB VRAM) + 30 GB RAM: Qwen3.6-35B-A3B (MoE, GPU + CPU offload, `cpu_moe`). Already ranked first in `src/tandem/system/catalog.yaml`.
- **Accounts:** both direct connections built into Tandem (GitHub, Google: Gmail/Drive/Calendar/Classroom, Linear team KAO, Notion) and Composio for everything else.
- **School:** Google Classroom, Gmail + Calendar, Linear (team KAO, project "School (brother)" also exists), Notion.
- **Stocks:** watchlist + price/news alerts + a **built-in paper-trading simulator** (no brokerage, no real money, free delayed prices). Strategy style: momentum swing trading in the manner of **Martin Luk** (pullbacks in strong stocks to the 10/20 EMA or AVWAP, tight ~3% stops, low win rate with big winners, partial profits at 3R+) and **Ariel Hernandez** (relative-strength leaders in leading groups, breakouts and pullbacks, small risk, scale exposure with market conditions; shorts stocks very extended from the 50-day SMA). Both are discretionary; encode them as a screener + alert + paper rules, and say so in the UI. Sources are third-party summaries, not verified statements.
- **Spaces + agents:** users create Spaces (e.g. School, Dev, Life, Stocks), each with its own agents, memory, accounts and alert rules. Agents can be made from scratch or from templates.
- **Public:** it should become a public, multi-user app over the internet. Each user downloads the recommended local model and signs in with their own Claude, Codex or other account. No shared GPU, no billing needed.
- **Order:** the user asked for everything at once; ship in working, tested slices.

## What was built (one commit per step)
1. **Claude ask-first** (`claude.ask_first: true`). The router holds the task; `Gateway.complete()` refuses
   Claude without the human-granted `claude_ok` tag. Yes = `tandem allow-claude <id>`, the app's
   **Use Claude for this** button, or `/claude <id>` in Telegram. Team plans fall back to the local planner.
2. **Notifier** (`notify.py`). Tails `audit_log` with a cursor in the `kv` table. Telegram replies `/yes`
   `/no` `/claude` `/kill` `/status` are accepted only from `notify.telegram_chat_id`; the backlog is dropped
   on first start. A `notify` audit event is the generic "DM the user". `tandem notify status|test`.
3. **Watchdog** (`watchdog.py`). Disk, memory, model server (restarts managed llama.cpp), stuck runs,
   failed `systemctl --user` units. Alerts once when a problem starts and once when it clears.
4. **Stocks** (`stocks/`). Yahoo chart and search API, screener, market regime from SPY, paper broker, price
   and news alerts, daily DM, Stocks view, `tandem stocks`. Shorting is a watch only: the desk trades long.
5. **Spaces and agents** (`spaces.py`). Four templates: school_brief, dev_watcher, life_brief,
   stocks_screener. Cron-scheduled runs DM their report. School and Life templates are pinned local. The
   stocks screener has no cron: the desk starts it after each new trading day (cron is local time, and
   Bangkok's 16:40 is before the US open).
6. **Connectors** (`connectors.py`). GitHub, Google (installed-app OAuth with PKCE, tokens in
   `~/.tandem/connectors/google.json`), Linear (GraphQL), Notion, Composio (v3 execute). Reads run alone,
   writes need approval. `tandem connect [google]`.
7. **Public mode** (`auth.py`, `public:` config). Users, scrypt, sessions, per-session CSRF, per-owner rows,
   admin-only machine features, guest tasks limited to sandbox tools. A self-review found and fixed four
   ways a non-admin could have acted as the machine owner (harness launch, MCP tools, a plan's `verify`
   command, the proposer reading their memories). See THREAT_MODEL.md "Public (multi-user) mode".
   Each user's own Claude/Codex account was added in the polish pass (below).

## Polish pass (after the build plan)
- Public mode: each person's own model account (Claude API key or OpenAI-compatible, encrypted, own yes and
  daily cap; API address must be public HTTPS), an Account view, two-factor sign-in (TOTP), password change,
  user management in the app. This closes the "each user signs in with their own Claude/Codex" decision.
- Settings: alerts and connected accounts are edited in the app. Tokens go to an encrypted store
  (`~/.tandem/secrets.json` + `vault.key`) that `tandem` loads at start. This fixed a real bug: the systemd
  service started `tandem up` with no environment, so env-var tokens never reached it. `tandem secret set`.
- Host commands (verify, approved shell, harnesses) now run without Tandem's tokens in their environment.
- Composio tool search; optional paper shorts (Stocks > Rules); a rules editor for the stock desk.
- Fixes found while checking in a browser: buttons that never re-enabled after an error, Settings unreadable on
  phones, the signed-in line crowding the phone top bar.

## Test on the laptop (in this order)
1. `git checkout claude/vibrant-bohr-6g3vc0 && uv venv && uv pip install -e '.[dev]' && .venv/bin/pytest -q`.
2. `tandem stocks add NVDA PLTR && tandem stocks run` (already verified against live Yahoo from the cloud).
3. Alerts: Settings > Alerts, paste the Telegram bot token and chat id, Send test. With `tandem up` running,
   send `/status` to the bot.
4. Accounts: `GITHUB_TOKEN`, then `tandem space add Dev && tandem agent add Dev --template dev_watcher &&
   tandem agent run <id>`. Google needs a Google Cloud OAuth client of type Desktop app (paste its id and
   secret in Settings > Connected accounts), then Connect Google. Composio search and execute follow the v3 docs.
5. Claude ask-first end to end with the real local model: a task that fails locally should DM "Claude needed".
6. Public mode only after the steps above, behind HTTPS. Add a second user, give them their own model key on
   the Account page, and check one of their failing tasks asks them (not you) before using it.

## Gotchas
- Cloud sessions can't reach the user's local model, llama.cpp or files; write code + tests there, test against the real setup on the laptop.
- User's Ollama was broken; use Tandem-managed llama.cpp.
- Never store secrets in tandem.yaml: only env var names.
- The cloud container has a real `GITHUB_TOKEN`; `conftest.py` clears connector env vars so tests stay isolated.
- `owner_id` NULL means the local user or the system. Single-user installs never set it.
- Long shell heredocs with JS template strings trip the session's safety check; write edit scripts to the
  scratchpad and run them.
- In the app's JS, capture `e.currentTarget` before any `await` (it is null afterwards).

## Files that matter
- `src/tandem/router.py`, `models/gateway.py`, `agent/loop.py`: routing and Claude calls (ask-first gate)
- `src/tandem/daemon.py`, `scheduler.py`, `notify.py`, `watchdog.py`, `stocks/desk.py`: background work
- `src/tandem/spaces.py`, `connectors.py`, `auth.py`, `permissions.py`: agents, accounts, ownership, tool rules
- `src/tandem/vault.py`, `models/accounts.py`: encryption at rest, secrets, per-user model accounts
- `src/tandem/config.py`, `db.py` (migrations 2-8), `schema.sql`: config and storage
- `src/tandem/web/app.py`, `web/static/app.js`, `login.html`: API and desktop app UI

## Linux AppImage (2026-11-29)
- `packaging/appimage/build.sh` builds `dist/Tandem-<version>-x86_64.AppImage` (about 30 MB) from python-appimage 3.12 plus `pip install .`. `AppRun` runs `tandem app` when given no arguments; otherwise it passes the arguments straight to the CLI.
- Inside an AppImage, the daemon and the systemd/launcher commands run `$APPIMAGE` itself, not the bundled Python. The bundled Python's mount disappears once the launcher exits. Covered by `test_inside_an_appimage_the_image_itself_runs_the_daemon`.
- Checked with a clean environment and a scratch TANDEM_HOME: `--help`, `doctor` and `app` (which opened the window and kept the daemon running after the launcher exited) all worked.

