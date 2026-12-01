# Product

<!-- impeccable:product-schema 1 -->

> First written from the project brief; updated for the chat-first app (2026-11-29). Facts marked (inferred)
> should be confirmed.

## Platform

Desktop app: Linux (AppImage; Bazzite and Ubuntu 22.04+) and Windows (installer or portable Tandem.exe), plus
macOS and Linux from source. The app is a web page served by Tandem's own daemon on 127.0.0.1 and shown in a
chromeless browser window (Edge on Windows).

## Stack

Python 3.12, FastAPI daemon; plain HTML, CSS and vanilla JS ES modules with no build step and no front-end
dependencies (core.js, overlay.js, cards.js, sheets.js, app.js). Packaged with PyInstaller.

## Users

The owner first: a student and developer who uses Tandem every day for life admin (school deadlines, email,
calendar, Linear, Notion), dev work (repos, CI, PRs, code changes) and paper-trading stock analysis, plus one-off
research, writing and planning. Then people like them who run local models on their own hardware and want an agent
that works on their behalf, including overnight. (inferred: comfortable with a terminal, care about privacy and cost.)

## Product Purpose

Tandem is a local-first workspace for autonomous agents. A background daemon runs them on local models and brings in
Claude only after you say yes, when objective signals show the local attempt failed. Success: you open one calm
chat, ask for something, and the work gets done safely, cheaply and reversibly while you keep talking.

## Positioning

"Local models do the legwork. Claude steps in when it matters." Escalation is driven by objective signals
(malformed tool calls, failing tests and "done when" commands, loops), never by a model's confidence. Private data
can be pinned so it never leaves the machine.

## Operating Context

Opened many times a day, briefly, at a desk or on a phone over the local network: searchable chat history, one
conversation and a task composer. Agent execution status and review steps appear inline, not in a separate dashboard.
The current space (Life, Dev, Stocks or General) decides what the empty chat shows (a Today card from real data)
and which commands come
first. Decisions that need the owner (approvals, a Claude yes, changes to apply, ideas) arrive as cards in the chat
where they happened and wait in the Activity sheet. Agents keep running when the window closes; reports arrive in
their space's chat, and alerts go to the phone outside quiet hours.

## Capabilities and Constraints

- Detects hardware and local model servers, recommends and live-tests a model, can run llama.cpp itself.
- Claude is optional and asks first by default; spend caps are checked before every call.
- Autonomy levels L0 (suggest), L1 (sandbox), L2 (approval always). The kill switch halts every agent in under a
  second on every OS and is always one click away in the top bar.
- Binds to 127.0.0.1 unless public mode is on. Works offline. Paper trading only, never real money.

## Brand Commitments

Name: Tandem. Tagline: "Local models do the legwork. Claude steps in when it matters." Voice: plain, precise,
calm; no hype, no invented terms. The mark is two rounded squares side by side, one solid and one outlined.

## Evidence on Hand

None: no customers, benchmarks or testimonials exist. Do not invent any.

## Product Principles

1. One workspace. Keep the conversation central and its history and live collaboration close at hand; other
   features belong in a message, card, command, "+" option, palette entry, Activity or Settings.
2. Real data only. A source that isn't connected is left out, never filled in. Numbers come from code, not models.
3. Cheap first, verified always. Objective signals over self-reported confidence.
4. Autonomy is granted, scoped and reversible. Anything with outside effects waits for a person.
5. Degrade gracefully: offline is a normal state, not an error.

## Accessibility & Inclusion

WCAG 2.1 AA in both themes, checked by axe on every screen at three widths; keyboard-first with a command palette;
respects reduced motion, reduced transparency and increased contrast; 44px touch targets on phones.
