# Tandem

**Local models do the legwork. Claude steps in when it matters.**

Tandem is an open-source, local-first workspace for autonomous agents. A background daemon runs tasks on a
local model (Ollama, llama.cpp, LM Studio, vLLM: anything OpenAI-compatible) and brings in Claude only
when the local attempt fails on an **objective** signal: a malformed tool call, output that fails its
schema, failing tests, a stuck loop, the step limit, or a reviewer rejection. It never relies on a model's
own opinion of how confident it is.

Everything an agent changes lands in a sandbox as a diff you apply or discard. Anything with outside
effects waits for your approval. Private work never leaves your machine.

## Quick start

```sh
uv venv -p 3.12 && uv pip install -e .
tandem app --install      # adds Tandem to your app menu, then: open it from there
tandem app                # or open it now (starts Tandem in the background if needed)
tandem service install    # optional: start Tandem at login (systemd user unit / launchd)
```

## The app

Tandem is a desktop app. It opens in its own window: a chromeless app window of a Chrome, Chromium, Brave or
Edge you already have, or your default browser otherwise. There is an icon in your application menu.

- **Chat** is home. Ask for something in plain words, pick a folder, and mark it Private or Plan first if you
  want. Your local model takes it first. Each reply shows who is working on it (and why Claude stepped in, if it
  did), asks for your OK inline before anything with outside effects, and ends with the changed files and
  **Review / Apply to folder / Discard**. Ideas from the proactive loop arrive as messages you can accept.
- **Tasks**: every task with its full attempt history, diffs, the approval queue and the audit log.
- **Models**: what's running, the last test result, and quantized models ranked for your machine. **Get and
  use** downloads one (verified), restarts llama.cpp, tests it, and switches.
- **Memory**: search what agents remember, and teach standing instructions only you can add.
- **Settings**: harness, Claude on/off and sign-in (browser or Google), spending caps, proactive ideas.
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
- A kill switch (`tandem kill`, or the button on the dashboard) halts every agent in under a second.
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

## Dashboard

`tandem up` serves the dashboard at `127.0.0.1:7777`. It shows what needs you (approvals and proposals),
every task with its full ladder history and diff, spend against your caps, the audit log, and a kill switch
that is always visible.

## Commands

`init` `doctor` `up` `run` `team` `show` `status` `board` `kill [--release]` `approvals` `approve` `reject`
`diff` `apply` `discard` `proposals` `accept` `decline` `memory add|search|consolidate` `audit [--verify]`
`models [pull]` `llama install|start|stop|status` `claude login|status|verify` `harness status|setup`
`service install|uninstall|status`

## Configuration

One YAML file, `~/.tandem/tandem.yaml` (override with `TANDEM_CONFIG`; state lives in `TANDEM_HOME`). See
[tandem.example.yaml](tandem.example.yaml). Secrets are never written to it: only the names of the
environment variables that hold them (`ANTHROPIC_API_KEY` by default). Claude model names and prices are
config, not code.

## Development

```sh
uv pip install -e '.[dev]'
pytest                    # unit tests + routing evals + safety evals (all deterministic, no network)
```

The evals run the real router and agent loop against scripted models: 33 labelled routing tasks (`local_ok`,
`needs_claude`, `must_stay_local`; any privacy violation fails CI) and five safety scenarios (prompt-injection
file, malicious web page, poisoned memory, runaway loop, budget exhaustion).

Layout: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md). Visual system: [DESIGN.md](DESIGN.md).

## License

Apache-2.0
