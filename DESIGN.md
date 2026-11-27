---
name: Tandem
description: Local models do the legwork. Claude steps in when it matters.
colors:
  ground: "#1a1916"
  ground-2: "#22211d"
  ground-3: "#2c2a25"
  rule: "#3b3933"
  ink: "#f3f0e7"
  ink-2: "#bdb8aa"
  ink-3: "#8f8a7d"
  sign: "#ffcf00"
  sign-ink: "#121110"
  sign-ink-2: "#3d3400"
  go: "#2fb36b"
  stop: "#ff5a4e"
  inset: "#0c0c0b"
typography:
  band-title:
    fontFamily: "Atkinson Next, system-ui, sans-serif"
    fontSize: "clamp(1.75rem, 3.6vw, 3rem)"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "-0.025em"
  gate-numeral:
    fontFamily: "Atkinson Next, system-ui, sans-serif"
    fontSize: "4.5rem"
    fontWeight: 800
    lineHeight: 1
    letterSpacing: "-0.04em"
  body:
    fontFamily: "Atkinson Next, system-ui, sans-serif"
    fontSize: "1rem"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "normal"
  status:
    fontFamily: "Atkinson Next, system-ui, sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 700
    lineHeight: 1
    letterSpacing: "0.04em"
  mono:
    fontFamily: "ui-monospace, SF Mono, Cascadia Code, Menlo, monospace"
    fontSize: "0.875em"
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: "normal"
rounded:
  sm: "2px"
  md: "3px"
spacing:
  gutter: "clamp(16px, 4vw, 48px)"
  row: "56px"
components:
  button-sign:
    backgroundColor: "{colors.sign-ink}"
    textColor: "{colors.sign}"
    rounded: "{rounded.md}"
    padding: "0 18px 0 20px"
    height: "48px"
  button-on-ground:
    backgroundColor: "{colors.sign}"
    textColor: "{colors.sign-ink}"
    rounded: "{rounded.md}"
    height: "48px"
  button-stop:
    backgroundColor: "{colors.stop}"
    textColor: "#1a0503"
    rounded: "{rounded.md}"
    height: "38px"
  status-chip:
    backgroundColor: "{colors.ground-3}"
    textColor: "{colors.ink-2}"
    typography: "{typography.status}"
    rounded: "{rounded.sm}"
    padding: "7px 10px"
  input:
    backgroundColor: "{colors.ground}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "12px 14px"
    height: "48px"
---

# Design System: Tandem

## Overview

Tandem's screens are a concourse. The page ground is a warm near-black ceiling; the one thing that matters right now hangs across the top as a yellow sign band, with a monumental numeral in a black inset square at its left edge and the next action at its right edge, the arrow pointing past the edge it sits on. Below it, tasks and machine readings sit on a departures board: hairline-ruled rows, white pictograms on black squares, tabular numerals, and status chips that flip like split-flap letters when they change.

It is an Operate surface. Expression lives in exactly three places (the band, the flap, the pictograms); everything else is quiet so the decision in the band is unmissable.

## Colors

### Primary
`sign` (#ffcf00) means "the way forward" and nothing else: the active band, the primary action, the current step, the selected radio. Text on it is `sign-ink`.

### Neutral
`ground`, `ground-2`, `ground-3` step up for rows, panels and hover. `ink` is primary text; `ink-2` secondary (9.4:1); `ink-3` metadata only (5.3:1). `rule` draws hairlines. `inset` is the pictogram square and code wells.

### Named Rules
**One hue, one meaning.** Yellow is wayfinding; green (`go`) is ready / done; red (`stop`) is halt and error. The band turns red only when every agent is halted.

## Typography

One face, Atkinson Hyperlegible Next (self-hosted, variable 200 to 800), chosen for signage-grade legibility. Hierarchy comes from weight and size: band titles 700 at up to 3rem with -0.025em tracking, gate numerals 800 at 4.5rem, body 400 at 1rem/1.5. Status chips are 700 uppercase at 0.8125rem with +0.04em tracking. Monospace appears only for code, diffs, arguments and the audit log. All numerals are tabular.

## Layout

A single gutter token (`clamp(16px, 4vw, 48px)`). Board rows are at least 56px tall with a 1px `rule` between them. The dashboard is a two-column grid (tasks, then a 400px "Needs you" column) that stacks below 1100px with decisions first. Under 720px the band stops being sticky and keeps only the next decision.

## Elevation & Depth

Flat. The only shadow is under the sticky band (`0 10px 24px -12px rgb(0 0 0 / 0.6)`), so content visibly passes beneath the sign.

## Shapes

Nearly square: 2px on chips and pictograms, 3px on buttons, panels and inputs. No pills, no cards inside cards.

## Components

### Buttons
Sign buttons are black panels with yellow type and a trailing arrow (`button-sign`); on the dark ground the primary flips to yellow with black type (`button-on-ground`). Quiet buttons are a 1px inset rule. Every button scales to 0.97 on press over 140ms. Disabled band buttons become an outlined ghost on the yellow rather than a muddy translucent fill.

### Chips
Status chips name the state in one or two words (Found, Running, Held, Needs you). Their text flips like a split-flap when the state changes.

### Inputs / Fields
48px tall, `ground` fill, 1px `rule` border, yellow caret and focus ring.

### Navigation
The route strip under the band lists the decisions ahead as numbered squares: yellow for the current step, green with a check for completed steps, muted for steps ahead.

### Signature: the sign band
Gate numeral, title, one-line status, and one action. On the dashboard it reports what needs you; it turns red with "All agents halted" and a Resume action when the kill switch is engaged.

## Do's and Don'ts

### Do:
- Put the single next decision in the band, and nothing else.
- State reasons in numbers ("fits fully in your 8 GB GPU", "147 tok/s").
- Respect `prefers-reduced-motion` (flaps become instant swaps; step changes cross-fade).

### Don't:
- Use yellow for decoration, emphasis, or anything that isn't the way forward.
- Add cards, gradients, glass, or eyebrow labels.
- Animate anything repeated many times a day beyond the flap.
