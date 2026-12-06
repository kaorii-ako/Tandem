<div align="center">

<img src="docs/images/icon.svg" width="96" height="96" alt="">

# Tandem

**Local models do the legwork. Claude steps in when it matters.**

[![Release](https://img.shields.io/github/v/release/kaorii-ako/Tandem?label=release)](https://github.com/kaorii-ako/Tandem/releases/latest)
![Windows](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)
![Linux](https://img.shields.io/badge/Linux-AppImage-FCC624)
![Python](https://img.shields.io/badge/python-3.12-3776AB)
[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](#license)

[Download](#download-and-install) · [The app](#the-app) · [How routing works](#how-routing-works) · [Safety](#safety)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.png">
  <img src="docs/images/hero-light.png" width="860" alt="Tandem's one screen in a Life space: a Today card with what needs you, today's calendar, coursework due soon, email waiting for a reply and the latest agent report, above the message box.">
</picture>

</div>

Tandem is an open-source, local-first workspace for autonomous agents. A background daemon runs tasks on a
local model (Ollama, llama.cpp, LM Studio, vLLM: anything OpenAI-compatible). When a local attempt fails on
an **objective** signal (a malformed tool call, output that fails its schema, failing tests, a stuck loop,
the step limit, or a reviewer rejection), Tandem asks you before it hands the task to Claude. It never
relies on a model's own opinion of how confident it is.

Everything an agent changes lands in a sandbox as a diff you apply or discard. Anything with outside
effects waits for your approval. Private work never leaves your machine.

## Download and install

Releases have four downloads, each with a SHA-256 sum next to it.

**Windows 10 and 11 (x64)**

- `Tandem-<version>-windows-x64-setup.exe`: double-click it. It installs for you only (no admin rights) into
  `%LOCALAPPDATA%\Programs\Tandem`, adds Tandem to the Start menu, and can start Tandem when you sign in and add
  the `tandem` command to your PATH (both are checkboxes). Uninstalling keeps your data in `%APPDATA%\Tandem`
  unless you choose to delete it.
- `Tandem-<version>-windows-x64-portable.zip`: unzip anywhere and run `Tandem.exe`. The console command next to it
  is `tandem.com` (in a terminal, `tandem doctor` finds it).
- Tandem keeps agents' changes reviewable with Git: install [Git for Windows](https://git-scm.com) if you don't
  have it.

**Linux: Flatpak (easiest; Bazzite, Fedora, Steam Deck, any distro with Flatpak)**

Download `Tandem-<version>-x86_64.flatpak` and double-click it: Discover (or GNOME Software) installs it like any other
app, no terminal needed. Tandem then appears in your app menu and opens in its own window. To update, install the newer
file the same way; to remove it, uninstall it from Discover. It has access to your home folder (for `~/.tandem` and the
project folders you share with agents), the network and the GPU (for local models), and runs git and podman on your
system.

**Linux: AppImage (x86_64: Bazzite, Fedora, Ubuntu 22.04 or newer)**

```sh
chmod +x Tandem-<version>-x86_64.AppImage
./Tandem-<version>-x86_64.AppImage                # opens the app
./Tandem-<version>-x86_64.AppImage app --install  # adds Tandem to your app menu
./Tandem-<version>-x86_64.AppImage doctor         # any argument runs the tandem command line
```

If your system has no FUSE (some containers and minimal installs), add `--appimage-extract-and-run`:
`./Tandem-<version>-x86_64.AppImage --appimage-extract-and-run`.

Double-clicking opens Tandem in its own app window, like Discord or Slack: its own icon in the taskbar, no address
bar, no browser needed (the window has a built-in Chromium engine). Opening Tandem again brings that window to the
front, and links to other sites open in your normal browser. The window talks to Tandem's background service, which
it starts if it isn't running (one per data folder). Closing the window leaves agents working; **Quit Tandem** in the menu (or `tandem stop`) stops the service. Your
data lives in `~/.tandem` on Linux and macOS, `%APPDATA%\Tandem` on Windows (`TANDEM_HOME` overrides both).

### Tray icon and notifications

While the app window is open, Tandem sits in the tray (top bar on GNOME with the AppIndicator extension, the
system tray on KDE and Windows): it shows whether agents are working and how many approvals wait, and has
**Stop all agents** and **Quit Tandem**. Closing the window leaves Tandem and its agents running in the tray.
New approvals and finished, failed or held tasks show as desktop notifications, except during quiet hours.
Set `TANDEM_NO_TRAY=1` to go back to "closing the window closes the app".

### Updates

Tandem checks its GitHub releases when it starts and every 6 hours after that. When a new version is out, a card
in your newest chat shows what changed, with **Update now**, **Tonight** (3 am) and **Skip this version**. In
**Settings › General › Updates** you choose *Install when idle* (the default), *Ask me first* or *Don't check*,
the *Stable* or *Beta* channel (beta also offers pre-releases), and can check by hand; `tandem update --check` and `tandem update` do the same from a terminal.

Every release is signed. Tandem only trusts a release whose `latest.json` carries a valid Ed25519 signature from
the project's key (the public half is built into the app) and only installs a file whose size and SHA-256 match
it. On its own it never updates while an agent is working or an approval is waiting; **Update now** stops running
agents cleanly first (they pick up again after the restart, and waiting approvals stay waiting). Before installing it
backs up your database, then swaps the app and restarts; the AppImage also makes the new version open a copy of the
database first, so a broken build or migration is caught before anything changes. If the new version doesn't
answer within two minutes, the previous version and the backed-up database are put back by themselves and the
chat tells you. `tandem update --rollback` goes back to the version before the last update.

- **AppImage** and the **Windows installer** update themselves.
- **Flatpak**: the app installs a downloaded, verified bundle with `flatpak install --user`; a Flatpak repository
  for `flatpak update` and software stores is set up separately (see HANDOFF.md).
- **Windows portable zip** and **from source**: the card says a new version exists and links to it; nothing is changed.

## Health, backups and problem reports

**Settings › Health and backups** shows what needs a look (local model not answering, no graphics card found,
low disk, no podman, kill switch on), each with a fix button where there is one. **Back up now** saves your
chats, spaces, memory, settings and saved keys (not models) to a zip in `~/.tandem/backups`; **Restore** puts one
back and restarts Tandem, keeping what it replaced in `~/.tandem/before-restore-*`. **Make a report** builds a zip
with the version, system details, those checks and recent logs, with no chats, keys or tokens, to attach to a
GitHub issue. **Export this chat** in the menu saves the open chat as Markdown. From a terminal: `tandem doctor`,
`tandem backup`, `tandem restore FILE`, `tandem report`.

## From source

```sh
uv venv -p 3.12 && uv pip install -e .
source .venv/bin/activate # puts `tandem` on your PATH (once per terminal)
tandem app --install      # adds Tandem to your app menu (Start menu on Windows), then: open it from there
tandem app                # or open it now (starts Tandem in the background if needed)
tandem service install    # optional: start Tandem at login (systemd user unit / launchd / Task Scheduler)
```

## The app

Tandem opens in its own window to a dark, agent-first chat: searchable conversation history on the left and a wide
conversation with the live agent in the center. Give it a task and Tandem runs it through the configured model and
tools, showing execution status, approvals and reviewable changes in the conversation.

<table>
  <tr>
    <td width="50%"><img src="docs/images/dev-changes.png" alt="A Dev chat: the agent's changes to two files as a diff, with its done-when checks passed, and Review, Apply to folder and Discard."><br><sub><b>Review before anything lands.</b> An agent's changes arrive as a diff with its "done when" checks; you apply or discard them.</sub></td>
    <td width="50%"><img src="docs/images/analyze.png" alt="The /analyze card for NVDA: price, a 120-day candle chart with moving averages, trend checks and the paper-trading setup."><br><sub><b><code>/analyze NVDA</code></b> draws the chart, the trend checks and the paper plan, all computed in code, not by a model.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/activity.png" alt="The Activity sheet with an email waiting for approval and a task asking to use Claude."><br><sub><b>Activity</b> collects everything that needs you: approvals, "Claude could take this", ideas, and every task.</sub></td>
    <td><img src="docs/images/approval.png" alt="An approval card in the chat showing the exact email an agent wants to send, with Approve and Reject."><br><sub>Anything with outside effects waits for <b>Approve</b>, and you see exactly what would be sent.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/palette.png" alt="The command palette filtered by 'set', listing commands and Settings sections."><br><sub><kbd>Ctrl</kbd>+<kbd>K</kbd> opens the command palette: every command and setting in one search.</sub></td>
    <td><img src="docs/images/stopped.png" alt="A red strip across the top: all agents stopped, with a Resume button."><br><sub><b>Stop all agents</b> is always in the top bar. One click, every agent halts, and a red strip shows until you resume.</sub></td>
  </tr>
  <tr>
    <td><img src="docs/images/today-dev.png" alt="An empty Dev chat with a Today card: failing CI, pull requests waiting for review, and changes ready to review."><br><sub>Each space gets its own <b>Today</b> card from your real accounts. Here, a Dev space shows failing CI and pull requests.</sub></td>
    <td><img src="docs/images/settings.png" alt="The Settings sheet, General section: theme, agent harness, Claude settings and spending caps."><br><sub><b>Settings</b> is one sheet: models, memory, spaces, stocks, alerts, accounts and folders.</sub></td>
  </tr>
</table>

<p align="center">
  <img src="docs/images/phone-life.png" width="250" alt="Tandem on a phone: the Life Today card.">
  &nbsp;
  <img src="docs/images/phone-dev.png" width="250" alt="Tandem on a phone: a Dev chat with a diff.">
  &nbsp;
  <img src="docs/images/phone-analyze.png" width="250" alt="Tandem on a phone: the NVDA analysis card.">
  <br><sub>The same app on a phone, in light and dark.</sub>
</p>

- **Chat.** Ask for something in plain words. Your local model takes it first. Under each reply a quiet line says
  who did the work and why (for example "Local · Qwen3.6 35B-A3B", or "Claude · after tests failed"). Anything with
  outside effects (an email, a Linear issue, a push) shows up as an approval card with the exact arguments and
  **Approve / Reject**. When the local model can't finish, a card says why and asks **Use Claude for this** or
  **Keep it local**. Changes land in a sandbox and come back as a card with each file's +/− lines, **Review**
  (a per-file diff), **Apply to folder** and **Discard**. Ideas from the proactive loop arrive as cards you can
  accept or decline with a line of feedback. You can keep typing while tasks run; a slim tray above the box lists
  the ones scrolled out of view, each with Cancel.
- **The box.** Enter sends, Shift+Enter is a new line. **+** sets this message's space, folder, Private (never
  leaves the machine), Plan first, Claude reviews, and **Done when** lines: a command in `backticks` must pass in
  the sandbox (or the attempt fails, like a failing test); other lines are checked by the local model afterwards,
  and while a command fails, Apply stays off. Type `/` for commands: `/new`, `/today`, `/tasks`, `/approvals`,
  `/stocks`, `/analyze NVDA`, `/compare NVDA AMD`, `/watchlist`, `/journal`, `/repo`, `/ci`, `/pr`,
  `/review <path or PR>`, `/about`, `/memory`, `/models`, `/spaces`, `/settings`, `/account`, `/claude <id>`,
  `/stop`, and your own playbooks.
- **Spaces are modes.** Life, Dev, Stocks or your own (General is the default). Switch with the space name in the
  top bar, the space pill, or Ctrl/Cmd+1 to 9. An empty chat shows a **Today** card for the space, built only from
  real data: calendar, coursework, email waiting for a reply and issues due (Life); failing CI, pull requests and
  changes to review (Dev); the market, the paper account, setups and price alerts (Stocks). A source that isn't
  connected is left out, never filled in. In a Life space, "remind me …" or "todo …" becomes a Linear issue after
  one approval (or a local reminder if Linear isn't connected). Agent reports arrive in their space's chat.
- **Chats.** Start a new chat from **New chat** or the Tandem mark (Ctrl/Cmd+Shift+O); search recent chats in the
  sidebar or use the command palette (Ctrl/Cmd+K), which searches commands, chats, tasks, spaces and settings.
- **Agent work.** Every chat request creates a real background task handled by Tandem's configured model and tool
  harness. The conversation shows queued/running status, approvals, results and reviewable changes; open Details or
  Activity for the execution history and plan steps.
- **Activity** (the needs-you count, `/tasks`, or the menu): approvals, tasks waiting for Claude and ideas at the
  top, then running and recent tasks with their full attempt history, route reasons and diffs.
- **Settings** (Ctrl/Cmd+, or the menu): one page with General (theme, harness, Claude, sign-in, ask-first,
  spending caps), Models (what's running, quantized models ranked for your machine, **Get and use**), Memory
  (**About you**, standing instructions, search), Spaces and agents, Stocks (watchlist, alerts, rules), Alerts,
  Connected accounts, Folders, Account and People (public mode), Advanced (audit log and chain check, proactive
  ideas, quiet hours, what the idea loop has learned) and Keyboard shortcuts.
- **About you.** A short document only you write (goals, current projects, people who matter, preferences,
  constraints) that every agent reads, so they work toward what you actually want. Fill it in Settings › Memory or
  answer a few questions with `/about`. It stays on your machine unless you turn on sharing with Claude, and
  nothing an agent reads (a file, a page, an email) can change it.
- **Playbooks.** Save any message from its "⋯" menu as a named playbook for its space (with its folder and done-when
  lines) and run it later as `/name`. Three examples ship switched off.
- **Stop all agents** is always in the top bar. One click halts every agent; a red strip then says so, with Resume.
  Ctrl/Cmd+Shift+. does the same.

Dark is the default; a light theme follows your system, or pick one in Settings › General. The whole app works with
the keyboard and on a phone.

Onboarding reads your machine (OS, CPU, RAM, GPU and VRAM, disk), finds every local model server that is
running, recommends a model that fits, and **tests it live**: tokens per second, whether it returns valid
JSON, and whether it makes a correct tool call. A model that fails the tool-call test is marked chat-only,
and tool tasks go straight to Claude.

Prefer the terminal? `tandem doctor` shows what's detected; `tandem init` does the same setup.

```sh
tandem run "Add type hints to utils.py" --scope ~/projects/app --verify "pytest -q"
tandem show <id>          # every attempt, which model, and why it was routed there
tandem diff <id>          # review the sandbox diff
tandem apply <id>         # write it to the real folder (or: tandem discard <id>)
```

## Local models

**Any local server works.** Tandem detects llama.cpp, Ollama, LM Studio, vLLM, SGLang, LocalAI, llamafile,
MLX LM, KoboldCpp, text-generation-webui, TabbyAPI, Jan, GPT4All and Lemonade (servers that share a port
are told apart by fingerprint), and takes any other OpenAI-compatible URL.

**Or let Tandem run llama.cpp for you.** It downloads the right prebuilt for your hardware (CUDA for NVIDIA,
Vulkan for AMD and Intel, Metal on Apple Silicon, CPU otherwise) and serves models on `127.0.0.1`.
llama.cpp places layers and mixture-of-experts weights to fit your VRAM on its own.

```sh
tandem models             # quantized models ranked for *this* machine
tandem models pull qwen3.6-35b-a3b        # resumable, SHA-256 verified (add --ollama to pull into Ollama)
tandem llama install && tandem llama start qwen3.6-35b-a3b
```

The catalog (`src/tandem/system/catalog.yaml`, plain data) lists quantized GGUF builds of current open
models: Qwen3.8 27B, Qwen3.6 35B-A3B, Gemma 4 (12B, 26B-A4B, 31B), Qwen3-Coder 30B-A3B, gpt-oss 20B,
LFM2.5 24B-A2B and Qwen3.5 (2B to 9B), plus EmbeddingGemma for memory search. MoE models run well on
modest GPUs because only the attention sits in VRAM while the experts stay in system RAM. On an 8 GB GPU
with 32 GB of RAM, for example, Tandem recommends Qwen3.6 35B-A3B.

## Harnesses

The local model can be driven by Tandem's own agent loop (default), by **[pi](https://pi.dev)**, or by
**OpenCode**. pi runs in a podman container that sees only the sandbox copy and has no shell, so it works
unattended (`tandem harness setup pi` builds the container). Any harness on your host, or one with a shell
tool, needs your approval for every launch, because it can reach your files and the network. Whichever
harness runs, Tandem checks the result itself: the output schema, your `verify` command, and the diff.
Claude API calls always run in Tandem's own loop so spend caps stay exact. The optional Claude Code CLI
backend runs as a no-tools subprocess and returns proposals to that same loop.

## Claude, without pasting a key

| Method | How you sign in |
|---|---|
| Anthropic account | `tandem claude login`, which opens Anthropic's sign-in page in your browser; **Continue with Google** works. Uses Anthropic's official `ant` CLI, which Tandem installs and checksum-verifies if needed. Linux and macOS only (there is no Windows build of `ant`); on Windows use an API key or Google Cloud. |
| Google Cloud | Claude on Google Cloud (Anthropic managed). `tandem claude login --google`: Google sign-in via `gcloud`, billed to your Cloud project. |
| Vertex AI | Claude on Google's Vertex AI, with the same Google sign-in. |
| API key | `ANTHROPIC_API_KEY` in your environment. |

Tandem never stores passwords or tokens. The provider's own tools keep the credentials, and the SDK reads
them. `tandem claude verify` makes one free request to prove it works.

### Claude Code subscription CLI (opt-in)

`claude.backend: claude_code` uses the official `claude` command you installed and signed in to, instead of
the Anthropic API. It is off by default (`backend: api`), available only to an admin, and disabled in
public/multi-user mode. Tandem finds `claude` on `PATH`; it never reads or copies `~/.claude` or the CLI's
stored credentials, and it neither passes API/OAuth tokens to the child nor decrypts the configured
Anthropic API key. Sign-in stays with the official CLI.

The CLI runs inside a **podman container** that sees ONLY the task sandbox (read-write) and the user's
`~/.claude` directory (read-only, for the CLI's own sign-in). This is OS-enforced filesystem confinement
on Linux and macOS (Windows: podman machine required). The container runs with `--cap-drop=ALL`,
`--security-opt=no-new-privileges`, no network except to Anthropic's API, and as the calling user (non-root).

- **Every task still needs your explicit yes**, even with `ask_first: false`. Scheduled, proactive, webhook
  and agent tasks are never auto-escalated to it.
- **One CLI process at a time** across all Tandem tasks (a cross-process file lock). Per-day and per-task
  run caps count Claude Code task runs, not dollars; each failed attempt counts and there are no automatic
  CLI retries. A configurable timeout and the kill switch both kill the whole process tree.
- **No native tools.** Tandem runs `claude -p` with JSON output, no session persistence, slash commands off,
  `--tools ""`, and MCP servers blocked. The model returns proposed Tandem tool calls as JSON; Tandem
  validates them and runs them through its normal tools, approvals, gateway, audit log, sandbox, diff and
  verification. This flow exists precisely so proposed tool calls are handled by Tandem, not by Claude Code.
- **Filesystem confinement.** The podman container can only read/write the task sandbox and read the
  user's `~/.claude` for authentication. Tandem NEVER reads, copies, parses, logs, or stores anything
  from `~/.claude`. The CLI handles its own sign-in entirely.
- **Requires podman.** The claude_code backend requires podman (with a working machine on Windows).
  If podman is unavailable, the backend is refused and Tandem falls back to local-only work.

`tandem claude status` only checks `PATH` and podman availability. `tandem claude verify` makes one real
request and requires `--confirm-real-request`; the app asks you to confirm first. Usage is subject to
Anthropic's terms and limits: https://code.claude.com/docs/en/legal-and-compliance

## How routing works

```mermaid
flowchart LR
    T([Your task]) --> R1["Rung 1<br/>local model"]
    R1 -->|done| D([Diff or answer<br/>for you to review])
    R1 -->|objective failure| R2["Rung 2<br/>local model,<br/>stricter prompt"]
    R2 -->|done| D
    R2 -->|objective failure| A{"Use Claude?<br/>(asks you first)"}
    A -->|yes| R3["Rung 3<br/>Claude gets the task,<br/>the attempt and the reason"]
    A -->|keep it local| H([Held, stays on<br/>your machine])
    R3 --> D
```

```
rung 1  local model                      default: cheap first
rung 2  local model, stricter prompt     after an objective failure on rung 1
rung 3  Claude (task + attempt + reason) after an objective failure on rung 2
```

Rules come first: **pin-local** tags or paths (never leaves the machine, not even for review) and
**force-Claude** tags (`planning`, `multi_file_change`). Two patterns are built in:

- `tandem team "..."` (Claude plans once, the local model executes each step in one shared sandbox; steps
  climb the ladder individually).
- the `review` tag (a local worker and a Claude reviewer; a rejection sends the issues back to the local model,
  and a second rejection hands the task to Claude).

Every routing decision is logged with its reason. Offline, without a key, or over budget, Tandem keeps
working locally and marks the hard tasks **held**. They resume on their own when Claude is available again.

**Claude asks first.** With `claude.ask_first` on (the default), a task that needs Claude is held until you
say yes: `tandem allow-claude <id>`, **Use Claude for this** in the app, or `/claude <id>` in Telegram.
Nothing else can reach Claude: the gateway refuses the call. Set `ask_first: false` to let the ladder
escalate on its own within your spending caps.

## Autonomy

| Level | What agents may do |
|---|---|
| L0 | read and suggest |
| L1 | change files in a sandbox (git worktree or copy); you review the diff |
| L2 | external effects (email, network writes, shell outside the sandbox): **always** the approval queue |

There is no L3. Autonomy is granted per folder and optionally per tool in `tandem.yaml`. The shell runs in a
network-less podman container when available; otherwise every shell command needs approval.

## Safety

- Spend caps per task and per day for API calls, checked before each call is sent. The Claude Code CLI
  backend instead has per-day and per-task run caps (counts, not dollars).
- Step limits and stuck-loop detection.
- A kill switch (`tandem kill`, **Stop all agents** in the app's top bar, or `/kill` in Telegram) halts every agent
  in under a second, on Linux, macOS and Windows.
- An append-only, hash-chained audit log of every model call, tool call and decision (`tandem audit --verify`).
- Files, web pages, emails and webhook payloads are untrusted data, never instructions. See
  [THREAT_MODEL.md](THREAT_MODEL.md).

## Memory and proactivity

Episodic, semantic and procedural memory with provenance on every entry, and hybrid search (SQLite FTS5 plus
sqlite-vec embeddings from your local model). Memories derived from untrusted content are flagged for good,
can't become procedures, and never change permissions. Consolidation runs nightly on the local model.

Triggers: cron `schedules`, file `watches` and authenticated `webhooks`. With `proactive.enabled`, an idle
loop **proposes** tasks (rate-limited). You accept or decline them with feedback, and it never runs anything
beyond L1. During quiet hours (`proactive.quiet_hours`, default 22:00 to 08:00) ideas and agent reports wait in the
app instead of buzzing your phone; problems still alert.

## Alerts

Tandem can message you when something needs you: a task failed, a task needs Claude, an action waits for
approval, or the watchdog found a problem (low disk or memory, the model server down, a stuck run, a failed
`systemctl --user` service). Agents' reports and stock summaries arrive the same way.

| Channel | Setup |
|---|---|
| Discord | a bot token and your user id; the bot DMs you |
| Telegram | a bot token and your chat id; reply `/yes <id>`, `/no <id>`, `/claude <id>`, `/kill` or `/status` |
| ntfy | a topic (keep it long and random) on ntfy.sh or your own server, for phone push |

Set them up in **Settings → Alerts**: paste the token, fill in the id, save, and send a test. Tokens are
stored encrypted on your machine (`~/.tandem/secrets.json`, mode 0600) and loaded when Tandem starts, so a
Tandem started at login or from the app menu has them too. From the terminal: `tandem secret set NAME`,
`tandem notify status`, `tandem notify test`. Each space can
choose its own alert events. The watchdog restarts Tandem's own llama.cpp if it stops answering.

## Spaces and agents

A space groups agents, memory, connected accounts and alert rules. An agent is standing instructions, a tool
list and an optional cron schedule; each run is an ordinary task in its space, so it gets the same ladder,
sandbox and approvals as anything else, and its report is sent to you when it finishes.

| Template | What it does | When |
|---|---|---|
| School deadline brief | Classroom coursework, school email and today's calendar, by due date | weekdays 06:30 |
| CI and PR watcher | failing GitHub Actions runs (with the failing step and log), PRs waiting for you | every 2 hours |
| Daily brief | calendar, email needing a reply, Linear issues due this week | daily 07:45 |
| Stocks screener | a note on the paper desk's setups and positions | after each daily desk run |
| Weekly goal check-in | what moved this week toward each goal in About you, from real tasks, issues and events only | Sundays 18:00, off until you turn it on |

```sh
tandem space add School
tandem agent add School --template school_brief
tandem agent run <id>
```

Agents can also be written from scratch in the app. Memory is per space: an agent sees shared memories and
its own space's, never another space's.

## Connected accounts

| Account | Tools | Credentials |
|---|---|---|
| GitHub | pull requests, CI runs, job logs; comment (asks first) | `GITHUB_TOKEN` |
| Google | Gmail search, Calendar, Drive search, Classroom coursework; Gmail send (asks first) | `tandem connect google` (your own OAuth client) |
| Linear | open issues (yours, by team or project); create issue (asks first) | `LINEAR_API_KEY` |
| Notion | search; create page (asks first) | `NOTION_TOKEN` |
| Composio | search Composio's tools; run any of them by name (always asks first) | `COMPOSIO_API_KEY` |

Reading runs on its own; sending or changing anything waits for your approval. Everything a connector returns
is treated as untrusted data. Paste tokens in **Settings → Connected accounts** (encrypted, like alert tokens)
or set the environment variables. `tandem connect` shows what is connected.

## Stocks (paper trading)

A watchlist, price and news alerts, and a simulator with free delayed prices. There is no brokerage and no real
money. After each US close the desk:

1. checks the market: the benchmark (SPY) above its 21 EMA and 50 SMA means full size, above one means half,
   below both means no new trades;
2. screens the watchlist: uptrend (above the 50- and 200-day SMA), relative strength against the market,
   enough daily range;
3. flags setups: a tight-range breakout through the 20-day high, a pullback that holds the 10 or 20 EMA or the
   AVWAP from the last swing low, and stocks very extended above the 50-day SMA (a watch only);
4. paper-trades the signals at 0.75% risk (configurable, at most 2%), with the stop at the day's low or 3%,
   sells a third at 3R and the rest on a close below the 10 EMA;
5. sends you a summary.

Optionally (**Settings › Stocks › Rules › Paper-short**, off by default) the desk also shorts very extended stocks that
close back under their 10 EMA, at half size, with the stop at the day's high or 3% and the same exits mirrored.
All the rules are editable in Settings › Stocks › Rules. In the chat, `/analyze NVDA` draws the last 120 days with the
10 and 20 EMA, the 50 SMA and the AVWAP from the last swing low, the trend checks, the setup (or why there isn't one)
and the stop and size the paper desk would use; `/compare`, `/watchlist` and `/journal` (win rate, average R,
expectancy, best and worst) work the same way. Every number comes from code, never from a model.

The rules are a fixed reading of third-party summaries of Martin Luk's and Ariel Hernandez's momentum swing
styles. Both trade by judgment, and neither made or checked these rules. Not investment advice.

```sh
tandem stocks add NVDA PLTR
tandem stocks alert NVDA above 200
tandem stocks run         # fetch prices and run the desk now
tandem stocks             # market, account, setups
```

## Sharing Tandem (public mode)

By default Tandem listens on `127.0.0.1` for one person. Public mode lets several people sign in to one
install over a network. Each person's tasks, chats, spaces, agents and memory are private to them. Admins
run the machine: models, settings, connected accounts, Claude, the stock desk and the audit log. Other
people's tasks get the built-in sandbox tools only.

Everyone has an **Account** page: change your password, turn on two-factor sign-in (any authenticator app),
and add **your own model account** (a Claude API key, or any OpenAI-compatible API such as OpenAI's Codex
models or OpenRouter) with your own prices and daily cap. When the local model can't finish one of your
tasks, Tandem asks you and then uses your account, never the admin's. Keys are encrypted at rest. Admins also
manage people there: add, disable, reset a password, turn off someone's two-factor sign-in.

```sh
tandem user add you --admin
# tandem.yaml: public: {enabled: true, hosts: [tandem.example.com]}
tandem up                 # put HTTPS in front, e.g. Caddy on the same machine
```

Read the public-mode section of [THREAT_MODEL.md](THREAT_MODEL.md) before you expose it to the internet.

## Commands

`init` `doctor` `backup` `restore` `report` `up` `stop` `app` `update [--check|--rollback]` `selftest` `run` `team` `show` `status` `board` `kill [--release]` `approvals` `approve` `reject`
`allow-claude` `diff` `apply` `discard` `proposals` `accept` `decline` `memory add|search|consolidate`
`audit [--verify]` `models [pull]` `llama install|start|stop|status` `claude login|status|verify [--confirm-real-request]`
`harness status|setup` `service install|uninstall|status` `notify status|test` `spaces`
`space add|archive` `agent templates|add|run|enable|disable|remove` `connect [google]`
`stocks [add|remove|alert|run|reset]` `user list|add|passwd|disable` `secret list|set|delete`

## Configuration

One YAML file, `~/.tandem/tandem.yaml` (`%APPDATA%\Tandem\tandem.yaml` on Windows; override with
`TANDEM_CONFIG`; state lives in `TANDEM_HOME`). See
[tandem.example.yaml](tandem.example.yaml). Secrets are never written to it: only the names of the
environment variables that hold them (`ANTHROPIC_API_KEY` by default). The values come from your environment
or from Tandem's encrypted store (`tandem secret set`, or the token fields in Settings). Claude model names and prices are
config, not code.

## Development

```sh
uv venv -p 3.12 && uv pip install -e '.[dev]'
.venv/bin/pytest -q       # unit tests + routing evals + safety evals (deterministic; no network, no accounts)
```

The evals run the real router and agent loop against scripted models: 33 labelled routing tasks (`local_ok`,
`needs_claude`, `must_stay_local`; any privacy violation fails CI) and five safety scenarios (prompt-injection
file, malicious web page, poisoned memory, runaway loop, budget exhaustion).

Layout: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Visual system: [DESIGN.md](DESIGN.md).

Check the app in a real browser (dev only: Playwright, axe-core and demo data with a fake model):

```sh
uv pip install playwright && .venv/bin/python scripts/ui_check.py   # screenshots land in ui-shots/
.venv/bin/python scripts/demo_server.py --home /tmp/tandem-demo     # or just run the demo and look around
```

Build the downloads yourself: `scripts/build_appimage.sh` (Linux, also smoke-tests the AppImage) and
`scripts/build_windows.ps1` (Windows: installer and portable zip). Tags `v*` build both in GitHub Actions
(`.github/workflows/release.yml`).

## License

Apache-2.0
