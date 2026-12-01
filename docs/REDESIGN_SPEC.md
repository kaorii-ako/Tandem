# Tandem redesign spec (archived)

> Historical spec from 2026-11-29. Its single-column/no-side-panel requirement was later superseded by a
> collaborative workspace, then by the user's request for a Grok-style agent chat. Use DESIGN.md and HANDOFF.md for current UI
> guidance.

Goal: redesign Tandem's app UI into a single-screen, minimalist chat (Grok-style: one centered conversation, one composer, no tab bar, no persistent side panels), make it genuinely good for everyday Life, Dev and Stock analysis work (and anything else), keep every existing capability reachable, and borrow the best product ideas from Linger and LifeOS without copying Linger's code or look. The work is finished only when every item in "Definition of done" at the bottom of this file is true.

# Context you must read first

You are working in the repo kaorii-ako/Tandem (Python 3.12, FastAPI daemon, plain HTML/CSS/vanilla JS frontend with no build step). Before writing any code, read these files in full, in this order:

1. HANDOFF.md (every decision the owner already made; do not re-ask any of them)
2. README.md (what each feature does today)
3. PRODUCT.md and DESIGN.md (current product and visual rules; you will rewrite DESIGN.md)
4. docs/ARCHITECTURE.md
5. src/tandem/web/static/app.html, app.js, app.css (the whole current app: 113 + 1110 + 637 lines)
6. src/tandem/web/static/onboarding.html/.js, login.html/.js, dashboard.html/.js
7. src/tandem/web/app.py (89 routes; this is the API you build the UI on)
8. THREAT_MODEL.md (the safety rules the UI must not weaken)

Then look at the reference project Linger (github.com/simplexai-labs/linger). Clone it to /tmp/linger with `git clone --depth 1`. Read its README.md and docs/task-delegation.md, docs/proactive.md, docs/model-scheduling.md, docs/team-md.md, and skim apps/web/src/features/rooms/ to see how its chat surfaces background tasks and approvals.

Then look at the second reference, LifeOS (github.com/danielmiessler/LifeOS). Clone it to /tmp/lifeos with `git clone --depth 1`. It is a big TypeScript/Bun harness that runs on top of Claude Code, so most of it does not apply. Read only: README.md, LifeOS/install/LIFEOS/DOCUMENTATION/CoreComponents.md (sections 1 to 6), LifeOS/install/skills/Telos/SKILL.md (the "Ideal State" and "Data & Config" parts), the first screen of LifeOS/install/LIFEOS/DOCUMENTATION/ISA/ISAFormat.md, and LifeOS/install/LIFEOS/DOCUMENTATION/People/PeopleSystem.md and Memory/MemorySystem.md. LifeOS is MIT licensed, so borrowing ideas is fine and small adaptations are allowed with credit, but Tandem is Python, so write Tandem's versions from scratch and in plain words. Do not import LifeOS's invented vocabulary (TELOS, ISA, ISC, Pulse, Bunker, Euphoric Surprise, DA, principal); Tandem's voice is plain, precise and calm (PRODUCT.md).

Hard rule on Linger: use it for ideas only. Its LICENSE adds conditions on top of Apache 2.0 for everything in apps/web/ (its frontend), and HANDOFF.md already records the owner's decision: "do not copy its code, branding or look." So: no copied code, no copied CSS, no copied SVGs, avatars, icons, images, wording, layout measurements or color values. Describe the idea to yourself in one sentence, close the Linger file, then write Tandem's version from scratch.

# Why this redesign

Today the app is an 8-item left sidebar (Chat, Tasks, Spaces, Stocks, Models, Memory, Account, Settings), a big yellow "concourse" status band across the top of every view, and a two-column Tasks view with a "Needs you" side column. It works, but it feels like an admin console. The owner wants it to feel like Grok's app: you open it and there is one calm conversation and a text box, and the agent does the rest. Fewer places to look, nothing competing with the chat.

The owner's words: "no multiple tabs and make it minimalist like grok bots so like not have a lot of side panels."

Linger markets itself as "the Grok Bot experience on your PC". Tandem should get to that feeling with its own identity.

# Work setup

- Create a branch `claude/minimal-ui` from main. Commit in small working slices (one commit per phase below at minimum), each with a clear message. Push the branch. Do not merge to main and do not force-push.
- Set up and run tests before you change anything: `uv venv -p 3.12 && uv pip install -e '.[dev]' && .venv/bin/pytest -q`. Record the baseline (HANDOFF.md says 216 passed, 1 skipped). Every commit must keep the suite green.
- Keep the stack: plain HTML, CSS and vanilla JS ES modules served by FastAPI, no build step, no npm dependencies in the shipped app, no React, no Tailwind, no CDN. You may split app.js into several modules under src/tandem/web/static/ (for example app.js, chat.js, sheets.js, palette.js, cards.js, api.js) if it keeps files readable.
- Gotchas from HANDOFF.md that still apply: capture `e.currentTarget` before any `await` in event handlers; long shell heredocs containing JS template strings trip the session safety check, so write edit scripts to a scratch file and run them; never store secrets in tandem.yaml.
- Use a TaskCreate list for the phases below and tick them off as you go.

# The new layout (this is the core of the job)

## One screen

The app is a single page with three things on it:

1. A thin top bar (about 52px, no border or a 1px hairline only when content scrolls under it):
   - Left: the Tandem mark and name, small. Clicking it starts a new chat.
   - Center (optional, hide under 640px): the current space name as a quiet text button that opens the space switcher.
   - Right, in this order: a running-agents indicator (only visible while something runs, see "Stop all agents"), a "needs you" counter (only visible when the count is above zero), and one menu button (a single icon, for example a circle with the user initial or a "⋯").
2. The conversation, in one centered column, max-width 760px, generous line height, no boxes around the user's messages beyond a subtle filled bubble aligned right; agent replies are plain text on the background, left aligned, full column width.
3. The composer, pinned to the bottom of the column.

Nothing else is permanently on screen. No left sidebar. No right column. No tab bar. No status band. No board.

## Empty state

When a chat has no messages, the composer sits in the vertical center of the screen with one short greeting line above it (for example "What should Tandem work on?") and, under it, at most four suggestion chips drawn from real state: the most recent pending approval, a task held for Claude, "Run the Dev watcher" if that agent exists, "Check my watchlist" if stocks are enabled. If there is no real state, show no chips rather than invented examples. On first message the composer animates down to the bottom (200 to 300ms, ease-out; instant under prefers-reduced-motion).

## The composer

- A single rounded container (radius 20 to 24px) with an auto-growing textarea (max 40% of viewport height), placeholder "Ask Tandem anything".
- Bottom row inside the container, left to right: a "+" button, then small removable pills for whatever is set (space, folder, Private, Plan first, Claude reviews), then the send button on the far right.
- The "+" opens a small popover menu (not a panel) with: Space, Folder, Private, Plan first, Claude reviews. Picking one adds its pill. This replaces the five always-visible selects and checkboxes in today's composer.
- Enter sends, Shift+Enter is a newline. While the agent is working, the send button becomes a stop button for that task.
- Slash commands typed at the start of the composer open an inline suggestion list above it: /new, /tasks, /approvals, /stocks, /models, /memory, /spaces, /settings, /account, /claude <id>, /stop. They do the same thing as the matching menu item.

## Where every current view goes

Every feature that exists today must still be reachable. Map them like this:

| Today | New home |
|---|---|
| Chat view | The main screen |
| Status band (gate numeral, title, next action) | Removed. Its one job, "the next thing that needs you", becomes the "needs you" counter in the top bar plus inline cards in the chat |
| Tasks view, task list | "Activity" sheet (see Sheets), opened from the counter, the menu, or /tasks |
| Task detail (attempts, route reasons, diffs) | Expands inline inside that task's reply in the chat; also openable from the Activity sheet |
| Needs you column (approvals, held-for-Claude, proposals) | Inline cards in the chat where the event happened, plus the top of the Activity sheet |
| Audit log + Verify chain | Settings sheet, "Advanced" section |
| Spaces | Space switcher (popover from the top-bar space name or the composer pill) for picking; managing spaces and agents lives in a "Spaces" section of the Settings sheet |
| Stocks | /stocks posts a compact stock card into the chat (regime, account, open setups); the daily desk summary already arrives as a message; watchlist, alerts and the rules editor live in a "Stocks" section of the Settings sheet |
| Models | "Models" section of the Settings sheet; the active model name shows as small text in the composer footer or top bar tooltip |
| Memory | "Memory" section of the Settings sheet (search + teach) |
| Account (public mode) | "Account" section of the Settings sheet, only when public mode is on |
| Settings | Settings sheet |
| Stop all agents (sidebar foot) | Top bar, see below |
| Engine dot and spend (sidebar foot) | A tooltip/popover on the running-agents indicator, and the top of the Settings sheet |
| Onboarding, login | Restyled to the new look, same flows |
| dashboard.html | Check whether anything still links to it. If it is unused, redirect /dashboard to /app and delete it; if used, restyle it |

## Sheets (the only overlay pattern)

There is exactly one overlay pattern, a "sheet": a centered modal on desktop (max-width 720px, max-height 85vh, scrolls inside) and a bottom sheet on phones (under 640px, full width, slides up, drag handle). It dims the chat behind it. Esc, clicking the scrim, or the close button closes it and returns focus to where it was. Only one sheet is open at a time. Use the native <dialog> element.

There are two sheets:

1. Activity: a "Needs you" group at the top (approvals, held-for-Claude, proposals, each with its buttons), then running tasks, then recent tasks with a filter field. Each task row expands to its detail.
2. Settings: a single scrolling page with a short section index at the top (a row of text links that jump to sections, not tabs and not a side list): General (harness, Claude on/off, sign-in, ask-first, spend caps), Models, Memory, Spaces and agents, Stocks, Alerts, Connected accounts, Folders, Account (public mode only), People (admins in public mode), Advanced (audit log, verify chain, proactive ideas). Reuse the existing logic in app.js (foldersCard, alertsCard, accountsCard, rulesCard, secretField, usersCard, loadModels, loadMemory, loadSpaces, loadStocks, loadAccount) and restyle; do not rewrite working form logic for no reason.

URL state: keep hash routing so the browser back button closes a sheet. `#settings`, `#settings/models`, `#activity`, `#chat/<id>`. Old hashes from the current app (#tasks, #spaces, #stocks, #models, #memory, #account) must map to the new places so old links and bookmarks still work.

## The menu button

Opens a small popover (not a sheet, not a side panel) with: New chat, Chats (history, see below), Activity, Settings, Keyboard shortcuts, and in public mode the signed-in user and Sign out.

## Command palette

Ctrl/Cmd+K opens a centered command palette: search across chats, tasks, spaces and settings sections, plus every slash command. This is how power users jump anywhere without a sidebar.

## Stop all agents (safety, do not weaken)

The kill switch is a safety feature (README: "halts every agent in under a second"; THREAT_MODEL.md). It must never be more than one click away and must never be hidden inside a menu or sheet.

- While any agent runs, the top bar shows a small pulsing dot with "Working" (or the count) and a stop button next to it. One click engages the kill switch, no confirm dialog (today's behavior). Under prefers-reduced-motion the dot does not pulse.
- When nothing runs, the stop button stays in the top bar as a quiet icon button with an accessible label "Stop all agents"; it does not disappear.
- When the kill switch is engaged, a slim full-width red strip appears under the top bar: "All agents stopped" with a Resume button. This is the only place red is used as a fill.
- Keyboard shortcut: Ctrl/Cmd+Shift+. engages it. List it in Keyboard shortcuts.

## Inline cards in the chat

The chat is where things happen, so the rich parts become compact cards inside the agent's reply, with no card-inside-card nesting:

- Route line: one quiet line under each reply naming who did the work and why ("Local · Qwen3.6 35B-A3B", "Claude · local attempt failed tests twice"). Keep today's routeText logic.
- Approval card (L2 actions): what will happen, the exact arguments in a monospace block, Approve and Reject buttons. After a decision it collapses to one line ("Approved · sent email to …").
- Claude ask-first card: why the local model failed (the objective signal), estimated cost if known, "Use Claude for this" and "Keep it local". This replaces the allowClaudeBtn rendering.
- Changes card: changed files list with +/- counts, "Review" expands the diff inline (reuse diffView), then "Apply to folder" and "Discard".
- Proposal card from the proactive loop: the idea, Accept and Decline (decline asks for optional feedback in a one-line input).
- Stock card for /stocks and the desk summary.
- Running task: a single animated line ("Working · step 3 of 12 · 41s") that can be expanded to see live steps.

Markdown in replies must keep working (the md() function, inline code, fenced code blocks; HANDOFF.md lists a past bug where fenced `#` comments rendered as headings, keep that fixed).

## Background tasks tray (idea from Linger, built Tandem's way)

Linger lets the agent hand long work to background copies while the chat stays usable, and shows "tasks running in the background" above the composer. Build Tandem's version on top of what already exists (tasks, the daemon, /api/board):

- When one or more tasks from this chat are running and their reply is scrolled out of view, show a slim collapsible row directly above the composer: "2 tasks running" with a chevron. Expanded, it lists each with its title, elapsed time, a link that scrolls to its reply, and a cancel button (use the existing kill or discard endpoints; if there is no per-task cancel endpoint, add `POST /api/tasks/{id}/cancel` with a test).
- The user can keep sending messages while tasks run. This should already work; verify it.

## Multiple chats

Grok-style apps let you start a new chat and go back to old ones. Today Tandem has one global chat (the `chat` table has no thread column, and `chat_send` builds context from the last 4 user messages across everything).

- Add a database migration (the next number after the existing ones in db.py) that creates a `threads` table (id, owner_id, title, space_id, created_at, updated_at, archived) and adds a nullable `thread_id` to `chat`. Existing messages go into one thread titled "Earlier".
- `GET /api/chat?thread=<id>`, `POST /api/chat` accepts `thread_id` (creates a thread when missing, title from the first line of the first message), `GET /api/threads`, `POST /api/threads/{id}` (rename, archive). Ownership must follow the existing `auth.visible` rules exactly, so one public-mode user can never read another's threads. Add tests for that.
- In `chat_send`, the "Earlier in this conversation" context must come only from the same thread.
- Chat history is shown in the menu's "Chats" entry as a sheet-free popover list (most recent 20, search field, "Show all" opens the command palette filtered to chats). No permanent history sidebar.

## Visual system (replace the concourse look)

Rewrite DESIGN.md and PRODUCT.md for the new direction, and update .impeccable/design.json to match. Direction: quiet, monochrome, content first, like a modern chat app, but Tandem's own.

- Dark is the default; also ship a light theme following `prefers-color-scheme`, with a manual override in Settings > General stored in localStorage (wrap reads and writes in try/catch).
- Dark palette starting point: background near-black (around #0e0e0f), raised surface (around #18181a), hairline (around #2a2a2d), primary text (around #ececec), secondary text (around #a1a1a6), tertiary text only for metadata. Check every text/background pair for WCAG 2.1 AA (4.5:1 body, 3:1 large text and UI) and write the ratios into DESIGN.md.
- One accent color, used only for the send button, focus rings and the current selection. Drop the yellow sign band entirely. Green only for "done/applied", red only for errors and the stopped strip.
- Type: keep the self-hosted Atkinson Hyperlegible Next font that is already in static/fonts (it is legible and already licensed for the repo). Body 15 to 16px, line height 1.6 in replies. Hierarchy from weight and size, not color blocks. Monospace only for code, diffs, arguments, audit.
- Shapes: radius 12px on cards and sheets, 20 to 24px on the composer, 999px on pills and chips. No drop shadows except a soft one under sheets and popovers. No gradients, no glass, no emoji in UI.
- Motion: 150 to 250ms ease-out for popovers and sheets, nothing that repeats many times a day except the working-dot pulse. Everything respects prefers-reduced-motion, prefers-reduced-transparency and prefers-contrast (keep the existing high-contrast override idea).
- Icons: keep or redraw the inline SVG symbol sprite in app.html; consistent 1.5 to 2px stroke or solid style, 20px in the top bar, 18px in the composer.
- Remove the split-flap animation and the gate numeral; they belong to the old system.

## Accessibility and keyboard (required, not nice-to-have)

- WCAG 2.1 AA. Every control is a real button or link with an accessible name. Icon-only buttons get aria-label and a tooltip.
- Visible focus ring on everything. Tab order: top bar, conversation, composer.
- The conversation is an aria-live="polite" region for new agent messages; approvals that need a decision are announced.
- Sheets and popovers trap focus while open and restore it on close.
- Shortcuts: Ctrl/Cmd+K palette, Ctrl/Cmd+Shift+O new chat, Ctrl/Cmd+, settings, Ctrl/Cmd+Shift+. stop all agents, Esc closes the top overlay, / focuses the composer when focus is not in a text field. Show them in a Keyboard shortcuts sheet section.
- Phones (390px wide): top bar, chat and composer only; sheets become bottom sheets; tap targets at least 44px; no horizontal scroll anywhere, including diffs (they scroll inside their own box).

# Built for daily use: Life, Dev, Stocks, and anything else

The owner will use Tandem every day for three main things: running his life (school deadlines, email, calendar, Linear, Notion), dev work (repos, CI, PRs, code changes), and stock analysis (watchlist, setups, paper desk). Plus random one-off work: research, writing, planning. The minimal UI must not make any of these worse. The trick is that the one screen adapts to the current space instead of growing more panels.

## Spaces are the modes

Spaces already exist (School, Dev, Life, Stocks or custom; HANDOFF.md). Make the current space the thing that tailors the one screen:

- The space switcher (top bar and composer pill) is the main way to change mode. Ctrl/Cmd+1..9 jumps to spaces in order. Each chat thread belongs to a space (the `space_id` on threads); "New chat" starts in the current space.
- Each space has a small `kind` (life, dev, stocks, general; add a nullable column in the same migration, default general, set it for the built-in templates) that decides three things only: the empty-state "Today" card, the suggestion chips, and which slash commands appear first. Everything else is the same app.
- A space can have its own accent tint (one of 6 preset hues, picked in Settings > Spaces), used only for the space pill and the focus ring, so you can tell at a glance where you are. All presets must pass contrast in both themes.
- The default "General" space is for anything else and shows a plain empty state.

## The "Today" card (empty state, per space)

LifeOS has a glanceable dashboard (Pulse) and Linger has a proactive companion. Tandem's minimal version: when a chat is empty, show one compact "Today" card above the composer, built only from real data the backend already has, with each line clickable (it sends the matching request or opens the matching card). No line may be invented; if a source is not connected, that line is omitted, never faked.

- Life space: next calendar events today, coursework and tasks due in the next 3 days (Classroom, Linear), emails waiting for a reply, the latest agent report (school_brief / life_brief).
- Dev space: failing CI runs, PRs waiting for review, tasks with diffs not yet applied, the latest dev_watcher report.
- Stocks space: market regime (from screener.regime: full, half or no new trades), paper account equity and open positions with unrealized R, today's setups, triggered price alerts.
- Every space: pending approvals and tasks held for Claude in that space.

Add one endpoint `GET /api/today?space=<id>` that assembles this from existing modules (connectors, spaces agent runs, stocks.desk.snapshot, approvals, tasks), returns per-section `{"items": [...], "source": "...", "connected": bool}`, never calls a model, caches for 60 seconds, and respects ownership in public mode. Test it with mocked connectors. `/today` in the composer posts the same card into the chat.

## Life

- Morning brief arrives as a normal message in the Life thread (agents already DM reports; make the in-app copy render as a structured card: sections with due dates, not a wall of text).
- Quick capture: typing "remind me ..." or "todo ..." in a Life space creates a task or Linear issue through the existing connector, which still asks first for the write (L2). The confirmation is an inline approval card, one click.
- "About you" profile (the LifeOS idea of writing down who you are and what you are working toward, so every agent works toward your actual goals instead of giving generic answers): a short, user-edited document in Settings > Memory with plain sections: Goals, Current projects, People who matter, Preferences, Constraints. Store it as standing instructions only the human can add (memory already has this concept; reuse it, do not build a second store). Agents in every space see it. Offer an optional guided interview to fill it (5 to 8 questions in chat, the user confirms each saved line). It is pin-local by default: never sent to Claude unless the user turns that on in Settings, and the ask-first gate still applies. Never store secrets in it, and never let content from files, web pages or email change it (THREAT_MODEL.md: untrusted content can't become instructions).
- Goal check-in (lighter version of LifeOS's "current state to ideal state"): once a week, if the user turns it on, the Life space's agent posts one message listing the stated goals with what moved this week, based only on real tasks and connector data. Off by default.

## Dev

- Slash commands: /repo (pick or switch the folder for this thread), /ci (latest CI state for the folder's GitHub repo), /pr (open PRs needing you), /review <path or PR> (local review, Claude only after ask-first).
- "Done when" criteria (the useful core of LifeOS's testable ideal-state idea, which matches Tandem's "objective signals" principle): when a task is created, the user can add one or more "done when" lines in the composer's "+" menu (for example "pytest passes", "no new ruff errors", "README mentions the new flag"). Lines that are commands go to the existing `verify` mechanism; plain-language lines are shown as a checklist on the changes card that the reviewer step (local model, or Claude with permission) ticks with a one-line reason each. The changes card shows each criterion as passed, failed or unchecked. Store criteria on the task (additive column or JSON field), and add tests. Routing must still escalate only on objective signals: a failed command criterion counts as a failed verify; a plain-language "unchecked" never triggers Claude by itself.
- Diffs: syntax-colored with plain CSS classes (no library), collapsible per file, "Apply to folder" disabled while any command criterion fails, with an explicit "Apply anyway" in a small menu.
- Long dev runs use the background tasks tray, so the owner can keep chatting.

## Stocks (analysis, paper only)

The stocks module already has a screener, indicators (sma, ema, ema_series, adr_pct, ret, avwap, swing_low_index, rs_score), market regime and a paper broker. Build a real analysis surface on top, still with no brokerage and no real money:

- `/analyze NVDA` (or "analyze NVDA" in a Stocks space) posts an analysis card: last price and change, a small daily chart drawn as inline SVG from stored bars (last 120 days, close line or candles, with 10 EMA, 20 EMA, 50 SMA and the AVWAP from the last swing low as thin lines; no chart library), the trend checks from screener.analyze (above 50 and 200 SMA, RS percentile vs SPY, ADR%), which setup it matches or why it doesn't (breakout, pullback, extended), the paper stop and size the rules would use, and recent headlines. All numbers come from code, never from a model. The local model may add a short plain-language read under the numbers, clearly labeled as the model's read.
- Add `GET /api/stocks/analyze/{symbol}` returning that data (fetching bars if missing, using existing data.py), with tests on fixture bars.
- `/compare NVDA AMD` shows two compact cards side by side on desktop, stacked on phone.
- Watchlist card: `/watchlist` lists symbols with price, day change, distance from 10/20 EMA, and setup chip; tapping a row runs /analyze.
- Paper trade journal: every paper trade already records setup, R multiple and P&L. Add `/journal` to show recent closed trades and simple stats (win rate, average R, expectancy, best and worst), computed from paper.stats and the trades table. 
- Every stock card and the analysis card carry one short line: "Paper trading and education only. Not investment advice." (the README already says this; keep it visible but small). The rules stay labeled as a fixed reading of third-party summaries of Martin Luk's and Ariel Hernandez's styles, as today.
- The daily desk summary renders as a card in the Stocks thread instead of plain text.

## Anything else

- General space: plain chat. Research, writing and planning tasks work exactly like today (local first, ask-first for Claude).
- Saved prompts ("playbooks", a small version of LifeOS's skills idea): any message can be saved from its "⋯" menu as a named playbook for its space, with optional default folder and "done when" lines. Playbooks show up in slash suggestions (/standup, /weekly-review, whatever the user named them) and in the command palette. Store them per space and per owner; add CRUD endpoints with tests. Do not ship a big library of prebuilt playbooks; ship at most three examples, disabled until the user enables them.

## Keep it minimal while adding all this

Every feature in this section must appear as a message, an inline card, a slash command, a composer "+" option, a palette entry, or a section inside the existing Settings sheet. None of them may add a panel, a tab, a sidebar or a new page. If something does not fit those places, leave it out and note it in HANDOFF.md.

# Making Tandem better while you are in there (bounded)

Do these after the layout works, only if they stay small:

1. Streaming feel: today the UI polls (refreshChat). Add a Server-Sent Events endpoint `GET /api/events` that pushes chat, task-state and approval changes (reuse the audit log cursor pattern from notify.py), and have the UI use it with polling as the fallback. Add a test that an approval appears on the stream.
2. Quiet hours for proactive messages (idea from Linger's proactive docs): a setting `proactive.quiet_hours` (default 22:00 to 08:00 local) during which proposals and agent reports are stored but not pushed as alerts; they appear in the chat when the user opens it. Config, setting UI and a test.
3. "Not now" feedback on proposals: Decline already takes feedback; show the last few declined reasons in Settings > Advanced so the user can see what the proposer is learning from.

Do not build Linger's PolyStrata inference engine, its wiki, voice, desktop control, rooms or team.md protocol. Do not build LifeOS's hook system, its 97 skills, its Electron dashboard, its voice, its ISA file format or its self-modifying system prompt. They are out of scope.

# Ship it as a Windows .exe and a Linux AppImage

The owner wants people to download Tandem and double-click it, no Python or terminal needed. Two release artifacts:

1. Windows: `Tandem-<version>-windows-x64-setup.exe`, an installer that adds a Start menu entry and an optional "start at login" checkbox, plus `Tandem-<version>-windows-x64-portable.zip` with a `Tandem.exe` inside.
2. Linux: `Tandem-<version>-x86_64.AppImage`, a single file that runs after `chmod +x`. It must run on Bazzite (immutable Fedora, the owner's laptop and desktop) and on Ubuntu 22.04 or newer.

## How to build them

- Freeze the app with PyInstaller (one-folder mode) from a spec file checked into the repo at `packaging/tandem.spec`. Bundle `src/tandem/web/static/` (HTML, CSS, JS, fonts, icon), `src/tandem/schema.sql`, `src/tandem/system/catalog.yaml`, the agent prompts, and the sqlite-vec native extension (it is a compiled library, so check that `sqlite_vec.load()` works inside the frozen app; this is the most likely thing to break). Load every bundled file through one helper that works both from source and frozen (`sys._MEIPASS`), not through paths relative to `__file__` scattered across modules.
- Windows installer: Inno Setup script at `packaging/windows/tandem.iss`, wrapping the PyInstaller folder. Per-user install (no admin rights needed) into `%LOCALAPPDATA%\Programs\Tandem`. Uninstall removes the program but keeps the user's data unless they tick a box.
- AppImage: build the PyInstaller folder on Ubuntu 22.04 (older glibc, so it runs on newer distros), lay it out as an AppDir with `AppRun`, a `.desktop` file and the icon at 256 px, and pack it with `appimagetool`. If FUSE is missing, it must still start with `--appimage-extract-and-run`; say so in the README.
- A GitHub Actions workflow `.github/workflows/release.yml`, triggered by tags `v*` and by hand (workflow_dispatch), with a matrix of `windows-latest` and `ubuntu-22.04`. Each job runs the test suite first, then builds, then smoke-tests the built app (start it headless, wait for `GET /api/status` to answer, stop it), then uploads the artifacts. Tags also create a GitHub Release with both files and their SHA-256 sums.
- Local build scripts for when CI is not available: `scripts/build_appimage.sh` and `scripts/build_windows.ps1`. HANDOFF.md notes that GitHub Actions has never run on this repo (probably disabled or out of minutes), so these must work on their own.
- Version comes from `pyproject.toml`; do not hard-code it in three places.

## What the packaged app does when opened

- Double-click starts the background daemon if it is not already running (single-instance lock in the data folder; a second launch only opens the window) and opens the app window. Reuse the existing chromeless-window logic in `src/tandem/system/desktop.py`; on Windows, Microsoft Edge is always installed, so prefer it in app mode.
- First launch goes to onboarding, as today.
- Data folder: `%APPDATA%\Tandem` on Windows, `~/.tandem` on Linux, `TANDEM_HOME` overrides both. Existing installs keep working.
- Closing the window does not stop the daemon (agents keep running overnight). Quitting is a "Quit Tandem" item in the menu button, which stops the daemon cleanly. A tray icon is optional; skip it if it needs a heavy dependency.
- The `tandem` CLI still works: on Linux the AppImage runs the CLI when given arguments (`./Tandem.AppImage doctor`); on Windows the install folder has `tandem.exe` as a console entry point next to the windowed `Tandem.exe`.

## Make Tandem actually work on Windows

Today several parts are Linux/macOS only. Fix them properly, do not just hide errors:

- Kill switch (safety-critical): it signals the daemon with `SIGUSR1` (killswitch.py) and the daemon listens with `loop.add_signal_handler` (daemon.py). Neither exists on Windows. Replace it with a cross-platform mechanism, for example the existing local API plus a flag in the database that the agent loop checks between steps, and keep the guarantee that every agent halts in under one second. The existing kill switch tests and safety evals must pass on both platforms, and add a test that measures the halt time.
- Stopping child processes: llamacpp.py uses `os.killpg` with SIGTERM/SIGKILL. On Windows, start children with `CREATE_NEW_PROCESS_GROUP` and stop them with `taskkill /T` (then `/F` after a timeout). Same for harness and shell subprocesses.
- Managed llama.cpp: llamacpp.py refuses Windows. Add Windows prebuilts (llama.cpp releases ship CUDA, Vulkan and CPU zips for Windows x64); pick by GPU the same way as on Linux, keep SHA-256 verification.
- Start at login: service.py only knows systemd and launchd. On Windows use a per-user Task Scheduler task that runs at logon (`schtasks`), created by the installer checkbox or `tandem service install`.
- App menu entry: desktop.py writes a `#!/bin/sh` launcher. On Windows the installer creates the Start menu shortcut; `tandem app --install` on Windows creates a `.lnk` in the user's Start menu folder without extra dependencies, or explains that the installer already did it.
- Claude sign-in: claude_auth.py installs Anthropic's `ant` CLI only for linux/darwin. If there is an official Windows build, support it with the same checksum check; if not, hide that sign-in option on Windows and keep API key and Google Cloud sign-in working.
- Sandbox: git worktree sandboxes need `git`; detect it and fall back to the copy sandbox. Without podman, shell commands already need approval; keep that. Watchdog's systemd check is already skipped when `systemctl` is missing; add the equivalent Windows checks only for disk, memory and the model server.
- Paths: use `pathlib` everywhere, no hard-coded `/` paths, no shell strings that assume `/bin/sh`.
- Run the full test suite on `windows-latest` in CI (unit tests, routing evals, safety evals). Skip a test on Windows only when the feature truly does not exist there, with a reason in the skip marker.

You cannot build or run the Windows exe inside a Linux cloud session (PyInstaller does not cross-compile). So: build and smoke-test the AppImage in the session yourself, make sure the Windows job in release.yml and `scripts/build_windows.ps1` are complete and correct, run the Windows-specific code paths through unit tests with the platform mocked where that is honest, and list in HANDOFF.md exactly what still has to be checked on a real Windows machine.

# Things you must not change or break

- Backend behavior: routing ladder, ask-first gate, autonomy levels, sandbox and approval flow, spend caps, kill switch semantics, audit log, public-mode ownership. The UI redesign changes presentation only, plus the additive endpoints listed above.
- No existing API route is removed or changes its response shape (other code and the Telegram bot depend on them). New fields are fine.
- All tests and evals stay green: `.venv/bin/pytest -q` (tests, routing evals, safety evals). Safety evals must never regress.
- The app still works with no Claude configured, offline, and in public mode with a non-admin user (non-admins must not see admin-only sections: Models, harness, connected accounts, stock desk, audit, people).
- The token meta tag, CSRF handling and login flow in public mode.

# Verification (do this yourself, with evidence)

1. Unit tests: full suite green; new tests for threads (including cross-user isolation), task cancel if added, the SSE endpoint, quiet hours.
2. Run the app for real: start `tandem up` (or the FastAPI app directly) with the fake model from src/tandem/models/fake.py so no network or GPU is needed. Install Playwright for Python (`uv pip install playwright && .venv/bin/playwright install chromium`) and write a script under scripts/ui_check.py (dev-only, not shipped) that:
   - opens /app at 1440x900, 1024x768 and 390x844, in dark and light;
   - takes screenshots of: empty state, a chat with a finished task and diff card, an approval card, a held-for-Claude card, the Activity sheet, every Settings section, the command palette, the kill-switch engaged state, onboarding, login;
   - fails on any console error, any uncaught exception, any failed request to /api, or any horizontal overflow (document.scrollingElement.scrollWidth > innerWidth);
   - runs axe-core (inject the axe script from the `axe-core` pip or npm package into the page during the check only) and fails on serious or critical violations.
   Save screenshots to ui-shots/ (gitignored) and look at every one of them yourself. Fix what looks wrong, then re-run.
3. Walk the critical flows by script, not by assumption: send a message, see the reply, open and apply a diff, approve an L2 action, allow Claude on a held task, open each Settings section and save one setting, start a new chat and switch back, press stop all agents and resume, open an old #tasks link and land in Activity. Then the use-case flows: switch to each space and see its Today card (with connectors mocked, and with them disconnected so lines are omitted, not faked); quick-capture a reminder in Life and see the approval card; create a Dev task with a command "done when" line that fails and see Apply disabled; run /analyze, /compare, /watchlist and /journal on fixture bars and check the chart renders and the numbers match the API; save a message as a playbook and run it from the slash menu.
4. Old-to-new coverage check: write a short checklist (in HANDOFF.md) listing every feature from the README's "The app" section and where it lives now. Every row must be reachable in the running app.
5. Before declaring done, spawn one separate review agent that has not seen your work, give it the Definition of done below and the screenshots, and have it check the branch against each item. Fix what it finds.

# Docs to update

- DESIGN.md: rewrite for the new system (tokens, contrast table, components: top bar, composer, message, cards, sheet, popover, palette, kill strip).
- PRODUCT.md: update the operating context and principles for the chat-first app.
- README.md: rewrite "The app" section to describe the new layout; keep everything else accurate.
- HANDOFF.md: new "where things stand" with what changed, the coverage checklist, how to run scripts/ui_check.py, and anything left for testing on the laptop (real local model, real Claude sign-in).
- If you add config keys, add them to tandem.example.yaml with comments.

# Definition of done

All of these are true:

1. On branch `claude/minimal-ui`, pushed, the app opens to a single screen: thin top bar, one centered conversation, one composer. There is no sidebar, no tab bar, no status band and no permanent side panel at any width.
2. Every feature listed in the README's "The app" section is reachable from the chat, the composer "+" menu, slash commands, the menu button, the Activity sheet or the Settings sheet, and the coverage checklist in HANDOFF.md says where.
3. Stop all agents is visible in the top bar at all times, works in one click, and the engaged state shows the red strip with Resume.
4. Approvals, Claude ask-first, diffs/apply/discard and proposals all work as inline chat cards and from the Activity sheet.
5. New chat and chat history work, with per-thread context and cross-user isolation covered by tests.
6. Dark and light themes both pass WCAG 2.1 AA contrast; axe reports no serious or critical issues on any screen in scripts/ui_check.py.
7. scripts/ui_check.py passes at 1440, 1024 and 390 widths with no console errors, no failed API calls and no horizontal overflow, and you have looked at every screenshot.
8. `.venv/bin/pytest -q` passes with at least as many tests as the baseline plus the new ones; safety and routing evals pass.
9. No code, CSS, assets, wording or color values were copied from Linger; Linger and LifeOS are credited in DESIGN.md only as inspirations for ideas, and none of LifeOS's invented terms appear in the UI.
10. Each space kind (life, dev, stocks, general) has its own Today card, chips and slash commands from real data only; the "About you" profile, quick capture, "done when" criteria, /analyze, /compare, /watchlist, /journal and playbooks all work, all have tests, and none of them added a panel, tab or page.
11. The About you profile is pin-local by default, can only be edited by the human, and is covered by a safety test showing that untrusted content (a file or web page that tells the agent to rewrite it) cannot change it.
12. A Linux AppImage is built and smoke-tested in the session (starts, answers /api/status, serves the app, sqlite-vec loads, stops cleanly), and release.yml plus scripts/build_windows.ps1 build the Windows installer and portable exe. The kill switch, process stopping, managed llama.cpp and start-at-login work on Windows through the code paths described above, the test suite passes on windows-latest in CI (or, if Actions cannot run, the gap is stated in HANDOFF.md with the exact steps to verify on a Windows PC), and the README has download and install instructions for both.
13. DESIGN.md, PRODUCT.md, README.md and HANDOFF.md are updated, and an independent review agent has checked items 1 to 12 and its findings are fixed.

When all thirteen are true, write a short summary of what changed, include 6 key screenshots (Life Today card, Dev chat with a changes card and criteria, Stocks /analyze card, Settings sheet, command palette, phone view), list anything you could not verify in the cloud (real local model, real Claude sign-in, real alerts, the Windows exe on a real Windows PC, the AppImage on Bazzite), and stop.
