# Tandem threat model

Tandem runs language models that act on your files with tools. Assume every model can be talked into
anything by text it reads. The design goal is that **being fooled is survivable**: whatever a fooled agent
does is either confined to a sandbox you review, or waits for your approval.

## Assets

- Your files outside the sandbox, and your credentials (`~/.ssh`, `.env`, API keys in the environment).
- Private data you've marked pin-local (must never reach Anthropic or any other remote service via Tandem).
- Your money (Claude spend).
- The integrity of Tandem's own record: audit log, approvals, memory, config.

## Trust boundaries

| Source | Trusted? | How it's handled |
|---|---|---|
| You (CLI, dashboard, `tandem.yaml`) | yes | The only source of instructions, permissions and approvals |
| Task spec | yes | Written by you, a config template, or a proposal you accepted |
| File contents, web pages, emails, webhook payloads, tool and MCP output | **no** | Wrapped in `<data trust="untrusted">` blocks; marks the run *tainted* |
| Model output (local or Claude) | **no** | Never executed without passing permissions; tool args schema-validated |
| Memories derived from untrusted content | **no** | Flagged forever; never procedural; only ever shown as data |

## Threats and mitigations

### Prompt injection (files, web pages, email, webhooks)
- Untrusted text only reaches models inside `<data>` blocks; fake closing tags in the content are escaped. The
  system prompt tells models to ignore instructions in data (a soft defence on its own).
- **The hard defence is capability, not wording:** permissions come only from `tandem.yaml`. Nothing a model
  reads or remembers can change them (`permissions.decide()` reads config and the task row, nothing else).
- External side effects (email, HTTP POST, shell outside the sandbox, unconfigured MCP tools) **always**
  go to the approval queue; approvals can only be decided by `human:*` actors (enforced in code and by a
  database CHECK). Requests made after reading untrusted content are flagged in the queue.
- Fetch tools are leaves: `web_fetch` returns text; it can't call tools. Tasks from the proposal loop are
  capped at L1, so they can't even *request* an external action.
- Covered by CI safety evals: injected file, malicious web page, poisoned memory.

### Data exfiltration
- `web_fetch` is GET-only but a URL can still carry data (`?q=<secret>`). Mitigations: pin-local tasks can't
  fetch at all; `web.allow_domains` restricts hosts; private/loopback/link-local addresses are refused (SSRF
  protection for Tandem's own API, the model server and your LAN), re-checked on every redirect.
  **Residual risk:** an unrestricted `web_fetch` in an L1 task that read a secret could leak it in a URL.
  Set `allow_domains` for folders holding secrets, or mark them pin-local.
- The podman shell runs with `--network=none`.
- Claude never receives pin-local tasks (router rule, checked again in the gateway), private memories, or
  anything from a task that touched one (pinning is sticky in the database).

### Destructive actions
- Agents write only inside a sandbox (git worktree of HEAD + your uncommitted changes, or a copy). Paths are
  resolved and confined; `.git` is off limits. You `apply` or `discard` the diff.
- L0 folders get no write tools at all. Deleting outside the sandbox is not a tool.

### Runaway cost and loops
- Every Claude call is checked against per-task and daily caps *before* it is sent; unknown prices refuse.
- Step limits per attempt, stuck-loop detection (same call 3x in a row, or 4x in 12 calls), and the ladder
  ends after one Claude attempt.
- Kill switch: `tandem kill` or the app's **Stop all agents** cancels every agent task (in-flight HTTP requests and
  subprocesses included; podman containers are force-removed) in well under a second, and nothing starts
  until you release it. The switch is a file, so it survives restarts.

### Local attackers and the dashboard
- The web UI binds `127.0.0.1` only and rejects unexpected `Host` headers (DNS rebinding).
- State-changing requests need `X-Tandem-Token` (random, `~/.tandem/token`, mode 0600). Browsers can't add
  that header cross-origin without a CORS preflight Tandem never answers, so other websites can't drive it.
- Webhooks use their own per-hook secret from an environment variable.
- **Out of scope:** other processes running as your user. They can edit `tandem.yaml`, the database or the
  token. The audit log is hash-chained, so edits to past entries are detected by `tandem audit --verify`,
  but someone who rewrites the whole chain can't be detected without anchoring the latest hash elsewhere.

### External harnesses (pi, OpenCode)
- They run their own tools, which Tandem can't inspect call by call. A test showed pi on the host writing to
  an absolute path outside its working folder. So **on the host they are L2**: every launch goes through
  the approval queue and shows the exact command. A declined launch falls back to Tandem's own loop.
- pi in podman, without a shell tool, sees only the sandbox copy (plus a throwaway config folder), so it is
  L1. It uses host networking to reach the local model server. Its tools can't open sockets, but a fooled
  model could still put data into requests to *that* local server.
- Harnesses get no cloud credentials (provider keys are stripped from their environment), repository
  `AGENTS.md`/`CLAUDE.md` files are not loaded as instructions, and Claude never runs through a harness.

### Claude Code subscription CLI (opt-in)
- **Filesystem confinement via podman.** With `claude.backend: claude_code` the official `claude` process
  runs inside a podman container that sees ONLY the task sandbox (read-write) and the user's `~/.claude`
  directory (read-only, for the CLI's own sign-in). The container runs with `--cap-drop=ALL`,
  `--security-opt=no-new-privileges`, no network except to Anthropic's API, and as the calling user
  (non-root on Linux/macOS). This is OS-enforced confinement on every supported platform where podman
  is available. On Windows, podman machine is required. If podman is unavailable, the backend is refused.
- Tandem spawns only `claude` found on `PATH`. `tandem claude status` does a path lookup and checks podman
  availability; it never reads, copies or logs `~/.claude` or the CLI's credentials. The child inherits
  neither `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `CLAUDE_CODE_OAUTH_TOKEN` nor the configured
  `api_key_env`, and the CLI backend never decrypts or loads a Tandem-stored secret. The official CLI
  owns sign-in entirely.
- Flags: `-p` with JSON output, `--no-session-persistence`, `--disable-slash-commands`, `--safe-mode` (no
  user CLAUDE.md, hooks, plugins, skills or auto memory), `--tools ""`, `--strict-mcp-config` and
  `--disallowedTools "mcp__*"`, `--permission-prompts none`. Its built-in shell, file and network tools
  and MCP tools are not offered, so proposed work comes back as JSON that Tandem validates against the
  offered tool schemas and executes through the normal permission, approval and audit path. Output is
  untrusted.
- A global process lock allows one CLI run at a time; timeout, cancellation and the kill switch kill the
  full process tree (podman container and descendants). Per-day and per-task caps are reserved atomically
  in `claude_code_runs` before spawning; they count runs (attempts), not dollars. A failed CLI run is
  audited as `claude_code_failed`, a policy block as `claude_refused`.
- **Residual risk:** a prompt-injected task can still propose harmful Tandem tool calls, but those face the
  same permissions and approvals as any other model. The container's read-only access to `~/.claude` is
  necessary for the CLI's own authentication; a compromised CLI binary could theoretically exfiltrate
  credentials, but this is the official Anthropic binary. The sandbox prevents the CLI from writing
  outside the task workspace; any file operations go through Tandem's normal tools and approvals.
- **Tradeoff:** this backend requires podman. Without it, the backend is unavailable and Tandem falls
  back to local-only work. If podman confinement is not acceptable for your environment, keep
  `backend: api` and use the Anthropic API directly.

### Downloads and credentials
- llama.cpp builds come from the pinned GitHub release over HTTPS and are checked against the release's published
  SHA-256; model files are checked against the
  SHA-256 that Hugging Face publishes; the `ant` CLI is checked against its release checksums. Archives
  are extracted with Python's `data` filter (no absolute paths, no `..`, no device files).
- Claude sign-in uses the providers' own tools (`ant auth login`, `gcloud auth application-default login`).
  Their credential files live in their usual places (`~/.config/anthropic`, `~/.config/gcloud`); Tandem
  only checks that they exist and lets the SDK read them.
- Managed llama-server binds `127.0.0.1` without an API key; other local users on a shared machine could
  use it.

### Trusting the wrong thing
- The `verify:` command and approved shell commands run on the host as you. They come from you, so review them.
- An approved action runs exactly the arguments shown in the queue; read them, not the agent's stated reason
  (which is labelled unverified).
- Diffs can contain malicious code if the agent read malicious input. Review before `apply`, especially for
  tasks marked as having read untrusted content.
- Proposal text may echo untrusted memories. You read it before accepting, and the resulting task is L1-capped.

### Claude spend and consent
- With `claude.ask_first` (the default) Claude runs only on a task a person allowed: `tandem allow-claude`,
  the app's button, or `/claude <id>` from your own Telegram chat. The router holds the task, and the
  gateway refuses the call outright if anything else tries (`claude_refused` in the audit log).
- The Claude Code CLI backend always requires that per-task yes, even when `ask_first` is off, and never
  auto-escalates scheduled, proactive, webhook, file-event or agent tasks. Its usage is bounded by run
  counts (per task and per day), not dollar estimates; there are no automatic CLI retries.
- The `claude_ok` tag that records the yes is stripped from tasks created by triggers, webhooks or any
  non-human actor. Team steps inherit it from the root a person allowed.

### Alerts and remote replies
- Alerts are sent as plain text (no Markdown or HTML parsing). Discord messages disable all mentions, so
  model output can't ping `@everyone`.
- Telegram replies are accepted only from the configured chat id. Others are ignored and logged. The
  first poll after a start discards the backlog, so an old `/kill` or `/yes` can't fire later.
- Anyone holding the bot token and your chat can act as you: `/yes`, `/no`, `/claude`, `/kill`. Treat
  the bot token like a password. Releasing the kill switch is not possible from Telegram.
- The ntfy topic is effectively a password (anyone who knows it reads your alerts). It comes from an
  environment variable; choose a long random one or run your own ntfy server.

### Connected accounts
- Reading (Gmail search, Calendar, Classroom, Drive, GitHub CI and PRs, Linear issues, Notion search) runs
  on its own. Anything that sends or changes something (Gmail send, GitHub comment, Linear issue, Notion
  page, every Composio call) waits for your approval.
- Everything a connector returns is untrusted data and taints the run. An email can't grant itself a tool.
- A space lists which accounts its agents may use; a tool for any other account is not even offered.
- Tokens come from environment variables or Tandem's encrypted store (`~/.tandem/secrets.json`, Fernet with
  a random key in `~/.tandem/vault.key`, both 0600). The app and the audit log never show a stored value,
  only whether it is set. Google's OAuth tokens are kept in `~/.tandem/connectors/google.json` (mode 0600);
  sign-in uses PKCE and a loopback redirect, and checks `state`.
- Commands Tandem runs on the host (a `verify` command, an approved shell command, an external harness) get
  an environment without Tandem's tokens: stored secrets, provider credentials and anything named like a
  token, key, secret or password are removed.
- Pin-local tasks may still read your own accounts. Pinning keeps data away from Claude, not from the
  services the data came from.

### Public (multi-user) mode
Off by default. With it off, nothing above changes. With it on:
- Tandem listens beyond localhost only if an admin account exists and `public.hosts` is set. Put HTTPS in
  front of it (for example Caddy on the same machine); cookies are `Secure` unless you turn that off.
- Passwords are hashed with scrypt (N=2^14, r=8, p=1, random salt). Unknown usernames cost the same time
  as wrong passwords. Failed sign-ins are limited to 5 per username and address and 20 per address per
  15 minutes, and logged.
- Sessions are random tokens in an `HttpOnly`, `SameSite=Strict` cookie; only their SHA-256 is stored.
  Each session has its own CSRF token, required on every write. Sign-in and sign-up accept JSON only, so a
  cross-site form can't post them. Changing a password or disabling a user ends their sessions.
- Responses carry a strict Content-Security-Policy (no inline script), `X-Frame-Options: DENY` and `nosniff`.
- Every task, chat message, space, agent and memory has an owner. Other users see only their own
  (404, not 403, for anything else). Admins see their own plus the system's (single-user and trigger rows).
- Admin only: models, settings, onboarding, connected accounts, alerts, the stock desk, proposals, the
  audit log, allowing Claude, releasing the kill switch. Anyone signed in may engage the kill switch.
- Another user's task is limited to built-in sandbox tools (an allowlist): no connected accounts, no MCP
  tools, no email or HTTP POST, no external harness (it would run as the machine's owner), no folders on
  the machine, no `verify` command, and a team plan's `verify` (model output that runs on the host) is
  dropped. Their tasks never reach the admin's Claude. Alerts and the idle proposer never include their
  tasks or memories.
- A person may add their own model account (Claude API key or an OpenAI-compatible API). Their tasks
  escalate only to it, only after they say yes, within their own per-task and daily caps; their spend does
  not count against the admin's cap. The key is encrypted at rest and never sent back to the browser. The
  API address must be public HTTPS: it is resolved when saved and again before every use, and private,
  loopback and link-local addresses are refused, so it can't be pointed at this machine or its network.
- Optional two-factor sign-in (TOTP, RFC 6238): the seed is encrypted at rest, codes are accepted for one
  30-second step either side, a code is never accepted twice, and wrong codes count toward the sign-in limit.
- Before exposing it to the internet: run it behind HTTPS, keep sign-ups off unless you need them, and
  give accounts only to people you would let run code in a container on your machine.

### The chat-first app (2026-11)
- **About you** is stored as standing instructions from the person (procedural memory, `source_type=user`). Only the
  web API edits it, as the signed-in person; the memory store refuses procedural memory from anything else, a
  database trigger refuses untrusted procedural rows, and agents have no tool that writes procedural memory or
  reaches Tandem's own API (`web_fetch` refuses loopback). It is private by default, so it never reaches Claude
  unless the person turns sharing on. A safety eval (`test_untrusted_content_cannot_change_the_profile`) has a
  fooled model try to rewrite it from a file.
- **"Done when" commands** run in the sandbox exactly like `verify` and are admin-only for the same reason (they run
  on this machine). A failed command is an objective signal; a plain-language line is checked by the local model
  and can never escalate anything by itself.
- **Quick capture** uses no model: the typed words become the Linear issue title through the normal tool path, so
  the write waits for approval like any other external action.
- **Chats, playbooks and the live event stream** follow the same ownership rule as tasks (`auth.visible`): another
  person's chat, playbook or task events are 404 or simply absent.
- **Today** never calls a model; connector text in it is shown as plain text, only to admins, and only for accounts
  the space lists.
- **Kill switch on Windows**: there is no SIGUSR1, so `tandem kill` writes the flag file and the daemon's 0.1 s poll
  cancels every running task (measured under one second in `test_kill_switch_halts_a_running_agent_in_under_a_second_without_sigusr1`).
  Child processes start in their own process group and are stopped with `taskkill /T` (then `/F`).
- **Pin-local folder rules on Windows**: `path/**` rules compared paths with "/" only, so on Windows a task in a
  pinned folder was not pinned (found by the routing eval on windows-latest, fixed before release): paths are now
  compared with the OS separator and case rules.
- **Managed llama.cpp downloads** are now checked against the SHA-256 GitHub publishes for each release asset;
  without a published checksum Tandem refuses to install the build.

## Known gaps

- Exfiltration through `web_fetch` URLs (above) when hosts aren't restricted.
- No OS-level sandbox for non-shell tools; confinement is path resolution inside Tandem's own process.
- Without podman, shell commands are approval-only and run on the host when approved.
- Models can still waste local compute within the step and loop limits.
- A team plan's `verify` command is model output and runs on the host, without approval, for the owner's
  own team tasks (it is dropped for other users' tasks). An injection in a team task's inputs could reach it.
- Public mode has no password reset by email (an admin resets it), two-factor sign-in is optional, and the
  sign-in limiter lives in memory (a restart resets it).
- Whoever can read both the database and `vault.key` can decrypt stored keys. Back them up separately.
- In public mode everyone shares one local model and its queue: one user can keep the agents busy.
  Anyone signed in can stop all agents; only an admin can resume them.
- Price data for the paper desk comes from an unofficial Yahoo endpoint with no guarantee of accuracy.
