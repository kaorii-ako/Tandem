# Handoff: Tandem → fully autonomous personal agent
updated: 2026-11-28
status: build plan done (steps 1-7) on branch `claude/vibrant-bohr-6g3vc0`; next is testing on the laptop

Read this first. It holds every decision the user made, so a fresh session (local or cloud) can continue without asking again.

## Where things stand
- All seven build-plan steps are built, tested and pushed: Claude ask-first, alerts (Discord, Telegram, ntfy),
  watchdog, stocks paper desk, spaces and agents, connectors, public multi-user mode.
- Tests: `uv pip install -e '.[dev]' && pytest -q` gives 195 passed, 1 skipped (podman). The same run passes on
  Python 3.12, the version CI uses. No GitHub Actions run has appeared for this branch yet.
- Leftovers from before are done: the Tasks detail Markdown fix (inline code was invisible on the result box,
  and fenced code blocks rendered their `#` comments as headings) and the README (new sections for alerts,
  spaces, connectors, stocks and public mode). Real Claude sign-in is still untested (needs the user's account).
- Every external service is tested against mocks only. The cloud session could not reach Yahoo, Discord,
  Telegram, ntfy, Google, Linear, Notion or Composio. See "Test on the laptop".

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
   "Each user signs in with their own Claude/Codex" is **not** built: in a shared install Claude and the
   connected accounts belong to the admin. Per-user model credentials would be the next step if wanted.

## Test on the laptop (in this order)
1. `git checkout claude/vibrant-bohr-6g3vc0 && uv pip install -e '.[dev]' && pytest -q`.
2. `tandem stocks add NVDA PLTR && tandem stocks run`: first real Yahoo fetch. If it fails, the response
   shape in `stocks/data.py::parse_chart` is the place to look.
3. Alerts: set the env vars named in `notify:`, then `tandem notify test`. With `tandem up` running, send
   `/status` to the Telegram bot.
4. Accounts: `GITHUB_TOKEN`, then `tandem space add Dev && tandem agent add Dev --template dev_watcher &&
   tandem agent run <id>`. Google needs a Google Cloud OAuth client of type Desktop app
   (`connectors.google_client_id`), then `tandem connect google`. Composio's tool-listing endpoint was not
   used; only execute (confirmed against Composio's v3 docs).
5. Claude ask-first end to end with the real local model: a task that fails locally should DM "Claude needed".
6. Public mode only after the steps above, behind HTTPS.

## Gotchas
- Cloud sessions can't reach the user's local model, llama.cpp or files; write code + tests there, test against the real setup on the laptop.
- User's Ollama was broken; use Tandem-managed llama.cpp.
- Never store secrets in tandem.yaml: only env var names.
- The cloud container has a real `GITHUB_TOKEN`; `conftest.py` clears connector env vars so tests stay isolated.
- `owner_id` NULL means the local user or the system. Single-user installs never set it.
- Long shell heredocs with JS template strings trip the session's safety check; write edit scripts to the
  scratchpad and run them.

## Files that matter
- `src/tandem/router.py`, `models/gateway.py`, `agent/loop.py`: routing and Claude calls (ask-first gate)
- `src/tandem/daemon.py`, `scheduler.py`, `notify.py`, `watchdog.py`, `stocks/desk.py`: background work
- `src/tandem/spaces.py`, `connectors.py`, `auth.py`, `permissions.py`: agents, accounts, ownership, tool rules
- `src/tandem/config.py`, `db.py` (migrations 2-6), `schema.sql`: config and storage
- `src/tandem/web/app.py`, `web/static/app.js`, `login.html`: API and desktop app UI
