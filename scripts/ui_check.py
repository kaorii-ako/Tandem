"""Dev only (not shipped): drive the real app in Chromium and fail on anything wrong.

    .venv/bin/pip install playwright        # browsers: uses the system Chromium at /opt/pw-browsers if present
    .venv/bin/python scripts/ui_check.py    # screenshots go to ui-shots/ (gitignored)

For each width (1440, 1024, 380: the app window's minimum) and theme (dark, light) it opens the app on demo data (scripts/demo_server.py,
fake model, no network), visits every screen, and fails on: a console error, an uncaught exception, a failed
request to /api, horizontal overflow, or a serious/critical axe-core issue. It then walks the critical flows
once and checks the results in the page and against the API.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parent.parent
SHOTS = ROOT / "ui-shots"
CACHE = ROOT / "scripts" / ".cache"
SCRATCH = Path(os.environ.get("UI_CHECK_HOME", "/tmp/tandem-ui-check"))
CHROMIUM = os.environ.get("CHROMIUM", "/opt/pw-browsers/chromium")
VIEWPORTS = [(1440, 900), (1024, 768), (380, 844)]
THEMES = ["dark", "light"]
PROBLEMS: list[str] = []
SHOTS_TAKEN: list[str] = []


def axe_source() -> str:
    p = Path(os.environ.get("AXE_JS", CACHE / "axe.min.js"))
    if not p.exists():  # fetch the npm package once into the dev cache (needs npm and the registry)
        CACHE.mkdir(parents=True, exist_ok=True)
        subprocess.run(["npm", "pack", "axe-core@4.10.2", "-q"], cwd=CACHE, check=True, capture_output=True)
        subprocess.run(["tar", "xzf", "axe-core-4.10.2.tgz"], cwd=CACHE, check=True)
        shutil.copy(CACHE / "package" / "axe.min.js", p)
    return p.read_text()


class Server:
    def __init__(self, name: str, port: int, *flags: str):
        self.home = SCRATCH / name
        self.port = port
        log = open(SCRATCH / f"{name}.log", "w")
        self.proc = subprocess.Popen([sys.executable, str(ROOT / "scripts" / "demo_server.py"), "--home", str(self.home),
                                      "--port", str(port), *flags], stdout=log, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                urllib.request.urlopen(f"{self.url}/api/auth/me", timeout=1)
                break
            except urllib.error.HTTPError:  # answering (401 until signed in) is enough
                break
            except Exception:
                time.sleep(0.2)
        else:
            raise SystemExit(f"{name} server didn't start; see {SCRATCH / (name + '.log')}")

    @property
    def url(self):
        return f"http://127.0.0.1:{self.port}"

    @property
    def headers(self):
        return {"X-Tandem-Token": (self.home / "token").read_text().strip()}

    def api(self, path, body=None):
        tok = (self.home / "token").read_text().strip()
        req = urllib.request.Request(self.url + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Tandem-Token": tok, "Content-Type": "application/json"},
                                     method="GET" if body is None else "POST")
        return json.loads(urllib.request.urlopen(req, timeout=10).read())

    def stop(self):
        self.proc.terminate()
        self.proc.wait(10)


def sign_in(ctx, *servers: Server):
    """Local reads need the install token now; send each test server its own, the way the app window's cookie does."""
    def add(route):
        port = int(route.request.url.split(":")[2].split("/")[0])
        srv = next((x for x in servers if x.port == port), None)
        extra = srv.headers if srv and (srv.home / "token").exists() else {}
        route.continue_(headers={**route.request.headers, **extra})
    ctx.route("http://127.0.0.1:*/**", add)


def problem(msg: str):
    print("  FAIL", msg)
    PROBLEMS.append(msg)


def watch(page: Page, label: list):
    def console(m):
        if m.type == "error":
            problem(f"[{label[0]}] console error: {m.text[:300]}")
    page.on("console", console)
    page.on("pageerror", lambda e: problem(f"[{label[0]}] uncaught: {str(e)[:300]}"))
    # ERR_ABORTED: the browser cancelled a request because the test navigated away; not a failure of the app
    page.on("requestfailed", lambda r: "/api/" in r.url and "/api/events" not in r.url and "ERR_ABORTED" not in (r.failure or "")
            and problem(f"[{label[0]}] request failed: {r.method} {r.url} {r.failure}"))
    page.on("response", lambda r: "/api/" in r.url and r.status >= 400
            and problem(f"[{label[0]}] {r.status} from {r.request.method} {r.url}"))


def check(page: Page, name: str, axe: str, full: bool = False):
    page.wait_for_timeout(250)
    ow = page.evaluate("document.scrollingElement.scrollWidth - innerWidth")
    if ow > 0:
        problem(f"[{name}] horizontal overflow by {ow}px")
    # anything inside an open dialog must fit too
    wide = page.evaluate("""[...document.querySelectorAll('dialog[open] *, .popover *')].filter(e => {
        const r = e.getBoundingClientRect(); return r.width && (r.right > innerWidth + 1 || r.left < -1) && getComputedStyle(e).position !== 'fixed'
          && !e.closest('pre, .audit, .chart, table, .slash, .mdpre, .diff') }).slice(0,3).map(e => e.tagName + '.' + e.className)""")
    if wide:
        problem(f"[{name}] content wider than the screen: {wide}")
    if page.viewport_size["width"] <= 400:  # phones: every visible control is at least 44x44 (WCAG 2.5.5)
        small = page.evaluate("""[...document.querySelectorAll('button, a[href], select, input:not([type=hidden]), summary, [role=option]')]
            .filter(e => { const r = e.getBoundingClientRect(); const cs = getComputedStyle(e);
              return r.width && r.height && cs.visibility !== 'hidden' && !e.closest('[hidden], details:not([open]) > :not(summary)')
                && !e.closest('pre, .md p a, .md li a, .audit, .sindex, .route, .legend, .ladder, .dated')
                && !(e.matches('input[type=checkbox], input[type=radio]') && e.closest('label') && e.closest('label').getBoundingClientRect().height >= 43.5)
                && (r.height < 43.5 || r.width < 43.5) && !(e.matches('.linkish, input, select') && r.height >= 43.5) })
            .slice(0, 4).map(e => (e.getAttribute('aria-label') || e.textContent || e.tagName).trim().slice(0, 30) + ' ' +
              Math.round(e.getBoundingClientRect().width) + 'x' + Math.round(e.getBoundingClientRect().height))""")
        if small:
            problem(f"[{name}] tap targets under 44px: {small}")
    page.evaluate(axe)
    res = page.evaluate("""async () => (await axe.run(document, {runOnly: {type: 'tag', values: ['wcag2a','wcag2aa','wcag21a','wcag21aa']}}))
        .violations.filter(v => ['serious','critical'].includes(v.impact)).map(v => v.id + ': ' + v.help + ' -> ' + v.nodes.slice(0,3).map(n => n.target.join(' ')).join(' | '))""")
    for v in res:
        problem(f"[{name}] axe {v}")
    path = SHOTS / f"{name}.png"
    page.screenshot(path=str(path), full_page=full)
    SHOTS_TAKEN.append(path.name)


def threads(s: Server) -> dict[str, str]:
    return {t["title"]: t["id"] for t in s.api("/api/threads?limit=50")["threads"]}


def spaces(s: Server) -> dict[str, str]:
    return {x["name"]: x["id"] for x in s.api("/api/spaces")["spaces"]}


def open_app(page: Page, s: Server, hash_: str = "#chat"):
    page.goto(f"{s.url}/app{hash_}")
    page.wait_for_selector("#composer")
    page.wait_for_timeout(600)


def set_space(page: Page, n: int):
    page.keyboard.press(f"Control+{n}")
    page.wait_for_timeout(700)


def screens(p, s: Server, off: Server, onb: Server, pub: Server, axe: str):
    th = threads(s)
    for w, hgt in VIEWPORTS:
        for theme in THEMES:
            tag = f"{w}-{theme}"
            if os.environ.get("VIEWS") and tag not in os.environ["VIEWS"].split(","):
                continue
            print(f"screens {tag}")
            label = [tag]
            ctx = p.chromium.launch(executable_path=CHROMIUM).new_context(
                viewport={"width": w, "height": hgt}, color_scheme=theme, bypass_csp=True, device_scale_factor=1)
            sign_in(ctx, s, off, onb)  # not pub: there the header is the session's CSRF token
            page = ctx.new_page()
            watch(page, label)
            # empty state, per space kind
            for n, kind in ((1, "life"), (2, "dev"), (3, "stocks")):
                label[0] = f"{tag}-today-{kind}"
                open_app(page, s, "#chat")
                page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
                set_space(page, n)
                page.wait_for_selector(".today", timeout=5000)
                check(page, label[0], axe)
            label[0] = f"{tag}-empty-general"
            page.evaluate("localStorage.removeItem('tandem.space')")
            open_app(page, s, "#chat")
            page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
            check(page, label[0], axe)
            # chats with cards
            for title, name in (("Add a --fast flag to the CLI", "dev-changes"), ("Email Mr. Lee about lab partners", "approval"),
                                ("Plan the robotics fundraiser budget", "held-for-claude"), ("Stocks reports", "stocks-summary")):
                label[0] = f"{tag}-{name}"
                open_app(page, s, f"#chat/{th[title]}")
                page.wait_for_selector(".reply, .card", timeout=5000)
                if name == "dev-changes":
                    page.locator(".changes button:has-text('Review')").first.click()
                    page.wait_for_selector(".dfile")
                    page.locator(".changes").first.evaluate("e => e.scrollIntoView({block: 'start'})")
                    page.evaluate("scrollBy(0, -70)")
                check(page, label[0], axe)
            # /analyze in a Stocks chat
            label[0] = f"{tag}-analyze"
            open_app(page, s, "#chat")
            page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
            set_space(page, 3)
            page.fill("#msg", "/analyze NVDA")
            page.keyboard.press("Enter")
            page.wait_for_selector(".analysis .chart", timeout=8000)
            page.locator(".analysis").evaluate("e => e.scrollIntoView({block: 'start'})")
            page.evaluate("scrollBy(0, -70)")
            check(page, label[0], axe)
            # Activity
            label[0] = f"{tag}-activity"
            open_app(page, s, "#activity")
            page.wait_for_selector("#sheet[open] .trow", timeout=5000)
            check(page, label[0], axe)
            # Settings: every section
            open_app(page, s, "#settings")
            page.wait_for_selector("#sheet[open] .sindex")
            page.wait_for_function("!document.querySelector('#sheet').textContent.includes('Loading…')", timeout=15000)
            ids = page.eval_on_selector_all(".sindex a", "els => els.map(e => e.getAttribute('href').split('/')[1])")
            for sid in ids:
                label[0] = f"{tag}-settings-{sid}"
                page.click(f".sindex a[href='#settings/{sid}']")
                page.wait_for_timeout(200)
                check(page, label[0], axe)
            page.keyboard.press("Escape")
            # palette
            label[0] = f"{tag}-palette"
            page.keyboard.press("Control+k")
            page.wait_for_selector("#palette[open] .popt")
            page.keyboard.type("set")
            check(page, label[0], axe)
            page.keyboard.press("Escape")
            # kill switch engaged
            label[0] = f"{tag}-killed"
            page.click("#stop-all")
            page.wait_for_selector("#killstrip:not([hidden])")
            check(page, label[0], axe)
            page.click("#resume")
            page.wait_for_selector("#killstrip", state="hidden")
            # the + menu and the space switcher (popovers)
            label[0] = f"{tag}-plus-menu"
            page.click("#plus")
            page.wait_for_selector(".popover .menu")
            check(page, label[0], axe)
            page.keyboard.press("Escape")
            # onboarding and login
            label[0] = f"{tag}-onboarding"
            page.goto(f"{onb.url}/onboarding")
            page.wait_for_timeout(2500)
            check(page, label[0], axe, full=True)
            lines = page.evaluate("() => { const r = document.createRange(); r.selectNodeContents(document.querySelector('.wordmark'));"
                                  " return new Set([...r.getClientRects()].map((x) => Math.round(x.top))).size; }")
            if lines != 1:
                problem(f"[{label[0]}] the Tandem wordmark wraps onto {lines} lines")
            label[0] = f"{tag}-login"
            page.goto(f"{pub.url}/login")
            page.wait_for_selector("#form")
            check(page, label[0], axe)
            # disconnected sources: lines are left out, never faked
            label[0] = f"{tag}-today-life-disconnected"
            open_app(page, off, "#chat")
            page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
            set_space(page, 1)
            page.wait_for_timeout(800)
            if page.locator(".today").count() and "Chemistry lab" in page.inner_text(".today"):
                problem(f"[{label[0]}] calendar line shown with Google disconnected")
            check(page, label[0], axe)
            ctx.close()


def flows(p, s: Server, pub: Server, axe: str):
    print("flows")
    label = ["flows"]
    ctx = p.chromium.launch(executable_path=CHROMIUM).new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark",
                                                                   device_scale_factor=1)
    sign_in(ctx, s)
    page = ctx.new_page()
    watch(page, label)
    th, sp = threads(s), spaces(s)

    def expect(cond, what):
        if not cond:
            problem(f"[flows] {what}")
        else:
            print("  ok  ", what)

    # 1. send a message and see the reply
    open_app(page, s, "#chat")
    page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
    page.evaluate("localStorage.removeItem('tandem.space')")
    page.fill("#msg", "What can you do offline?")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg.user .bubble:has-text('What can you do offline?')")
    page.wait_for_selector(".reply:has-text('short answer from the local model')", timeout=15000)
    expect(page.locator(".mdpre").count() >= 1 and page.locator(".mdh").count() == 0, "reply renders; a fenced # comment is not a heading")
    expect(page.locator(".routeline").first.inner_text().startswith("Local ·"), "route line names the local model")
    first_thread = page.evaluate("location.hash")
    # 2. new chat, then back through the menu's Chats list
    page.keyboard.press("Control+Shift+O")
    page.wait_for_selector("body.empty")
    page.click("#menu-btn")
    page.click(".popover .mitem:has-text('Chats')")
    page.click(".chats-pop .mitem:has-text('What can you do offline?')")
    page.wait_for_selector(".msg.user .bubble:has-text('What can you do offline?')")
    expect(page.evaluate("location.hash") == first_thread, "switching back to the earlier chat")
    # 3. review and apply a diff
    open_app(page, s, f"#chat/{th['Add a --fast flag to the CLI']}")
    card = page.locator(".changes").first
    card.locator("button:has-text('Review')").click()
    page.wait_for_selector(".dfile .ln.add")
    card.locator("button:has-text('Apply to folder')").click()
    page.wait_for_selector(".decided:has-text('Applied to your folder')", timeout=5000)
    readme = (s.home / "projects" / "tandem-cli" / "README.md").read_text()
    expect("--fast" in readme, "apply wrote the change to the real folder")
    # 4. a failed command criterion keeps Apply off
    failed = page.locator(".changes", has_text="unfinished attempt")
    expect(failed.locator("button:has-text('Apply to folder')").is_disabled(), "Apply is disabled while a done-when command fails")
    expect(failed.locator(".criteria li.failed").count() == 1, "the failed criterion is shown as failed")
    # 5. approve an L2 action
    open_app(page, s, f"#chat/{th['Email Mr. Lee about lab partners']}")
    page.evaluate("document.querySelector('#convo .msg.user').dataset.kept = '1'")
    page.click(".approval button:has-text('Approve')")
    page.wait_for_selector(".decided:has-text('Approved')")
    expect(page.locator("#convo .msg.user[data-kept]").count() == 1,
           "an update rebuilds only the card that changed (the rest of the chat is left alone)")
    expect(not s.api("/api/approvals"), "the approval is decided")
    # 6. allow Claude on a held task
    open_app(page, s, f"#chat/{th['Plan the robotics fundraiser budget']}")
    page.click(".ask button:has-text('Use Claude for this')")
    page.wait_for_selector(".reply:has-text('Claude took it from here')", timeout=15000)
    expect("Claude ·" in page.inner_text(".routeline"), "the route line says Claude did it")
    # 7. stop all agents and resume
    page.click("#stop-all")
    page.wait_for_selector("#killstrip:not([hidden])")
    expect(s.api("/api/status")["killed"], "the kill switch is engaged after one click")
    page.click("#resume")
    page.wait_for_selector("#killstrip", state="hidden")
    expect(not s.api("/api/status")["killed"], "Resume releases it")
    page.keyboard.press("Control+Shift+Period")
    page.wait_for_selector("#killstrip:not([hidden])")
    expect(s.api("/api/status")["killed"], "Ctrl+Shift+. stops all agents")
    page.click("#resume")
    page.wait_for_selector("#killstrip", state="hidden")
    # 8. old links land in the new places
    page.goto(f"{s.url}/app#tasks")
    page.wait_for_selector("#sheet[open] h2:has-text('Activity')")
    expect(True, "#tasks opens Activity")
    page.goto(f"{s.url}/app#models")
    page.wait_for_selector("#sheet[open] .sindex")
    page.wait_for_timeout(400)
    expect(page.evaluate("location.hash") == "#settings/models", "#models opens Settings › Models")
    page.go_back()
    page.wait_for_timeout(400)
    page.goto(f"{s.url}/app#chat")
    # 9. save settings: caps and quiet hours
    page.goto(f"{s.url}/app#settings/advanced")
    page.wait_for_selector("#set-advanced input[aria-label='Quiet hours']")
    page.fill("#set-advanced input[aria-label='Quiet hours']", "23:00-07:00")
    page.click("#set-advanced button:has-text('Save')")
    page.wait_for_timeout(600)
    expect(s.api("/api/settings")["quiet_hours"] == "23:00-07:00", "quiet hours saved from Settings › Advanced")
    page.fill("#set-general input[aria-label='Daily cap in US dollars']", "3")
    page.click("#set-general .srow:has-text('Spending caps') button:has-text('Save')")
    page.wait_for_timeout(600)
    expect(s.api("/api/settings")["budget"]["daily_usd"] == 3, "spending cap saved from Settings › General")
    page.keyboard.press("Escape")
    # 10. quick capture in Life: an approval card, one click
    open_app(page, s, "#chat")
    page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
    set_space(page, 1)
    page.fill("#msg", "remind me to buy chalk")
    page.keyboard.press("Enter")
    page.wait_for_selector(".approval:has-text('linear create issue')", timeout=10000)
    expect('"title": "buy chalk"' in page.inner_text(".approval pre"), "quick capture asks first with the exact title")
    # 11. /analyze numbers match the API, /compare, /watchlist, /journal
    open_app(page, s, "#chat")
    page.keyboard.press("Control+Shift+O")  # the brand button is hidden below 720px
    set_space(page, 3)
    api_a = s.api("/api/stocks/analyze/NVDA")
    page.fill("#msg", "/analyze NVDA")
    page.keyboard.press("Enter")
    page.wait_for_selector(".analysis .chart path.ema10")
    expect(page.inner_text(".analysis .px") == f"{api_a['last']:.2f}", "the analysis card shows the API's last price")
    expect(page.locator(".analysis .chart rect.body").count() == 120, "the chart draws 120 daily candles")
    page.fill("#msg", "/compare NVDA AMD")
    page.keyboard.press("Enter")
    page.wait_for_selector(".compare .analysis >> nth=1")
    expect(page.locator(".compare .analysis").count() == 2, "/compare shows two cards")
    page.fill("#msg", "/watchlist")
    page.keyboard.press("Enter")
    page.wait_for_selector("table.wl tbody tr")
    expect(page.locator("table.wl tbody tr").count() == 3, "/watchlist lists the three watched tickers")
    page.fill("#msg", "/journal")
    page.keyboard.press("Enter")
    page.wait_for_selector(".card:has-text('Paper journal')")
    j = s.api("/api/stocks/journal")["stats"]
    expect(f"{j['win_rate']:.0f}%" in page.inner_text(".card:has-text('Paper journal')"), "/journal's win rate matches the API")
    # the cards are messages, not just what is on screen: a reload shows them again from history
    page.reload()
    page.wait_for_selector(".card:has-text('Paper journal')")
    expect(page.locator(".analysis").count() >= 1 and page.locator("table.wl tbody tr").count() == 3,
           "/analyze and /watchlist cards are still in the history after a reload")
    page.fill("#msg", "/today")
    page.keyboard.press("Enter")
    page.wait_for_selector(".msg section.today")
    page.reload()
    page.wait_for_selector(".card:has-text('Paper journal')")
    expect(page.locator(".msg section.today").count() >= 1, "/today's card is still in the chat after a reload")
    # 12. save a message as a playbook and run it from the slash menu
    open_app(page, s, first_thread)
    page.hover(".msg.user")
    page.click(".msg.user .msg-more")
    page.click(".popover .mitem:has-text('Save as playbook')")
    page.fill("input[aria-label='Playbook name']", "offline-check")
    page.click(".card:has-text('Save as a playbook') button:has-text('Save')")
    page.wait_for_selector(".decided:has-text('/offline-check')")
    page.fill("#msg", "/offline")
    page.wait_for_selector("#slash li:has-text('/offline-check')")
    page.keyboard.press("Enter")
    page.wait_for_timeout(1200)
    expect(page.locator(".msg.user .bubble:has-text('What can you do offline?')").count() == 2, "the playbook ran from the slash menu")
    # 13. the palette finds a settings section
    page.keyboard.press("Control+k")
    page.keyboard.type("Memory")
    page.wait_for_selector("#pal-list [role=option]:has-text('/memory')")  # the palette loads async; Enter before this does nothing
    page.keyboard.press("Enter")
    page.wait_for_selector("#set-memory")
    expect(True, "palette jumps to Settings › Memory")
    # 13b. playbooks are managed from Settings › Memory: the example /weekly-review can be turned on
    page.wait_for_selector(".pbrow")
    row = page.locator(".pbrow", has=page.locator("code", has_text="/offline-check"))
    expect(row.count() == 1, "Settings › Memory lists your playbooks")
    off = page.locator(".pbrow:has(.chip-s:text-is('Off'))").first
    name = off.locator("code").inner_text()
    off.locator("button:has-text('Turn on')").click()
    page.wait_for_selector(f".pbrow:has(code:text-is('{name}')) button:has-text('Turn off')")
    expect(True, f"an example playbook ({name}) can be turned on in Settings")
    page.keyboard.press("Escape")
    # 13c. Activity: a finished task's changes can be applied or discarded there too
    page.goto(f"{s.url}/app#activity")
    page.wait_for_selector("#sheet[open] .trow")
    page.click("#sheet[open] .trow:has-text('Add a --fast flag')")
    page.wait_for_selector("#sheet[open] .detail .card.changes .decided:has-text('Applied')")
    expect(True, "Activity shows the applied changes as applied")
    page.click("#sheet[open] .trow:has-text('Python 3.13')")
    page.wait_for_selector("#sheet[open] .detail .card.changes:has-text('unfinished attempt')")
    d = page.locator("#sheet[open] .detail .card.changes:has-text('unfinished attempt')")
    expect(d.locator("button:has-text('Discard')").count() == 1 and d.locator("button:has-text('Apply to folder')").is_disabled(),
           "Activity offers Discard, with Apply off while a done-when command fails")
    d.locator("button:has-text('Discard')").click()
    page.wait_for_selector("#sheet[open] .detail .card.changes .decided:has-text('Discarded')", timeout=5000)
    expect(True, "Discard from Activity updates the card there")
    page.keyboard.press("Escape")
    # 13b. an update offered: a card in the newest chat; Tonight schedules it; Settings shows the version
    (s.home / "updates").mkdir(exist_ok=True)
    (s.home / "updates" / "state.json").write_text(json.dumps({
        "available": "9.9.0", "installable": True, "checked_at": time.time(),
        "notes": "## What's new\n- Updates install themselves while Tandem is idle.\n- Calmer errors."}))
    newest = s.api("/api/threads?limit=1")["threads"][0]["id"]
    page.evaluate("localStorage.removeItem('tandem.space')")
    open_app(page, s, "#chat")
    page.keyboard.press("Control+Shift+O")
    page.locator("#today-slot .card.update").wait_for(timeout=8000)
    check(page, "flow-update-card-new-chat", axe)
    open_app(page, s, f"#chat/{newest}")
    card = page.locator(".card.update")
    card.wait_for(timeout=8000)
    card.scroll_into_view_if_needed()
    check(page, "flow-update-card", axe)
    expect("9.9.0 is available" in card.inner_text() and card.locator("button:has-text('Update now')").count() == 1,
           "an update shows as a card with Update now")
    widths = page.eval_on_selector_all(".card.update, .card.idea", "els => els.filter((e) => e.offsetParent).map((e) => e.getBoundingClientRect().width)")
    expect(widths and min(widths) > 400,
           "idea and update cards use the full message width (not the avatar column)")
    card.locator("button:has-text('Tonight')").click()
    page.wait_for_selector(".card.update:has-text('Installs tonight')", timeout=5000)
    expect(True, "Tonight schedules the update and the card says when")
    page.goto(f"{s.url}/app#settings")
    page.wait_for_selector("#sheet[open] select[aria-label='Updates']")
    expect("Version" in page.locator("#sheet[open]").inner_text(), "Settings shows the version and update mode")
    expect(page.locator("#sheet[open] select[aria-label='Update channel']").count() == 1, "Settings has a stable/beta channel")
    page.keyboard.press("Escape")
    # 13c. Health and backups: checks show, a backup is made and listed; a chat exports as Markdown
    page.goto(f"{s.url}/app#settings/care")
    page.wait_for_selector("#set-care .srow:has-text('Backups') button:has-text('Back up now')", timeout=15000)
    page.click("#set-care button:has-text('Back up now')")
    page.wait_for_selector("#set-care a:has-text('Download')", timeout=10000)
    check(page, "flow-care-backup", axe)
    expect(len(s.api("/api/care")["backups"]) >= 1, "Back up now makes a backup and lists it")
    page.keyboard.press("Escape")
    open_app(page, s, f"#chat/{newest}")
    page.wait_for_selector("#composer")
    page.click("#menu-btn")
    with page.expect_download() as dl:
        page.click("[role=menuitem]:has-text('Export this chat')")
    expect(dl.value.suggested_filename.endswith(".md"), "Export this chat downloads Markdown")
    # 14. a non-admin in public mode: no admin-only sections or controls
    label[0] = "flows-public"
    page.goto(f"{pub.url}/login")
    page.fill("#username", "alice")
    page.fill("#password", "correct horse battery")
    page.click("#submit")
    page.wait_for_selector("#composer")
    page.goto(f"{pub.url}/app#settings")
    page.wait_for_selector("#sheet[open] .sindex")
    names = page.eval_on_selector_all(".sindex a", "els => els.map(e => e.textContent)")
    expect(not {"Models", "Stocks", "Connected accounts", "Alerts", "Folders", "People", "Advanced"} & set(names),
           f"non-admins see only their own sections ({', '.join(names)})")
    page.keyboard.press("Escape")
    expect(page.locator("#stop-all").is_visible(), "Stop all agents is visible to a non-admin too")
    ctx.close()


def main():
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)
    if SHOTS.exists() and os.environ.get("ONLY") != "flows":
        shutil.rmtree(SHOTS)
    SHOTS.mkdir(exist_ok=True)
    axe = axe_source()
    servers = [Server("main", 7811), Server("off", 7812, "--no-connectors"), Server("onb", 7813, "--fresh"),
               Server("pub", 7814, "--public")]
    try:
        with sync_playwright() as p:
            only = os.environ.get("ONLY", "")
            if only != "flows":
                screens(p, *servers, axe)
            if only != "screens":
                for s in servers:
                    s.stop()
                servers = [Server("main", 7811), Server("pub", 7814, "--public")]  # fresh data for the flows
                flows(p, *servers, axe)
    finally:
        for s in servers:
            s.stop()
    print(f"\n{len(SHOTS_TAKEN)} screenshots in {SHOTS}")
    if PROBLEMS:
        print(f"{len(PROBLEMS)} problem(s)")
        sys.exit(1)
    print("all checks passed")


if __name__ == "__main__":
    main()
