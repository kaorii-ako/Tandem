---
name: Tandem
description: Local models do the legwork. Claude steps in when it matters.
colors:
  dark:
    bg: "#0e0e0f"
    surface: "#18181a"
    surface-2: "#222225"
    line: "#2a2a2d"
    line-strong: "#6e6e76"
    text: "#ececec"
    text-2: "#a1a1a6"
    text-3: "#8c8c92"
    accent: "#8ab4ff"
    on-accent: "#0e0e0f"
    go: "#5fd38d"
    stop: "#ff7b72"
    warn: "#e8b55a"
    strip: "#b3261e"
  light:
    bg: "#ffffff"
    surface: "#f3f3f4"
    surface-2: "#e9e9eb"
    line: "#dedee2"
    line-strong: "#80808a"
    text: "#16161a"
    text-2: "#55555c"
    text-3: "#67676e"
    accent: "#1f56d4"
    on-accent: "#ffffff"
    go: "#17773f"
    stop: "#c22a2f"
    warn: "#8a5a00"
    strip: "#b3261e"
typography:
  body: { fontFamily: "Atkinson Next, system-ui, sans-serif", fontSize: "1rem", lineHeight: 1.6, fontWeight: 400 }
  greeting: { fontFamily: "Atkinson Next", fontSize: "clamp(1.5rem, 3vw, 1.875rem)", fontWeight: 700, letterSpacing: "-0.02em" }
  label: { fontFamily: "Atkinson Next", fontSize: "0.8125rem", fontWeight: 700 }
  meta: { fontFamily: "Atkinson Next", fontSize: "0.8125rem", fontWeight: 400 }
  mono: { fontFamily: "ui-monospace, SF Mono, Cascadia Code, Menlo, Consolas, monospace", fontSize: "0.875em" }
rounded:
  card: "12px"
  composer: "22px"
  pill: "999px"
spacing:
  column: "760px"
  topbar: "52px"
  gutter: "16px"
---

# Design system: Tandem

## Overview

Tandem opens to a dark, agent-first chat: searchable conversation history on the left and a single wide conversation
in the center. The agent's real task status, approvals, results and reviewable changes appear inline; Activity and
Settings remain one step away from the sidebar or menu. On phones, the history sidebar gives way to the conversation.

The interface uses layered near-black surfaces, cool blue accents and high-contrast text. Color carries meaning
without competing with the conversation.

## Colors

Dark is the default; Settings › General can select light or follow `prefers-color-scheme` (saved in the browser).
The tokens are in `app.css` on `:root` and are redefined for light under
`@media (prefers-color-scheme: light)` and `[data-theme="light"]`.

- One accent (`accent`): the send button, primary buttons, focus rings and the current selection. Nothing else.
- `go` (green) means done or applied. `stop` (red) means an error. `warn` (amber) means something needs you.
- The only red fill is the stopped strip under the top bar.
- A space can carry one of six preset tints (blue, violet, green, amber, rose, teal). The tint colors the space pill
  and the focus ring only, so you can tell which space you are in without any new surface.
- `line` is decoration (hairlines). Anything you interact with (inputs, the composer, quiet buttons) is outlined
  with `line-strong`, which keeps 3:1 against its background.
- `prefers-contrast: more` raises secondary text and lines to near-full contrast.

### Contrast (WCAG 2.1 AA: 4.5:1 for text, 3:1 for large text and UI)

| Pair | Use | Dark | Light |
|---|---|---|---|
| `text` on `bg` | body text | 17.4:1 | 18.0:1 |
| `text` on `surface` | text on cards and the composer | 16.2:1 | 16.3:1 |
| `text-2` on `bg` | secondary text | 9.3:1 | 7.4:1 |
| `text-2` on `surface-2` | secondary on raised items | 7.8:1 | 6.1:1 |
| `text-3` on `bg` | metadata | 5.7:1 | 5.6:1 |
| `text-3` on `surface` | metadata on cards | 5.3:1 | 5.1:1 |
| `accent` on `bg` | focus ring, links | 9.5:1 | 6.3:1 |
| `on-accent` on `accent` | send button, primary buttons | 8.9:1 | 6.3:1 |
| `go` on `surface` | done / applied | 9.0:1 | 5.1:1 |
| `stop` on `surface` | errors | 7.1:1 | 5.2:1 |
| `warn` on `surface` | warnings, the needs-you count | 9.5:1 | 5.3:1 |
| `line-strong` on `bg` | input and control borders | 3.6:1 | 3.9:1 |
| `line-strong` on `surface` | borders inside cards | 3.3:1 | 3.5:1 |
| white on `strip` | the stopped strip | 6.5:1 | 6.5:1 |

| Tint | Dark | on `surface-2` (the pill) | Light | on `surface-2` (the pill) |
|---|---|---|---|---|
| blue | `#8ab4ff` | 7.6:1 | `#1f56d4` | 5.2:1 |
| violet | `#c3a6ff` | 7.7:1 | `#6a3ed0` | 5.4:1 |
| green | `#6fd99a` | 9.1:1 | `#17773f` | 4.6:1 |
| amber | `#f0c060` | 9.4:1 | `#865600` | 5.2:1 |
| rose | `#ff9cb4` | 8.1:1 | `#b42f57` | 5.0:1 |
| teal | `#5ed3cf` | 8.8:1 | `#0b7571` | 4.6:1 |

`scripts/ui_check.py` runs axe-core on every screen in both themes at 1440, 1024 and 390 px and fails on any serious
or critical issue, contrast included.

## Typography

One face, Atkinson Hyperlegible Next (self-hosted in `static/fonts`, variable 200 to 800). Body text is 16px with
1.6 line height in replies. Hierarchy comes from weight and size, never from colored blocks: the greeting is 700 at
about 30px, card titles 700 at body size, labels 700 at 13px, metadata 400 at 13px. Monospace appears only for
code, diffs, approval arguments, paths and the audit log. Numerals are tabular.

## Shapes, depth and motion

- Radius: 12px on cards and sheets, 22px on the composer, 999px on pills, chips and buttons.
- Flat. The only shadows are under sheets, popovers and the palette. No gradients, no glass, no emoji.
- Motion is 150 to 260ms ease-out: popovers and sheets fade and rise a few pixels; the composer glides from the
  middle of an empty chat to the bottom on the first message. The one repeating motion is the working dot.
  Everything honors `prefers-reduced-motion` (no pulse, no glide) and `prefers-reduced-transparency`.

## Components

### Agent chat and navigation
The 60px header aligns the Tandem mark, current conversation, configured agent model/runtime status, current space,
running indicator, **Stop all agents**, needs-you count and menu. The searchable history sidebar starts new chats and
links to Activity, Spaces and agents, Memory and Settings. On narrow screens the history sidebar is hidden to keep
the conversation and composer usable.

Requests go through the existing task API and configured agent harness; status, plan-step progress, approvals,
results and change-review cards render in the conversation. Activity and task Details expose the full attempt history.

### Stopped strip
When the kill switch is engaged, a full-width red strip under the top bar says "All agents stopped" with
**Resume** (admins; others are told an admin can resume).

### Conversation
One column, at most 760px. Your messages are a filled bubble on the right with a "⋯" menu (copy, edit and send
again, save as playbook). Replies are plain text on the background, full width, Markdown rendered from text nodes
only (fenced code stays code, so a `# comment` is never a heading). Under each reply: one quiet route line (who
did the work and why: "Local · Qwen3.6 35B-A3B", "Claude · after tests failed") and small actions (Stop, Try
again, Details).

### Inline cards
One level only, never a card inside a card. The approval card shows the exact arguments in monospace with Approve
and Reject, and collapses to one line once decided. The Claude card says why the local model stopped and what it
may cost, with **Use Claude for this** and **Keep it local**. The changes card lists files with +/− counts, the
"done when" checklist (passed, failed, not checked, each with a one-line reason), a per-file diff with plain-CSS
syntax colors, and Apply/Discard; Apply is off while a "done when" command fails, with "Apply anyway" in the "⋯"
menu. The idea card has Accept and Not now (which asks for one optional line of feedback). Stock cards (snapshot,
analysis with an inline SVG chart, compare, watchlist, journal, the daily summary) always end with "Paper trading
and education only. Not investment advice." Agent reports with dates render as a dated list.

### Today (empty chat)
A greeting, one Today card built only from real data for the current space (a source that isn't connected is
left out, never filled in), the composer, and at most four suggestion chips drawn from real state.

### Composer
One rounded container: an auto-growing textarea ("Ask Tandem anything", up to 40% of the screen), then a row with
"+", removable pills for whatever is set (space, folder, Private, Plan first, Claude reviews, Done when), the
model in small text, and the round send button, which becomes a stop button while a task in this chat runs and
the box is empty. Enter sends; Shift+Enter is a new line; "/" at the start opens the command list above it.
Above the composer, a slim tray lists this chat's running tasks whose replies are scrolled away, each with a
jump link, elapsed time and Cancel.

### Popover and menu
Small, anchored to their control, 14px radius, soft shadow, arrow-key navigation, Esc closes and returns focus.
Used for the "+" menu, the space switcher, the folder picker, the menu button, Chats and the running indicator.

### Sheet
The only overlay for bigger things: a native `<dialog>`, centered on desktop (up to 720px wide, 85vh tall,
scrolling inside), a bottom sheet with a drag handle under 640px. It dims the chat, traps focus and gives it back on
close (Esc, the scrim, or the close button). Two sheets exist: **Activity** (Needs you, Running, Recent with a
filter; each row expands to its attempts) and **Settings** (one scrolling page with a row of jump links: General,
Models, Memory, Spaces and agents, Stocks, Alerts, Connected accounts, Folders, Account, People, Advanced, Keyboard
shortcuts). Hash links (`#settings/models`, `#activity`) open them, and the back button closes them.

### Command palette
Ctrl/Cmd+K: one search across commands, playbooks, chats, tasks, spaces and settings sections.

## Accessibility

WCAG 2.1 AA. Every control is a real button or link with a name; icon-only buttons have `aria-label` and the same
words as a tooltip. Focus rings are always visible. The conversation is a polite live region; approvals and the
kill switch are announced assertively. Tab order is top bar, chat history and navigation, conversation and composer,
with a skip link to the message box. Shortcuts: Ctrl/Cmd+K palette, Ctrl/Cmd+Shift+O new chat,
Ctrl/Cmd+, settings, Ctrl/Cmd+Shift+. stop all agents, Ctrl/Cmd+1 to 9 spaces, Esc closes the top overlay, "/"
focuses the composer. On phones (390px) tap targets are at least 44px and nothing scrolls sideways; diffs and code
scroll inside their own box.

## Credits for ideas

Two projects inspired ideas here, and nothing else came from them: no code, styles, assets, wording or colors.
Linger (github.com/simplexai-labs/linger) for showing long work running in the background beside a chat, with a
list of running tasks above the composer. LifeOS (github.com/danielmiessler/LifeOS) for writing down who you are
and what you are working toward so agents aim at it (Tandem's "About you"), testable "done when" criteria, and saved
prompts (Tandem's playbooks). Tandem's versions are written from scratch in plain words.
