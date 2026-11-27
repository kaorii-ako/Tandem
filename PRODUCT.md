# Product

<!-- impeccable:product-schema 1 -->

> Inferred from the project brief without an interview; the user asked for an unattended build.
> Facts marked (inferred) should be confirmed.

## Platform

web

## Stack

delegated: plain HTML, CSS and vanilla JS served by the FastAPI daemon on 127.0.0.1, no build step (the brief asks for boring, readable code).

## Users

Developers and technical tinkerers who run local models on their own hardware (Ollama, llama.cpp, LM Studio) and want an agent working on scoped folders on their behalf, including overnight. (inferred: comfortable with a terminal, care about privacy and cost.)

## Product Purpose

Tandem is a local-first autonomous agent workspace. A background daemon runs agents on local models and brings in Claude only when objective signals say the local attempt failed. Success: the agent does useful work on a scoped folder overnight, safely, cheaply, and reversibly.

## Positioning

"Local models do the legwork. Claude steps in when it matters." Escalation is driven by objective signals (malformed tool calls, failing tests, loops), never self-reported confidence. Private data can be pinned so it never leaves the machine.

## Operating Context

First run happens on the user's own machine at a desk: `tandem up` opens the onboarding page in a browser on localhost. Afterwards the dashboard is checked occasionally (approvals, proposals, spend, kill switch), often in the morning after an overnight run.

## Capabilities and Constraints

- Detects OS, CPU, RAM, GPU/VRAM, disk, local runtimes and installed models; recommends a model that fits; probes it live (tok/s, JSON validity, tool calls).
- Claude is optional; the API key comes from an environment variable and is never stored or displayed.
- Autonomy levels L0 (suggest), L1 (sandbox), L2 (approval always). Kill switch halts all agents in under a second.
- Binds to 127.0.0.1 only. Works offline.

## Brand Commitments

Name: Tandem. Tagline: "Local models do the legwork. Claude steps in when it matters." No logo exists. (inferred: voice is plain, precise, calm, no hype.)

## Evidence on Hand

None: no customers, benchmarks or testimonials exist. Do not invent any.

## Product Principles

1. Cheap first, verified always.
2. Objective signals over self-reported confidence.
3. Autonomy is granted, scoped, and reversible.
4. Degrade gracefully: offline is a normal state, not an error.

## Accessibility & Inclusion

WCAG 2.1 AA; keyboard-first; respects reduced motion, reduced transparency and increased contrast. (inferred)
