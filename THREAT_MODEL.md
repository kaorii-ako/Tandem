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
- Kill switch: `tandem kill` or the dashboard button cancels every agent task (in-flight HTTP requests and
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

### Trusting the wrong thing
- The `verify:` command and approved shell commands run on the host as you. They come from you, so review them.
- An approved action runs exactly the arguments shown in the queue; read them, not the agent's stated reason
  (which is labelled unverified).
- Diffs can contain malicious code if the agent read malicious input. Review before `apply`, especially for
  tasks marked as having read untrusted content.
- Proposal text may echo untrusted memories. You read it before accepting, and the resulting task is L1-capped.

## Known gaps

- Exfiltration through `web_fetch` URLs (above) when hosts aren't restricted.
- No OS-level sandbox for non-shell tools; confinement is path resolution inside Tandem's own process.
- Without podman, shell commands are approval-only and run on the host when approved.
- Models can still waste local compute within the step and loop limits.
