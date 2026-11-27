---
version: 1
slug: "src-tandem-web-static-onboarding-html"
primary_target: "src/tandem/web/static/onboarding.html"
related_targets: ["src/tandem/web/static/dashboard.html"]
---

Scope: Tandem onboarding (first run, `/onboarding`), later inherited by the dashboard. Visitor mode: Operate.
Audience: developers running local models on their own machine, first run at a desk. Job: get a working local model configured and probed, optionally add Claude, scope a folder, write tandem.yaml. Success: a probed, ready local model in under five minutes.
Constraints: vanilla HTML/CSS/JS, no build step, works offline (self-hosted font), 127.0.0.1 only, keyboard-first, reduced motion/transparency/contrast honored, no invented claims.

Grounded list (resonance order): 1 railway signal-box interlocking panel; 2 aviation pre-flight checklist card; 3 labelled breaker panel; 4 component datasheet; 5 Braun instrument front panel; 6 ship's bridge night watch; 7 tandem cycling roadbook (literal reading). Assigned: 7.
Challenger verdicts: terminal-yellow-wayfinding WINS (both axes: onboarding is literally a chain of decision points; everyone reads airport signs). ikeda-datamatics declined (kept: tabular numerals at data density for readouts). crouwel-grid-specimen declined (kept: the grid is visible as a working armature). metro-typographic-tiles declined (kept: chrome deleted, the type is the control). labanotation declined. rw-manual-acetate-tab-board declined (kept: one hue owns one meaning).

## Direction contract
THESIS: Onboarding is a concourse of decision points. Each step is one overhead sign band showing only the choice ahead, refusing the category default of a centered card wizard with a progress bar and dots.
OWN-WORLD: Charcoal concourse ground (warm near-black), saturated signage yellow used only for the active band and the primary action, black humanist sans on yellow, white pictograms on black inset squares, hairline structural grid. Tabular numerals for every readout. No gradients, no glass, no cards.
STORY: The visitor sees their own machine read back to them, trusts the recommendation because the reason is stated in numbers, runs a live probe, and leaves with a model marked ready and a config they have read.
FIRST VIEWPORT: A full-width yellow band at the top reading "Your machine" with a monumental step numeral at the left edge and an arrow at the right edge pointing to the next decision. Below it, a departures-style board of detection rows (pictogram, label, value, status) resolving one by one. Primary action "Continue to local model" sits at the band's right edge.
FORM: terminal-yellow-wayfinding (challenger that beat assigned candidate 7, tandem cycling roadbook); seed b8f296b8. Raises from declined hands: tabular data density (ikeda), visible grid armature (crouwel), chrome-free type controls (metro), one hue one meaning (acetate).
Signature interaction: split-flap band update; each detection row flips from "checking" to its value as its probe returns; the band repaints when the step changes. Reduced motion: instant swap.
FINISH: unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
