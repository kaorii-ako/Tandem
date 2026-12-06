"""tandem.yaml -> validated Config. Secrets never live here: only env var *names*."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, field_validator

Level = Literal["L0", "L1"]
Tier = Literal["read", "sandbox_write", "external"]


def _on_windows() -> bool:
    return os.name == "nt"


def home() -> Path:
    """Tandem's state dir: TANDEM_HOME, else %APPDATA%\\Tandem on Windows, else ~/.tandem.
    Read on every call so tests can point TANDEM_HOME elsewhere."""
    if os.environ.get("TANDEM_HOME"):
        return Path(os.environ["TANDEM_HOME"]).expanduser()
    if _on_windows():
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / "Tandem"
    return Path("~/.tandem").expanduser()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LocalCfg(Strict):
    provider: str = "ollama"  # any name in system/providers.py, or "custom"
    base_url: str = "http://127.0.0.1:11434/v1"
    model: str = ""
    embed_model: str = ""
    embed_base_url: str = ""  # defaults to base_url; managed llama.cpp serves embeddings on its own port
    embed_dim: int = 768
    api_key_env: str = ""  # most local servers need no key
    timeout_s: float = 600
    max_tokens: int = 8192  # thinking models spend tokens reasoning before they answer
    thinking: bool = True  # False asks servers that support it to skip the reasoning phase
    # Tandem-managed llama.cpp (provider: llamacpp, managed: true)
    managed: bool = False
    gguf: str = ""  # model file (path or a name in ~/.tandem/models)
    embed_gguf: str = ""
    port: int = 8080
    embed_port: int = 8081
    ctx: int = 32768
    gpu_layers: int | None = None  # None = llama.cpp fits layers and MoE experts to your VRAM
    cpu_moe: bool = False


class Price(Strict):
    in_per_mtok: float
    out_per_mtok: float


class ClaudeCfg(Strict):
    backend: Literal["api", "claude_code"] = "api"
    # api_key: $api_key_env | account: Anthropic account sign-in (browser; Google sign-in works) via `ant auth login`
    # google_cloud: Claude on Google Cloud (Anthropic managed), Google sign-in via gcloud | vertex: Vertex AI
    auth: Literal["api_key", "account", "google_cloud", "vertex"] = "api_key"
    api_key_env: str = "ANTHROPIC_API_KEY"
    profile: str = ""  # ant profile for auth=account ("" = the active one)
    gcp_project: str = ""
    gcp_workspace_id: str = ""  # google_cloud only
    gcp_region: str = "global"  # vertex region
    planner: str = ""  # model names come from config only, never from code
    reviewer: str = ""
    worker: str = ""
    effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium"
    max_tokens: int = 8000
    prices: dict[str, Price] = {}
    timeout_s: float = 600
    # True: Claude is used only for a task a human allowed (`tandem allow-claude <id>`, the app, or a DM reply).
    ask_first: bool = True
    max_daily_runs: int = 10
    max_runs_per_task: int = 1

    @field_validator("max_daily_runs", "max_runs_per_task")
    @classmethod
    def positive_run_cap(cls, value: int) -> int:
        if value < 1:
            raise ValueError("Claude Code run caps must be at least one")
        return value


class Budget(Strict):
    daily_usd: float = 2.0
    per_task_usd: float = 0.5


class Limits(Strict):
    max_steps: int = 40
    max_local_retries: int = 1
    approval_timeout_s: float = 86400
    tool_output_chars: int = 20000


class Match(Strict):
    tags: list[str] = []
    paths: list[str] = []


class RouterCfg(Strict):
    pin_local: Match = Match(tags=["private"])
    force_claude: Match = Match(tags=["planning", "multi_file_change"])
    review: Match = Match(tags=["review"])


class AutonomyRule(Strict):
    path: str
    level: Level = "L0"
    tools: list[str] = []  # empty = every tool the level allows


class SandboxCfg(Strict):
    shell: Literal["podman", "none"] = "podman"
    image: str = "docker.io/library/python:3.12-slim"


class WebCfg(Strict):
    allow_domains: list[str] = []  # empty = any domain
    max_bytes: int = 500_000


class EmailCfg(Strict):
    smtp_host: str = ""  # empty = write .eml files to ~/.tandem/outbox
    smtp_port: int = 587
    username_env: str = ""
    password_env: str = ""
    from_addr: str = ""


class TaskTemplate(Strict):
    title: str
    spec: str
    scope_dir: str | None = None
    tags: list[str] = []
    verify: str | None = None


class Schedule(Strict):
    name: str
    cron: str
    task: TaskTemplate


class Watch(Strict):
    name: str
    path: str
    glob: str = "*"
    interval_s: float = 5
    task: TaskTemplate


class Webhook(Strict):
    name: str
    token_env: str
    task: TaskTemplate


class ProactiveCfg(Strict):
    enabled: bool = False
    idle_minutes: float = 30
    max_per_day: int = 5
    max_pending: int = 10
    # local time; ideas and agent reports are kept (they show in the app) but not sent as alerts. "" = none
    quiet_hours: str = "22:00-08:00"

    @staticmethod
    def check_quiet(v: str) -> str:
        import re
        v = (v or "").strip()
        if v and not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("quiet hours look like 22:00-08:00 (or leave them empty)")
        return v

    @field_validator("quiet_hours")
    @classmethod
    def _quiet(cls, v):
        return cls.check_quiet(v)

    def quiet_now(self, t=None) -> bool:
        from datetime import datetime
        if not self.quiet_hours:
            return False
        t = t or datetime.now()
        a, b = self.quiet_hours.split("-")
        now_m = t.hour * 60 + t.minute
        am = int(a[:2]) * 60 + int(a[3:])
        bm = int(b[:2]) * 60 + int(b[3:])
        return am <= now_m < bm if am <= bm else (now_m >= am or now_m < bm)


class MemoryCfg(Strict):
    consolidate_cron: str = "0 3 * * *"
    decay: float = 0.95
    summarize_after_days: int = 7


class McpServer(Strict):
    name: str
    command: str
    args: list[str] = []
    env: dict[str, str] = {}
    tiers: dict[str, Tier] = {}  # unlisted MCP tools are 'external' (always approval)


class HarnessCfg(Strict):
    """Who drives the local model on rungs 1-2. Claude (rung 3) always uses Tandem's own loop, so spend caps hold."""
    local: Literal["builtin", "pi", "opencode", "codex"] = "builtin"
    isolation: Literal["podman", "host"] = "podman"  # podman: the harness sees only the sandbox copy
    shell: bool = False  # give the harness a shell tool (always needs approval: it can reach the network)
    timeout_s: float = 1800
    pi_image: str = "localhost/tandem-pi:latest"


class NotifyCfg(Strict):
    """Alerts by DM. Tokens and the ntfy topic (anyone who knows it can read it) come from env vars."""
    discord_token_env: str = "TANDEM_DISCORD_BOT_TOKEN"  # the bot must share a server with you to DM you
    discord_user_id: str = ""
    telegram_token_env: str = "TANDEM_TELEGRAM_BOT_TOKEN"
    telegram_chat_id: str = ""  # where alerts go, and the only chat whose replies (/yes, /claude...) count
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic_env: str = "TANDEM_NTFY_TOPIC"
    events: list[Literal["failed", "held", "claude", "approval", "watchdog", "notify"]] = [
        "failed", "held", "claude", "approval", "watchdog", "notify"]
    dedupe_minutes: float = 30


class WatchdogCfg(Strict):
    enabled: bool = True
    interval_s: float = 300
    min_free_disk_gb: float = 5
    min_free_mem_pct: float = 5
    stuck_minutes: float = 45  # a running task with no model or tool message for this long
    check_model: bool = True
    restart_model: bool = True  # managed llama.cpp only
    systemd_units: bool = True  # failed `systemctl --user` units


class StocksCfg(Strict):
    """Watchlist alerts and a paper-trading simulator. Delayed free prices; no brokerage, no real money."""
    enabled: bool = False
    benchmark: str = "SPY"  # market condition: scales how much risk new trades take
    starting_cash: float = 100_000
    risk_pct: float = 0.75  # of equity per trade at full exposure (the styles use roughly 0.5-1%)
    stop_pct: float = 3.0  # widest stop; the day's low is used when it is tighter
    partial_r: float = 3.0  # sell a third here
    max_positions: int = 6
    max_position_pct: float = 25
    extended_pct: float = 30  # this far above the 50-day SMA counts as very extended
    allow_shorts: bool = False  # paper-short very extended stocks that close back under the 10 EMA (half size)
    min_adr_pct: float = 3.0  # skip names that don't move enough for this style
    daily_after: str = "16:20"  # New York time; the daily run uses that day's closing bar
    alerts_every_min: float = 15  # price alert and news checks during US market hours
    news: bool = True

    @field_validator("risk_pct")
    @classmethod
    def _risk(cls, v):
        if not 0 < v <= 2:
            raise ValueError("risk_pct must be above 0 and at most 2 (% of equity per trade)")
        return v


class ConnectorsCfg(Strict):
    """Accounts agents can use. Secrets are env var names; Google tokens are kept in ~/.tandem/connectors."""
    github_token_env: str = "GITHUB_TOKEN"
    github_repos: list[str] = []  # owner/name; empty = pull requests involving you, everywhere
    google_client_id: str = ""  # a Google Cloud OAuth client of type "Desktop app" (you create it)
    google_client_secret_env: str = "TANDEM_GOOGLE_CLIENT_SECRET"  # Desktop clients' secret is non-confidential
    linear_api_key_env: str = "LINEAR_API_KEY"
    linear_team: str = ""  # team key, e.g. KAO
    notion_token_env: str = "NOTION_TOKEN"
    composio_api_key_env: str = "COMPOSIO_API_KEY"
    composio_user_id: str = "default"


class PublicCfg(Strict):
    """Multi-user mode over a network. Off: localhost only, one user, the per-install token."""
    enabled: bool = False
    bind: str = "0.0.0.0"
    hosts: list[str] = []  # names people use to reach it (Host header check), e.g. tandem.example.com
    allow_signup: bool = False  # off: admins add people with `tandem user add`
    session_days: float = 14
    secure_cookies: bool = True  # serve it over HTTPS (a reverse proxy such as Caddy) when public


class DesktopCfg(Strict):
    enabled: bool = False  # screenshots, mouse and keyboard; each action still needs a human yes


class DaemonCfg(Strict):
    concurrency: int = 2
    port: int = 7777
    keep_awake: bool = True  # block sleep while a task runs


class UpdatesCfg(Strict):
    """Updates from GitHub Releases. auto: install when Tandem is idle; ask: show a card; off: never check."""
    mode: Literal["auto", "ask", "off"] = "auto"
    channel: Literal["stable", "beta"] = "stable"  # beta: pre-releases too
    check_hours: float = 6


class Config(Strict):
    local: LocalCfg = LocalCfg()
    claude: ClaudeCfg = ClaudeCfg()
    budget: Budget = Budget()
    limits: Limits = Limits()
    router: RouterCfg = RouterCfg()
    autonomy: list[AutonomyRule] = []
    sandbox: SandboxCfg = SandboxCfg()
    web: WebCfg = WebCfg()
    email: EmailCfg = EmailCfg()
    schedules: list[Schedule] = []
    watches: list[Watch] = []
    webhooks: list[Webhook] = []
    proactive: ProactiveCfg = ProactiveCfg()
    memory: MemoryCfg = MemoryCfg()
    mcp_servers: list[McpServer] = []
    harness: HarnessCfg = HarnessCfg()
    notify: NotifyCfg = NotifyCfg()
    watchdog: WatchdogCfg = WatchdogCfg()
    stocks: StocksCfg = StocksCfg()
    connectors: ConnectorsCfg = ConnectorsCfg()
    public: PublicCfg = PublicCfg()
    daemon: DaemonCfg = DaemonCfg()
    desktop: DesktopCfg = DesktopCfg()
    updates: UpdatesCfg = UpdatesCfg()

    @property
    def configured(self) -> bool:
        return bool(self.local.model)


class Problem(Exception):
    """Something the user can fix (a broken settings file, a database from a newer Tandem); the text says how."""


def config_path() -> Path:
    return Path(os.environ.get("TANDEM_CONFIG", home() / "tandem.yaml")).expanduser()


def load(path: Path | None = None) -> Config:
    path = path or config_path()
    if not path.exists():
        return Config()
    try:
        return Config.model_validate(yaml.safe_load(path.read_text()) or {})
    except (yaml.YAMLError, ValueError) as e:  # pydantic's ValidationError is a ValueError
        first = str(e).strip().splitlines()
        if len(first) > 2 and "validation error" in first[0]:  # pydantic: "<field>" then "<what> [type=...]"
            detail = f"{first[1].strip()}: {first[2].split('[')[0].strip()}".replace("Extra inputs are not permitted", "not a setting Tandem knows")
        else:
            detail = " ".join(x.strip() for x in first[:2])
        backup = path.with_suffix(".yaml.bak")
        fix = (f"Fix that line, or put back the previous settings: copy {backup} over it."
               if backup.exists() else "Fix that line, or delete the file to start setup again.")
        raise Problem(f"Tandem's settings file {path} has a problem ({detail[:200]}). {fix}") from None


def save(cfg: Config, path: Path | None = None) -> Path:
    """Write config, keeping the previous file as .bak (reversible)."""
    path = path or config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.with_suffix(".yaml.bak").write_text(path.read_text())
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(dump(cfg))
    os.replace(tmp, path)  # a crash or a full disk mid-write leaves the old file, not half a file
    return path


def dump(cfg: Config) -> str:
    return yaml.safe_dump(cfg.model_dump(exclude_defaults=True), sort_keys=False)
