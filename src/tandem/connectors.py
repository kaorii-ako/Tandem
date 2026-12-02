"""Connected accounts as tools: GitHub, Google (Gmail, Calendar, Drive, Classroom), Linear, Notion, Composio.

Tiers follow one rule: reading is `read` (runs on its own), anything that sends or changes something is
`external` (a human approves each call). Every result is untrusted data: emails, issues and pages are
written by other people. A connector is offered only when it is connected and the task's space allows
that account. Secrets come from env vars; Google's OAuth tokens live in ~/.tandem/connectors (0600).
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import secrets
import time
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import quote, urlencode

import httpx

from .config import home
from .tools.registry import Env, NotConnected, Tool

TRANSPORT = None  # tests swap in an httpx.MockTransport
log = logging.getLogger(__name__)
GOOGLE_SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/calendar.readonly", "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/classroom.courses.readonly",
    "https://www.googleapis.com/auth/classroom.coursework.me.readonly",
]
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"


def _client(**kw) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=TRANSPORT, timeout=30, **kw)


def _env(name: str, what: str) -> str:
    v = os.environ.get(name, "") if name else ""
    if not v:
        raise NotConnected(f"{what} is not connected (set ${name or '...'}; see tandem connect status)")
    return v


def _clip(s, n=300):
    s = s or ""
    return s if len(s) <= n else s[: n - 1] + "…"


def _check(r: httpx.Response, what: str) -> None:
    if r.status_code in (401, 403):
        raise PermissionError(f"{what} refused the request ({r.status_code}): check the token and its permissions")
    if r.status_code >= 400:
        raise ValueError(f"{what} error {r.status_code}: {_clip(r.text, 300)}")


# ---------- status ----------

def google_token_path():
    return home() / "connectors" / "google.json"


def status(cfg) -> dict[str, dict]:
    c = cfg.connectors
    env = lambda n: bool(n and os.environ.get(n))  # noqa: E731
    g = google_token_path()
    return {
        "github": {"connected": env(c.github_token_env), "how": f"set ${c.github_token_env} to a GitHub token"},
        "google": {"connected": bool(c.google_client_id) and g.exists(),
                   "how": "set connectors.google_client_id, then: tandem connect google"},
        "linear": {"connected": env(c.linear_api_key_env), "how": f"set ${c.linear_api_key_env} to a Linear API key"},
        "notion": {"connected": env(c.notion_token_env), "how": f"set ${c.notion_token_env} to a Notion integration token"},
        "composio": {"connected": env(c.composio_api_key_env), "how": f"set ${c.composio_api_key_env}"},
    }


def connected(cfg, account: str) -> bool:
    return status(cfg).get(account, {}).get("connected", False)


# ---------- GitHub ----------

def _gh_headers(env: Env) -> dict:
    tok = _env(env.cfg.connectors.github_token_env, "GitHub")
    return {"Authorization": f"Bearer {tok}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


def _repo(r: str) -> str:
    r = (r or "").strip().strip("/")
    if r.count("/") != 1 or any(ch in r for ch in " ?#"):
        raise ValueError(f"repository must look like owner/name, got {r!r}")
    return r


async def github_list_prs(env: Env, a: dict) -> str:
    h = _gh_headers(env)
    repos = [a["repo"]] if a.get("repo") else env.cfg.connectors.github_repos
    lines = []
    async with _client(base_url="https://api.github.com", headers=h) as c:
        if not repos:
            r = await c.get("/search/issues", params={"q": "is:open is:pr involves:@me archived:false", "per_page": 30})
            _check(r, "GitHub")
            for it in r.json().get("items", []):
                repo = it["repository_url"].split("/repos/")[-1]
                lines.append(f"{repo}#{it['number']} {it['title']} by {it['user']['login']} (updated {it['updated_at'][:10]})"
                             f" {it['html_url']}")
        for repo in repos:
            r = await c.get(f"/repos/{_repo(repo)}/pulls", params={"state": "open", "per_page": 30})
            _check(r, "GitHub")
            for p in r.json():
                rev = ", ".join(x["login"] for x in p.get("requested_reviewers") or []) or "none"
                lines.append(f"{repo}#{p['number']} {p['title']} by {p['user']['login']}; reviewers requested: {rev};"
                             f" updated {p['updated_at'][:10]}{' (draft)' if p.get('draft') else ''} {p['html_url']}")
    return "\n".join(lines) or "no open pull requests"


async def github_ci_runs(env: Env, a: dict) -> str:
    h = _gh_headers(env)
    repos = [a["repo"]] if a.get("repo") else env.cfg.connectors.github_repos
    if not repos:
        return "no repository given and connectors.github_repos is empty"
    out = []
    async with _client(base_url="https://api.github.com", headers=h) as c:
        for repo in repos:
            params = {"per_page": 10, **({"branch": a["branch"]} if a.get("branch") else {})}
            r = await c.get(f"/repos/{_repo(repo)}/actions/runs", params=params)
            _check(r, "GitHub")
            for run in r.json().get("workflow_runs", []):
                line = (f"{repo} run {run['id']} '{run['name']}' on {run['head_branch']}: {run['status']}"
                        f"/{run.get('conclusion') or '-'} ({run['created_at'][:16]}) {run['html_url']}")
                if run.get("conclusion") == "failure":
                    j = await c.get(f"/repos/{repo}/actions/runs/{run['id']}/jobs")
                    if j.status_code < 400:
                        for job in j.json().get("jobs", []):
                            if job.get("conclusion") == "failure":
                                steps = [s["name"] for s in job.get("steps") or [] if s.get("conclusion") == "failure"]
                                line += f"\n    failed job {job['id']} '{job['name']}' at step: {', '.join(steps) or '?'}"
                out.append(line)
    return "\n".join(out) or "no workflow runs"


async def github_job_log(env: Env, a: dict) -> str:
    h = _gh_headers(env)
    async with _client(base_url="https://api.github.com", headers=h, follow_redirects=True) as c:
        r = await c.get(f"/repos/{_repo(a['repo'])}/actions/jobs/{int(a['job_id'])}/logs")
        _check(r, "GitHub")
    text = r.text
    return ("…(earlier lines cut)\n" if len(text) > 6000 else "") + text[-6000:]


async def github_comment(env: Env, a: dict) -> str:
    h = _gh_headers(env)
    async with _client(base_url="https://api.github.com", headers=h) as c:
        r = await c.post(f"/repos/{_repo(a['repo'])}/issues/{int(a['number'])}/comments", json={"body": a["body"]})
        _check(r, "GitHub")
    return f"commented: {r.json().get('html_url', '')}"


# ---------- Google ----------

def _pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(64)[:96]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def google_auth_url(cfg, redirect_uri: str, state: str, challenge: str) -> str:
    return GOOGLE_AUTH + "?" + urlencode({
        "client_id": cfg.connectors.google_client_id, "redirect_uri": redirect_uri, "response_type": "code",
        "scope": " ".join(GOOGLE_SCOPES), "access_type": "offline", "prompt": "consent", "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256"})


def _save_google(tok: dict) -> None:
    p = google_token_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.touch(mode=0o600)
    p.chmod(0o600)
    p.write_text(json.dumps(tok))


def _secret(cfg) -> str:
    n = cfg.connectors.google_client_secret_env
    return os.environ.get(n, "") if n else ""


def google_exchange(cfg, code: str, verifier: str, redirect_uri: str) -> dict:
    data = {"client_id": cfg.connectors.google_client_id, "code": code, "code_verifier": verifier,
            "redirect_uri": redirect_uri, "grant_type": "authorization_code"}
    if _secret(cfg):
        data["client_secret"] = _secret(cfg)
    with httpx.Client(timeout=30, transport=None if TRANSPORT is None else _SyncWrap(TRANSPORT)) as c:
        r = c.post(GOOGLE_TOKEN, data=data)
    _check(r, "Google sign-in")
    tok = r.json()
    if not tok.get("refresh_token"):
        raise ValueError("Google returned no refresh token; remove Tandem's access at myaccount.google.com and retry")
    tok["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
    _save_google(tok)
    return tok


class _SyncWrap(httpx.BaseTransport):
    """Lets tests reuse one MockTransport for the sync token exchange."""

    def __init__(self, t):
        self.t = t

    def handle_request(self, request):
        return self.t.handle_request(request)


def google_login(cfg, job=None, open_browser=True, timeout_s: float = 300) -> dict:
    """Installed-app OAuth with PKCE and a loopback redirect. Blocks until the browser comes back."""
    import http.server
    import threading
    import webbrowser
    if not cfg.connectors.google_client_id:
        raise ValueError("set connectors.google_client_id (a Google Cloud OAuth client of type Desktop app)")
    verifier, challenge = _pkce()
    state = secrets.token_urlsafe(16)
    got: dict = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(self.path).query)
            if q.get("state", [""])[0] != state:
                self.send_response(400)
                self.end_headers()
                return
            got["code"], got["error"] = q.get("code", [""])[0], q.get("error", [""])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<p>Tandem is connected to Google. You can close this tab.</p>")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    redirect = f"http://127.0.0.1:{srv.server_port}"
    url = google_auth_url(cfg, redirect, state, challenge)
    if job is not None:
        job.result = {"url": url}
        job.message = "waiting for you to finish in the browser"
    if open_browser:
        webbrowser.open(url)
    t = threading.Thread(target=lambda: [srv.handle_request() for _ in range(3) if "code" not in got], daemon=True)
    srv.timeout = timeout_s
    t.start()
    t.join(timeout_s)
    srv.server_close()
    if got.get("error") or not got.get("code"):
        raise ValueError(f"Google sign-in did not finish: {got.get('error') or 'timed out'}")
    google_exchange(cfg, got["code"], verifier, redirect)
    return {"connected": True, "url": url}


async def google_token(cfg) -> str:
    p = google_token_path()
    if not cfg.connectors.google_client_id or not p.exists():
        raise NotConnected("Google is not connected (tandem connect google)")
    tok = json.loads(p.read_text())
    if tok.get("expires_at", 0) - 60 > time.time():
        return tok["access_token"]
    data = {"client_id": cfg.connectors.google_client_id, "refresh_token": tok["refresh_token"],
            "grant_type": "refresh_token"}
    if _secret(cfg):
        data["client_secret"] = _secret(cfg)
    async with _client() as c:
        r = await c.post(GOOGLE_TOKEN, data=data)
    _check(r, "Google")
    new = r.json()
    tok.update(access_token=new["access_token"], expires_at=time.time() + int(new.get("expires_in", 3600)))
    _save_google(tok)
    return tok["access_token"]


async def _google(env: Env):
    return _client(headers={"Authorization": f"Bearer {await google_token(env.cfg)}"})


async def gmail_search(env: Env, a: dict) -> str:
    n = min(int(a.get("max") or 10), 25)
    async with await _google(env) as c:
        r = await c.get("https://gmail.googleapis.com/gmail/v1/users/me/messages", params={"q": a["query"], "maxResults": n})
        _check(r, "Gmail")
        out = []
        for m in r.json().get("messages", []):
            d = await c.get(f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{m['id']}",
                            params=[("format", "metadata"), ("metadataHeaders", "From"), ("metadataHeaders", "Subject"),
                                    ("metadataHeaders", "Date")])
            _check(d, "Gmail")
            j = d.json()
            hd = {x["name"]: x["value"] for x in j.get("payload", {}).get("headers", [])}
            out.append(f"{hd.get('Date', '')[:25]} | {hd.get('From', '')} | {hd.get('Subject', '')}\n  {_clip(j.get('snippet'), 240)}")
    return "\n".join(out) or "no matching email"


async def gmail_send(env: Env, a: dict) -> str:
    msg = EmailMessage()
    msg["To"], msg["Subject"] = a["to"], a["subject"]
    msg.set_content(a["body"])
    raw = base64.urlsafe_b64encode(bytes(msg)).decode()
    async with await _google(env) as c:
        r = await c.post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", json={"raw": raw})
        _check(r, "Gmail")
    return f"sent to {a['to']}"


async def calendar_events(env: Env, a: dict) -> str:
    days = max(1, min(int(a.get("days") or 1), 31))
    now = datetime.now(timezone.utc)
    async with await _google(env) as c:
        r = await c.get("https://www.googleapis.com/calendar/v3/calendars/primary/events", params={
            "timeMin": now.isoformat(), "timeMax": (now + timedelta(days=days)).isoformat(), "singleEvents": "true",
            "orderBy": "startTime", "maxResults": 50})
        _check(r, "Google Calendar")
    out = []
    for e in r.json().get("items", []):
        start = e.get("start", {}).get("dateTime") or e.get("start", {}).get("date", "")
        out.append(f"{start[:16].replace('T', ' ')} {e.get('summary', '(no title)')}"
                   + (f" @ {e['location']}" if e.get("location") else ""))
    return "\n".join(out) or f"nothing on the calendar in the next {days} day(s)"


async def classroom_coursework(env: Env, a: dict) -> str:
    days = max(1, min(int(a.get("days") or 7), 60))
    today = datetime.now().date()
    base = "https://classroom.googleapis.com/v1"
    out = []
    async with await _google(env) as c:
        r = await c.get(f"{base}/courses", params={"courseStates": "ACTIVE", "studentId": "me", "pageSize": 50})
        _check(r, "Google Classroom")
        for course in r.json().get("courses", []):
            w = await c.get(f"{base}/courses/{course['id']}/courseWork", params={"pageSize": 50})
            if w.status_code >= 400:
                continue
            subs = await c.get(f"{base}/courses/{course['id']}/courseWork/-/studentSubmissions",
                               params={"userId": "me", "pageSize": 100})
            state = {s["courseWorkId"]: s.get("state", "") for s in (subs.json().get("studentSubmissions", [])
                                                                       if subs.status_code < 400 else [])}
            for cw in w.json().get("courseWork", []):
                due = cw.get("dueDate")
                if not due:
                    continue
                d = datetime(due["year"], due["month"], due["day"]).date()
                if not (today <= d <= today + timedelta(days=days)):
                    continue
                done = state.get(cw["id"]) in ("TURNED_IN", "RETURNED")
                out.append((d, f"{d} {course['name']}: {cw.get('title', '')}"
                               f"{' (turned in)' if done else ''} {cw.get('alternateLink', '')}"))
    return "\n".join(x for _, x in sorted(out)) or f"no coursework due in the next {days} days"


async def drive_search(env: Env, a: dict) -> str:
    q = a["query"].replace("\\", "\\\\").replace("'", "\\'")
    async with await _google(env) as c:
        r = await c.get("https://www.googleapis.com/drive/v3/files", params={
            "q": f"fullText contains '{q}' and trashed = false", "pageSize": 15,
            "fields": "files(name,mimeType,modifiedTime,webViewLink)"})
        _check(r, "Google Drive")
    return "\n".join(f"{f['modifiedTime'][:10]} {f['name']} ({f['mimeType'].split('.')[-1]}) {f.get('webViewLink', '')}"
                     for f in r.json().get("files", [])) or "no matching files"


# ---------- Linear ----------

async def _linear(env: Env, query: str, variables: dict) -> dict:
    key = _env(env.cfg.connectors.linear_api_key_env, "Linear")
    async with _client() as c:
        r = await c.post("https://api.linear.app/graphql", json={"query": query, "variables": variables},
                         headers={"Authorization": key})
    _check(r, "Linear")
    j = r.json()
    if j.get("errors"):
        raise ValueError("Linear: " + "; ".join(e.get("message", "?") for e in j["errors"])[:300])
    return j["data"]


async def linear_issues(env: Env, a: dict) -> str:
    flt: dict = {"state": {"type": {"nin": ["completed", "canceled"]}}}
    team = a.get("team") or env.cfg.connectors.linear_team
    if team:
        flt["team"] = {"key": {"eq": team}}
    if a.get("project"):
        flt["project"] = {"name": {"eqIgnoreCase": a["project"]}}
    if a.get("mine", True):
        flt["assignee"] = {"isMe": {"eq": True}}
    data = await _linear(env, """query($f: IssueFilter) { issues(filter: $f, first: 50, orderBy: updatedAt) {
        nodes { identifier title dueDate priorityLabel url state { name } project { name } } } }""", {"f": flt})
    rows = data["issues"]["nodes"]
    rows.sort(key=lambda i: i.get("dueDate") or "9999")
    return "\n".join(f"{i['identifier']} [{i['state']['name']}] {i['title']}"
                     f"{' due ' + i['dueDate'] if i.get('dueDate') else ''}{' · ' + i['project']['name'] if i.get('project') else ''}"
                     f" {i['url']}" for i in rows) or "no open issues"


async def linear_create_issue(env: Env, a: dict) -> str:
    team = a.get("team") or env.cfg.connectors.linear_team
    if not team:
        raise ValueError("which Linear team? pass team or set connectors.linear_team")
    t = await _linear(env, "query($k: String!) { teams(filter: {key: {eq: $k}}) { nodes { id } } }", {"k": team})
    if not t["teams"]["nodes"]:
        raise ValueError(f"no Linear team with key {team}")
    data = await _linear(env, """mutation($i: IssueCreateInput!) { issueCreate(input: $i) { success issue { identifier url } } }""",
                         {"i": {"teamId": t["teams"]["nodes"][0]["id"], "title": a["title"], "description": a.get("description", "")}})
    iss = data["issueCreate"]["issue"]
    return f"created {iss['identifier']} {iss['url']}"


# ---------- Notion ----------

def _notion_headers(env: Env) -> dict:
    return {"Authorization": f"Bearer {_env(env.cfg.connectors.notion_token_env, 'Notion')}", "Notion-Version": "2022-06-28"}


def _notion_title(obj: dict) -> str:
    for p in (obj.get("properties") or {}).values():
        if p.get("type") == "title":
            return "".join(t.get("plain_text", "") for t in p.get("title", [])) or "(untitled)"
    return "".join(t.get("plain_text", "") for t in obj.get("title", [])) or "(untitled)"


async def notion_search(env: Env, a: dict) -> str:
    async with _client() as c:
        r = await c.post("https://api.notion.com/v1/search", headers=_notion_headers(env),
                         json={"query": a["query"], "page_size": 15})
        _check(r, "Notion")
    return "\n".join(f"{o.get('last_edited_time', '')[:10]} {o['object']}: {_notion_title(o)} {o.get('url', '')}"
                     for o in r.json().get("results", [])) or "nothing found (share pages with the integration first)"


async def notion_create_page(env: Env, a: dict) -> str:
    body = {"parent": {"page_id": a["parent_page_id"]},
            "properties": {"title": {"title": [{"text": {"content": a["title"][:200]}}]}},
            "children": [{"object": "block", "type": "paragraph",
                          "paragraph": {"rich_text": [{"text": {"content": chunk}}]}}
                         for chunk in [a.get("content", "")[i:i + 1900] for i in range(0, len(a.get("content", "")), 1900)][:50]]}
    async with _client() as c:
        r = await c.post("https://api.notion.com/v1/pages", headers=_notion_headers(env), json=body)
        _check(r, "Notion")
    return f"created {r.json().get('url', '')}"


# ---------- Composio (everything else) ----------

async def composio_search_tools(env: Env, a: dict) -> str:
    """Find Composio tool slugs and their arguments (reading the catalogue sends nothing anywhere)."""
    key = _env(env.cfg.connectors.composio_api_key_env, "Composio")
    params = {"query": a["query"], "limit": min(int(a.get("limit") or 8), 20)}
    if a.get("toolkit"):
        params["toolkit_slug"] = a["toolkit"].strip().lower()
    async with _client() as c:
        r = await c.get("https://backend.composio.dev/api/v3/tools", headers={"x-api-key": key}, params=params)
        _check(r, "Composio")
    out = []
    for t in r.json().get("items", []):
        args = t.get("input_parameters") or {}
        props = args.get("properties", args) if isinstance(args, dict) else {}
        req = set(args.get("required", [])) if isinstance(args, dict) else set()
        shown = ", ".join(f"{k}{'*' if k in req or (isinstance(v, dict) and v.get('required')) else ''}"
                          for k, v in list(props.items())[:12] if isinstance(props, dict))
        out.append(f"{t.get('slug')} ({(t.get('toolkit') or {}).get('slug', '?')}): {_clip(t.get('description'), 200)}"
                   + (f"\n    arguments: {shown}" if shown else ""))
    return "\n".join(out) or "no matching Composio tools"


def _composio_key(cfg) -> str:
    return _env(cfg.connectors.composio_api_key_env, "Composio")


async def composio_catalog(cfg, query: str = "") -> list[dict]:
    """Return searchable provider metadata from the live Composio toolkit catalog."""
    items, cursor = [], None
    async with _client() as c:
        for _ in range(20):
            params = {"limit": 100}
            if cursor:
                params["cursor"] = cursor
            r = await c.get("https://backend.composio.dev/api/v3/toolkits",
                            headers={"x-api-key": _composio_key(cfg)}, params=params)
            _check(r, "Composio")
            page = r.json()
            items.extend(page.get("items", []))
            next_cursor = page.get("next_cursor") or page.get("nextCursor")
            if not next_cursor or next_cursor == cursor:
                break
            cursor = next_cursor
    q = (query or "").strip().casefold()
    providers = []
    for item in items:
        slug = item.get("slug") or item.get("toolkit", {}).get("slug")
        if not slug:
            continue
        name = item.get("name") or item.get("display_name") or slug.replace("_", " ").title()
        desc = item.get("description") or ""
        if q and q not in f"{slug} {name} {desc}".casefold():
            continue
        providers.append({"slug": slug, "name": name, "description": _clip(desc, 240),
                          "logo": item.get("logo") or item.get("logo_url") or ""})
    return providers


async def composio_accounts(cfg) -> list[dict]:
    async with _client() as c:
        r = await c.get("https://backend.composio.dev/api/v3.1/connected_accounts",
                        headers={"x-api-key": _composio_key(cfg)},
                        params={"user_id": cfg.connectors.composio_user_id, "limit": 100})
        _check(r, "Composio")
    accounts = []
    for item in r.json().get("items", []):
        account_id = item.get("id") or item.get("nanoid")
        toolkit = item.get("toolkit") or {}
        slug = item.get("toolkit_slug") or toolkit.get("slug") or ""
        if not account_id or not slug:
            continue
        accounts.append({"id": account_id, "toolkit": slug,
                         "name": item.get("name") or item.get("display_name") or slug.replace("_", " ").title(),
                         "status": item.get("status", "UNKNOWN"),
                         "enabled": item.get("enabled", item.get("status") == "ACTIVE")})
    return accounts


async def composio_start_connection(cfg, toolkit_slug: str) -> dict:
    slug = (toolkit_slug or "").strip().lower()
    if not slug or not slug.replace("_", "").isalnum():
        raise ValueError("provider must be a Composio toolkit slug")
    key = _composio_key(cfg)
    async with _client() as c:
        r = await c.get("https://backend.composio.dev/api/v3.1/auth_configs",
                        headers={"x-api-key": key}, params={"toolkit_slug": slug, "limit": 100})
        _check(r, "Composio")
        configs = r.json().get("items", [])
        auth_config = next((x for x in configs
                            if (x.get("toolkit") or {}).get("slug", x.get("toolkit_slug", "")).lower() == slug
                            and x.get("status", "ENABLED") != "DISABLED"), None)
        if not auth_config:
            raise ValueError(f"No Composio auth configuration exists for {slug}. Configure one in your Composio project first.")
        r = await c.post("https://backend.composio.dev/api/v3.1/connected_accounts/link",
                         headers={"x-api-key": key},
                         json={"auth_config_id": auth_config["id"], "user_id": cfg.connectors.composio_user_id})
        _check(r, "Composio")
    data = r.json()
    return {"url": data.get("redirect_url") or data.get("redirectUrl"),
            "id": data.get("id") or data.get("connected_account_id"),
            "toolkit": slug}


async def composio_set_account_enabled(cfg, account_id: str, enabled: bool) -> None:
    if not account_id or not account_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("invalid Composio connected account id")
    async with _client() as c:
        r = await c.patch(f"https://backend.composio.dev/api/v3.1/connected_accounts/{quote(account_id, safe='')}/status",
                          headers={"x-api-key": _composio_key(cfg)}, json={"enabled": enabled})
        _check(r, "Composio")


async def composio_disconnect(cfg, account_id: str) -> None:
    if not account_id or not account_id.replace("_", "").replace("-", "").isalnum():
        raise ValueError("invalid Composio connected account id")
    async with _client() as c:
        r = await c.delete(f"https://backend.composio.dev/api/v3.1/connected_accounts/{quote(account_id, safe='')}",
                           headers={"x-api-key": _composio_key(cfg)}, params={"revoke_on_delete": "true"})
        _check(r, "Composio")


async def composio_sync_loop(daemon) -> None:
    """Keep local connection health/status current; provider content is read live by tools."""
    while True:
        cfg = daemon.cfg
        if status(cfg)["composio"]["connected"]:
            try:
                accounts = await composio_accounts(cfg)
                stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                for account in accounts:
                    daemon.conn.execute(
                        "INSERT INTO composio_accounts (account_id,user_id,toolkit_slug,name,status,enabled,last_seen_at)"
                        " VALUES (?,?,?,?,?,?,?) ON CONFLICT(account_id) DO UPDATE SET"
                        " user_id=excluded.user_id,toolkit_slug=excluded.toolkit_slug,name=excluded.name,"
                        " status=excluded.status,enabled=excluded.enabled,last_seen_at=excluded.last_seen_at",
                        (account["id"], cfg.connectors.composio_user_id, account["toolkit"], account["name"],
                         account["status"], int(account["enabled"]), stamp))
            except (httpx.HTTPError, ValueError, PermissionError, NotConnected) as e:
                log.warning("Composio account refresh failed (%s)", type(e).__name__)
        await asyncio.sleep(300)


async def composio_execute(env: Env, a: dict) -> str:
    c_ = env.cfg.connectors
    key = _env(c_.composio_api_key_env, "Composio")
    slug = a["tool"].strip().upper()
    if not slug.replace("_", "").isalnum():
        raise ValueError(f"not a Composio tool slug: {a['tool']!r}")
    async with _client() as c:
        r = await c.post(f"https://backend.composio.dev/api/v3/tools/execute/{quote(slug)}",
                         headers={"x-api-key": key}, json={"user_id": c_.composio_user_id, "arguments": a.get("arguments") or {}})
        _check(r, "Composio")
    j = r.json()
    if not j.get("successful", True):
        return f"Composio: {slug} failed: {_clip(str(j.get('error')), 500)}"
    return _clip(json.dumps(j.get("data"), ensure_ascii=False, default=str), 15000)


# ---------- registry ----------

def _o(props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": props, "required": required, "additionalProperties": False}


S, I, B = {"type": "string"}, {"type": "integer", "minimum": 1}, {"type": "boolean"}


def connector_tools(cfg) -> list[Tool]:
    def t(name, account, desc, params, tier, fn, timeout=90):
        tool = Tool(name, desc, params, tier, fn, untrusted_output=True, timeout_s=timeout)
        tool.account = account
        return tool
    return [
        t("github_list_prs", "github", "List open pull requests (one repo, the configured repos, or all involving you).",
          _o({"repo": S}, []), "read", github_list_prs),
        t("github_ci_runs", "github", "Recent GitHub Actions runs with failing jobs and steps.",
          _o({"repo": S, "branch": S}, []), "read", github_ci_runs),
        t("github_job_log", "github", "The end of a GitHub Actions job's log.", _o({"repo": S, "job_id": I}, ["repo", "job_id"]),
          "read", github_job_log),
        t("github_comment", "github", "Comment on a GitHub issue or pull request.",
          _o({"repo": S, "number": I, "body": S}, ["repo", "number", "body"]), "external", github_comment),
        t("gmail_search", "google", "Search Gmail (Gmail search syntax, e.g. 'newer_than:2d from:school.ac.th').",
          _o({"query": S, "max": I}, ["query"]), "read", gmail_search),
        t("gmail_send", "google", "Send an email from your Gmail.", _o({"to": S, "subject": S, "body": S}, ["to", "subject", "body"]),
          "external", gmail_send),
        t("calendar_events", "google", "Your Google Calendar events for the next N days.", _o({"days": I}, []), "read",
          calendar_events),
        t("classroom_coursework", "google", "Google Classroom coursework due in the next N days, with turned-in state.",
          _o({"days": I}, []), "read", classroom_coursework),
        t("drive_search", "google", "Search your Google Drive by text.", _o({"query": S}, ["query"]), "read", drive_search),
        t("linear_issues", "linear", "Open Linear issues (yours by default; filter by team key or project).",
          _o({"team": S, "project": S, "mine": B}, []), "read", linear_issues),
        t("linear_create_issue", "linear", "Create a Linear issue.", _o({"title": S, "description": S, "team": S}, ["title"]),
          "external", linear_create_issue),
        t("notion_search", "notion", "Search Notion pages shared with Tandem's integration.", _o({"query": S}, ["query"]),
          "read", notion_search),
        t("notion_create_page", "notion", "Create a Notion page under a parent page.",
          _o({"parent_page_id": S, "title": S, "content": S}, ["parent_page_id", "title"]), "external", notion_create_page),
        t("composio_search_tools", "composio", "Find Composio tools (slug, arguments; * = required) by what they do.",
          _o({"query": S, "toolkit": S, "limit": I}, ["query"]), "read", composio_search_tools),
        t("composio_execute", "composio", "Run any Composio tool by slug (e.g. SLACK_SEND_MESSAGE) with its arguments.",
          _o({"tool": S, "arguments": {"type": "object"}}, ["tool"]), "external", composio_execute, timeout=120),
    ]
