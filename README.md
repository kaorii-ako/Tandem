# Tandem

**Local models do the legwork. Claude steps in when it matters.**

Tandem is an open-source, local-first workspace for autonomous agents. A background daemon runs tasks on a
local model (Ollama, llama.cpp, LM Studio, vLLM: anything OpenAI-compatible). When a local attempt fails on
an **objective** signal (a malformed tool call, output that fails its schema, failing tests, a stuck loop,
the step limit, or a reviewer rejection), Tandem asks you before it hands the task to Claude. It never
relies on a model's own opinion of how confident it is.

Everything an agent changes lands in a sandbox as a diff you apply or discard. Anything with outside
effects waits for your approval. Private work never leaves your machine.

## Quick start

```sh
uv venv -p 3.12 && uv pip install -e .
source .venv/bin/activate # puts `tandem` on your PATH (once per terminal)
tandem app --install      # adds Tandem to your app menu, then: open it from there
tandem app                # or open it now (starts Tandem in the background if needed)
tandem service install    # optional: start Tandem at login (systemd user unit / launchd)
```

### Linux AppImage

Download `Tandem-<version>-x86_64.AppImage` from the GitHub releases page. It is one file with Python and Tandem inside, so nothing needs installing:

```sh
chmod +x Tandem-*-x86_64.AppImage
./Tandem-*-x86_64.AppImage            # opens the app (starts Tandem in the background)
./Tandem-*-x86_64.AppImage doctor     # any `tandem` command works the same way
./Tandem-*-x86_64.AppImage app --install   # add it to your app menu
```

Your data lives in `~/.tandem`, the same as a source install. To build the AppImage yourself, run `packaging/appimage/build.sh`. It writes the file to `dist/`; the first build needs a network connection.

## The app

Tandem is a desktop app. It opens in its own window: a chromeless app window of a Chrome, Chromium, Brave or
Edge you already have, or your default browser otherwise. There is an icon in your application menu.

- **Chat** is home. Ask for something in plain words, pick a folder, and mark it Private or Plan first if you
  want. Your local model takes it first. Each reply shows who is working on it (and why Claude stepped in, if it
  did), asks for your OK inline before anything with outside effects, and ends with the changed files and
  **Review / Apply to folder / Discard**. Ideas from the proactive loop arrive as messages you can accept.
- **Tasks**: every task with its full attempt history, diffs, the approval queue and the audit log.
- **Spaces**: School, Dev, Life, Stocks or your own, each with its own agents, memory, accounts and alerts.
- **Stocks**: a watchlist, price alerts and a paper-trading desk (no real money).
- **Models**: what's running, the last test result, and quantized models ranked for your machine. **Get and
  use** downloads one (verified), restarts llama.cpp, tests it, and switches.
- **Memory**: search what agents remember, and teach standing instructions only you can add.
- **Settings**: harness, Claude on/off, sign-in and ask-first, spending caps, alerts, connected accounts,
  proactive ideas.
- **Stop all agents** is always in the sidebar.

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
Claude always runs in Tandem's own loop so spend caps stay exact.

## Claude, without pasting a key

| Method | How you sign in |
|---|---|
| Anthropic account | `tandem claude login`, which opens Anthropic's sign-in page in your browser; **Continue with Google** works. Uses Anthropic's official `ant` CLI, which Tandem installs and checksum-verifies if needed. |
| Google Cloud | Claude on Google Cloud (Anthropic managed). `tandem claude login --google`: Google sign-in via `gcloud`, billed to your Cloud project. |
| Vertex AI | Claude on Google's Vertex AI, with the same Google sign-in. |
| API key | `ANTHROPIC_API_KEY` in your environment. |

Tandem never stores passwords or tokens. The provider's own tools keep the credentials, and the SDK reads
them. `tandem claude verify` makes one free request to prove it works.

## How routing works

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

- Spend caps per task and per day, checked before each Claude call is sent.
- Step limits and stuck-loop detection.
- A kill switch (`tandem kill`, **Stop all agents** in the app, or `/kill` in Telegram) halts every agent in
  under a second.
- An append-only, hash-chained audit log of every model call, tool call and decision (`tandem audit --verify`).
- Files, web pages, emails and webhook payloads are untrusted data, never instructions. See
  [THREAT_MODEL.md](THREAT_MODEL.md).

## Memory and proactivity

Episodic, semantic and procedural memory with provenance on every entry, and hybrid search (SQLite FTS5 plus
sqlite-vec embeddings from your local model). Memories derived from untrusted content are flagged for good,
can't become procedures, and never change permissions. Consolidation runs nightly on the local model.

Triggers: cron `schedules`, file `watches` and authenticated `webhooks`. With `proactive.enabled`, an idle
loop **proposes** tasks (rate-limited). You accept or decline them with feedback, and it never runs anything
beyond L1.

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

Optionally (**Stocks → Rules → Paper-short**, off by default) the desk also shorts very extended stocks that
close back under their 10 EMA, at half size, with the stop at the day's high or 3% and the same exits mirrored.
All the rules are editable in the Rules panel.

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

`init` `doctor` `up` `app` `run` `team` `show` `status` `board` `kill [--release]` `approvals` `approve` `reject`
`allow-claude` `diff` `apply` `discard` `proposals` `accept` `decline` `memory add|search|consolidate`
`audit [--verify]` `models [pull]` `llama install|start|stop|status` `claude login|status|verify`
`harness status|setup` `service install|uninstall|status` `notify status|test` `spaces`
`space add|archive` `agent templates|add|run|enable|disable|remove` `connect [google]`
`stocks [add|remove|alert|run|reset]` `user list|add|passwd|disable` `secret list|set|delete`

## Configuration

One YAML file, `~/.tandem/tandem.yaml` (override with `TANDEM_CONFIG`; state lives in `TANDEM_HOME`). See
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

## License

Apache-2.0
