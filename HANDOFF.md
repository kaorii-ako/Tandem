# Handoff: Tandem → fully autonomous personal agent
updated: 2026-11-28
status: in-progress (planning done, building next)

Read this first. It holds every decision the user made, so a fresh session (local or cloud) can continue without asking again.

## Where things stand
- Tandem works today: daemon, chat-first desktop app (`tandem app`), escalation ladder (local → local strict → Claude), sandboxes, approvals, kill switch, memory, cron/file/webhook triggers, managed llama.cpp, model catalog. Tests: `uv pip install -e '.[dev]' && pytest -q` (110 passed last full run).
- Not yet built: everything under "Build plan" below. No code for it has been written yet.
- Unfinished from before: small Markdown display fix in the Tasks detail view; README section for the app; real Claude sign-in not tested.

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

## Build plan (in order)
1. **Claude ask-first gate.** `claude.ask_first: true` (default). Enforce in `models/gateway.py` (`claude_unavailable` gets the task; `complete()` refuses Claude unless the task carries the human-granted `claude_ok` tag). Callers: `agent/loop.py` route + reviewer, `teams.py` planner, `daemon.requeue_held`. New `tandem allow-claude <id>` command + UI button + DM reply.
2. **Notifier.** `src/tandem/notify.py`: Discord (bot token env + user id; open DM via POST /users/@me/channels, then post), Telegram (sendMessage; poll getUpdates for replies `/yes <id>`, `/no <id>`, `/claude <id>`, `/kill`), ntfy (POST to topic). Config `notify:` with env var names only, never secrets. A daemon coroutine tails `audit_log` (append-only, id cursor) for: task failed, held_for_claude, approval_requested, watchdog_alert. Dedupe repeats.
3. **Watchdog.** Every few minutes: disk free, memory, local model server reachable, stuck/failed tasks, failed systemd user units, (later) failed GitHub CI. Writes `watchdog_alert` audit events.
4. **Stocks.** `src/tandem/stocks/`: prices from Yahoo chart API via httpx; screener (trend: close > 50 & 200 SMA, 3/6-month relative strength rank, ADR%); setups: tight-range breakout near 20-day high, pullback to 10/20 EMA, extended-from-50SMA watch; paper broker tables (cash, positions, orders), risk 0.5–1% equity per trade, stop at day low or ~3%, sell a third at 3R, trail the rest on a close below the 10 EMA. Daily cron after US close; DM summary.
5. **Spaces + agents.** DB tables `spaces`, `agents` (name, instructions, tools, schedule, template). Templates: School deadline brief, Dev CI/PR watcher, Life daily brief, Stocks screener. An agent run = a task in its space. API + app UI.
6. **Connectors.** As tools with tiers (reads = `read`, anything that sends/changes = `external`, so it needs approval): GitHub (token), Google OAuth installed-app flow (user supplies client id), Linear (API key, GraphQL), Notion (token), Composio (API key, generic execute).
7. **Public multi-user.** users table, scrypt password hashes, session tokens, per-user ownership on spaces/agents/tasks; server stays on 127.0.0.1 unless public mode is on with auth required. Needs a security review before going live (see THREAT_MODEL.md).

## Gotchas
- Cloud sessions can't reach the user's local model, llama.cpp or files; write code + tests there, test against the real setup on the laptop.
- User's Ollama was broken; use Tandem-managed llama.cpp.
- Never store secrets in tandem.yaml: only env var names.

## Files that matter
- `src/tandem/router.py`, `models/gateway.py`, `agent/loop.py`: routing and Claude calls
- `src/tandem/daemon.py`, `scheduler.py`: background loop and triggers
- `src/tandem/config.py`, `schema.sql`, `db.py` (migrations dict): config and storage
- `src/tandem/web/app.py`, `web/static/app.js`: API and desktop app UI
