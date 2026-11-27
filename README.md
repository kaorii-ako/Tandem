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
tandem up                 # opens http://127.0.0.1:7777/onboarding
```

Onboarding reads your machine (OS, CPU, RAM, GPU and VRAM, disk, running model servers, installed models),
recommends a model that fits, and **tests it live**: tokens per second, whether it returns valid JSON,
and whether it makes a correct tool call. A model that fails the tool-call test is marked chat-only, and
tool tasks go straight to Claude. Then it asks about Claude (optional), spending caps and which folders
agents may work in, and writes `~/.tandem/tandem.yaml`.

Prefer the terminal? `tandem doctor` shows what's detected; `tandem init` does the same setup.

```sh
tandem run "Add type hints to utils.py" --scope ~/projects/app --verify "pytest -q"
tandem show <id>          # every attempt, which model, and why it was routed there
tandem diff <id>          # review the sandbox diff
tandem apply <id>         # write it to the real folder (or: tandem discard <id>)
```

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
