// Inline cards inside the agent's replies: approvals, Claude ask-first, changes, ideas, stock cards, Today.
// Model output is untrusted and is always added as text nodes, never as HTML.

import { $, ago, api, btn, chip, diffView, elapsed, h, icon, iconBtn, md, money, num, say, short, signed, fill } from "./core.js";
import { menuItems, popover } from "./overlay.js";

export const hooks = { refresh: () => {}, prefill: () => {}, send: () => {}, openActivity: () => {}, openSettings: () => {},
  status: () => null, settings: () => null, user: () => ({ admin: true }) };

export const LIVE = { queued: "Queued", running: "Working", waiting_approval: "Needs you", held_for_claude: "Waiting for your OK",
  done: "Done", failed: "Couldn't finish", cancelled: "Stopped" };
export const KIND = { running: "run", waiting_approval: "warn", held_for_claude: "warn", done: "go", failed: "stop", cancelled: "" };
const decided = new Map();  // approval id -> one-line summary, so a decided card collapses at once
const decidedFor = new Map();  // task id -> approval ids decided here, so the line stays after the card is gone

const act = (fn) => async (e) => {
  const b = e.currentTarget;
  b.disabled = true;
  try { await fn(b); } catch (x) { say(x.message); b.disabled = false; b.closest(".card")?.querySelector(".err")?.replaceChildren(x.message); }
};

export function routeText(t) {
  const r = t.run;
  if (!r) return t.tags?.includes("capture") ? "Quick capture · your words, no model" : "";
  const who = r.provider === "claude_code" ? "Claude Code (subscription CLI)"
    : r.provider === "claude" ? `Claude · ${r.model}` : r.model === "quick capture" ? "Quick capture" : `Local · ${r.model}`;
  const esc = t.signals?.length ? ` · after ${t.signals.map((s) => s.replaceAll("_", " ")).join(", ")}` : "";
  return `${who}${r.role && r.role !== "worker" ? ` · ${r.role}` : ""}${esc}${t.pin_local ? " · private" : ""}`;
}

// ---------- a task's reply ----------

export function taskReply(t, m, opts = {}) {
  const body = h("div", { class: "reply", "data-task": t.id });
  const author = m.role === "agent" ? h("p", { class: "author" }, m.text) : null;
  if (author) body.append(author);
  const tools = h("div", { class: "reply-tools" });
  if (t.status === "queued") body.append(statusLine(t, "Agent is queued and will start when a worker is available"));
  if (t.status === "running") body.append(runningLine(t));
  for (const id of decidedFor.get(t.id) || []) {
    if (!(t.approvals || []).some((a) => a.id === id)) body.append(h("p", { class: "decided" }, icon("check"), decided.get(id)));
  }
  if (t.status === "waiting_approval" && t.approvals?.length) {
    body.append(h("p", {}, "I need your OK before I do this:"));
    for (const a of t.approvals) body.append(approvalCard(a));
  }
  if (t.status === "held_for_claude") body.append(askFirstCard(t));
  if (t.status === "failed" || t.status === "cancelled") {
    body.append(h("p", { class: "muted" }, t.result || "Stopped."));
    if (t.draft_files?.length) body.append(changesCard(t, true));
    else if (t.criteria?.length) body.append(criteriaList(t.criteria));
    if (m.role === "user") tools.append(btn("Try again", "plain", () => hooks.prefill(m.text), "retry"));
  }
  if (t.status === "done") {
    const card = m.kind === "agent_report" ? reportCard(t) : null;
    body.append(card || md(t.result || "Done."));
    if (t.files?.length) body.append(changesCard(t, false));
    else if (t.criteria?.length) body.append(criteriaList(t.criteria));
  }
  const route = routeText(t);
  body.append(h("p", { class: "routeline" }, [route, `#${short(t.id)}`].filter(Boolean).join(" · ")));
  if (["queued", "running", "waiting_approval"].includes(t.status)) {
    tools.append(btn("Stop", "plain", act(async () => { await api(`/api/tasks/${t.id}/cancel`, {}); say("Task stopped"); hooks.refresh(true); }), "stop"));
  }
  tools.append(btn("Details", "plain", (e) => toggleDetail(t.id, body, e.currentTarget), "chevron"));
  body.append(tools);
  if (opts.open) toggleDetail(t.id, body, tools.lastChild);
  return body;
}

function statusLine(t, text) {
  return h("p", { class: "statusline" }, h("span", { class: "pulse", "aria-hidden": "true" }), text);
}

export function runningLine(t) {
  const steps = Object.values(t.steps || {}).reduce((a, n) => a + n, 0);
  const what = steps ? `plan step ${(t.steps.done || 0) + 1} of ${steps}` : `step ${(t.run?.steps || 0) + 1}`;
  const el = h("p", { class: "statusline running", "data-since": t.run?.started_at || t.updated_at },
    h("span", { class: "pulse", "aria-hidden": "true" }), `Agent working · ${what} · `, h("span", { class: "tick" }, elapsed(t.updated_at)));
  return el;
}

async function toggleDetail(id, body, b) {
  const open = body.querySelector(".detail");
  if (open) { open.remove(); b?.setAttribute("aria-expanded", "false"); return; }
  b?.setAttribute("aria-expanded", "true");
  body.append(await taskDetail(id));
}

export async function taskDetail(id) {
  const d = await api(`/api/tasks/${id}`);
  const t = d.task;
  const ladder = h("ol", { class: "ladder" }, d.runs.map((r) => h("li", {},
    h("span", { class: `rung ${["claude", "claude_code"].includes(r.provider) ? "claude" : ""}`,
      "aria-label": `rung ${r.attempt}` }, String(r.attempt)),
    h("div", {}, h("p", { class: "who" }, `${r.role} · ${r.provider === "claude_code" ? "Claude Code" : r.provider === "claude" ? "Claude" : "local"} · ${r.model}`,
      r.fail_signal ? h("span", { class: "sig" }, ` · ${r.fail_signal.replaceAll("_", " ")}`) : null),
    h("p", { class: "why" }, `${r.route_reason}${r.fail_detail ? ` · ${r.fail_detail.slice(0, 240)}` : ""}${r.tainted ? " · read untrusted content" : ""}`),
    h("p", { class: "fit" }, `${r.steps} steps · $${r.cost_usd.toFixed(4)} · ${r.status}`)))));
  const withDiff = [...d.runs].reverse().find((r) => r.has_sandbox && r.diff);
  const v = d.view;  // finished changes get the same Review / Apply / Discard card as in the chat
  const changes = v && (v.files?.length || v.draft_files?.length) ? changesCard(v, !v.files?.length) : null;
  return h("div", { class: "detail" },
    h("p", { class: "muted spec" }, t.spec.slice(0, 600)),
    d.runs.length ? ladder : h("p", { class: "muted" }, "No attempts yet."),
    d.children.length ? h("ol", { class: "steps" }, d.children.map((c) => h("li", {}, chip(LIVE[c.status] || c.status, KIND[c.status]), " ", c.title))) : null,
    d.can_allow_claude ? h("div", { class: "actions" }, allowBtn(id)) : null,
    changes || (withDiff ? h("details", { class: "dfile-wrap" }, h("summary", {}, "Last diff"), diffView(withDiff.diff)) : null));
}

// ---------- approvals (L2: always a person) ----------

export function approvalCard(a) {
  if (decided.has(a.id)) return h("p", { class: "decided" }, icon("check"), decided.get(a.id));
  let args = a.args;
  try { args = JSON.stringify(JSON.parse(a.args), null, 2); } catch {}
  const what = a.tool.replaceAll("_", " ");
  const decide = (approve) => act(async (b) => {
    await api(`/api/approvals/${a.id}`, { approve });
    decided.set(a.id, `${approve ? "Approved" : "Rejected"} · ${what}`);
    const k = a.task_id || b.closest("[data-task]")?.dataset.task;
    if (k) decidedFor.set(k, [...(decidedFor.get(k) || []), a.id]);
    say(approve ? `Approved: ${what}` : `Rejected: ${what}`);
    b.closest(".card").replaceWith(approvalCard(a));
    hooks.refresh(true);
  });
  return h("div", { class: "card approval", role: "group", "aria-label": `Approval needed: ${what}` },
    h("p", { class: "card-title" }, icon("shield"), `Tandem wants to ${what}`),
    a.title ? h("p", { class: "muted small" }, `for “${a.title}”`) : null,
    h("pre", { class: "args", tabindex: "0", "aria-label": "Exact arguments" }, args),
    a.tainted ? h("p", { class: "warnline" }, icon("warn"), "Asked after reading untrusted content (a file, page or email). Read the arguments, not the reason.") : null,
    a.rationale ? h("p", { class: "muted small" }, `Agent's reason (unverified): ${a.rationale.slice(0, 300)}`) : null,
    h("div", { class: "actions" }, btn("Approve", "primary", decide(true)), btn("Reject", "quiet", decide(false))),
    h("p", { class: "err", role: "alert" }));
}

// ---------- Claude asks first ----------

function allowBtn(id) {
  return btn("Use Claude for this", "primary", act(async () => {
    await api(`/api/tasks/${id}/allow-claude`, {}); say("Claude allowed for this task"); hooks.refresh(true);
  }));
}

export function askFirstCard(t) {
  const s = hooks.status(), set = hooks.settings();
  const signals = (t.signals || []).map((x) => x.replaceAll("_", " "));
  const why = signals.length ? `The local model stopped on: ${[...new Set(signals)].join(", ")}.` : (t.result || "The local model couldn't finish.");
  if (!t.can_allow_claude) {
    const admin = hooks.user().admin;
    return h("div", { class: "card ask" }, h("p", { class: "card-title" }, icon("pause"), "Held"),
      h("p", {}, t.result || "Waiting for Claude."),
      h("div", { class: "actions" }, admin ? btn("Set up Claude", "quiet", () => hooks.openSettings("general"))
        : btn("Add your model account", "quiet", () => hooks.openSettings("account"))));
  }
  const cap = set?.budget?.per_task_usd ?? null;
  return h("div", { class: "card ask", role: "group", "aria-label": "Claude needs your OK" },
    h("p", { class: "card-title" }, icon("pause"), "Claude could take this, with your OK"),
    h("p", {}, why),
    t.result && signals.length ? h("p", { class: "muted small" }, t.result.slice(0, 300)) : null,
    h("p", { class: "muted small" }, cap != null ? `Cost: unknown until it runs; this task stops at your $${Number(cap).toFixed(2)} per-task cap${s?.spent_today != null ? ` ($${s.spent_today.toFixed(2)} of $${s.daily_cap.toFixed(2)} spent today)` : ""}.`
      : "Cost: unknown until it runs; your spending caps still apply."),
    h("div", { class: "actions" }, allowBtn(t.id),
      btn("Keep it local", "quiet", act(async () => { await api(`/api/tasks/${t.id}/cancel`, {}); say("Kept local. The task is stopped and its sandbox kept."); hooks.refresh(true); }))),
    h("p", { class: "err", role: "alert" }));
}

// ---------- changes and "done when" ----------

export function criteriaList(items) {
  const label = { passed: "Passed", failed: "Failed", unchecked: "Not checked" };
  return h("ul", { class: "criteria", "aria-label": "Done when" }, items.map((c) => h("li", { class: c.status },
    h("span", { class: "cmark", "aria-hidden": "true" }, icon(c.status === "passed" ? "check" : c.status === "failed" ? "x" : "dot")),
    h("span", { class: "ctext" }, c.kind === "command" ? h("code", {}, c.command) : c.text),
    h("span", { class: "cstate" }, label[c.status] + (c.reason ? ` · ${c.reason}` : "")))));
}

export function changesCard(t, draft) {
  const files = draft ? t.draft_files : t.files;
  const stats = t.file_stats || {};
  const holder = h("div", {});
  const failedCmd = (t.criteria || []).some((c) => c.kind === "command" && c.status === "failed");
  const tot = Object.values(stats).reduce((a, [p, m]) => [a[0] + p, a[1] + m], [0, 0]);
  // the card updates itself, so it is right in Activity too (the chat re-renders on refresh anyway)
  const settle = (line) => { actions?.replaceWith(line); fill(holder); warn?.remove(); hooks.refresh(true); };
  const applied = () => h("p", { class: "decided go" }, icon("check"), "Applied to your folder");
  const apply = (force) => act(async () => {
    if (failedCmd && !force) return;
    await api(`/api/tasks/${t.id}/apply`, force ? { force: true } : {}); say("Applied to your folder"); settle(applied());
  });
  const discard = async () => { await api(`/api/tasks/${t.id}/discard`, {}); say("Discarded"); settle(h("p", { class: "decided" }, "Discarded")); };
  const head = h("p", { class: "card-title" }, icon("files"),
    `${files.length} file${files.length === 1 ? "" : "s"} changed${draft ? " in an unfinished attempt" : ""}`,
    h("span", { class: "fstat" }, h("span", { class: "plus" }, `+${tot[0]}`), " ", h("span", { class: "minus" }, `−${tot[1]}`)));
  const list = h("ul", { class: "files" }, files.slice(0, 20).map((f) => h("li", {}, h("code", {}, f),
    stats[f] ? h("span", { class: "fstat" }, h("span", { class: "plus" }, `+${stats[f][0]}`), " ", h("span", { class: "minus" }, `−${stats[f][1]}`)) : null)));
  let actions;
  if (t.applied) actions = applied();
  else if (t.discarded) actions = h("p", { class: "decided" }, "Discarded");
  else {
    const review = btn("Review", "quiet", async (e) => {
      const b = e.currentTarget;
      if (holder.firstChild) { fill(holder); b.setAttribute("aria-expanded", "false"); return; }
      b.setAttribute("aria-expanded", "true");
      const d = await api(`/api/tasks/${t.id}`);
      const run = [...d.runs].reverse().find((r) => r.diff);
      fill(holder, diffView(run?.diff || ""));
    }, null, { "aria-expanded": "false" });
    const applyBtn = btn("Apply to folder", "primary", apply(false), null,
      failedCmd ? { disabled: true, title: "A “done when” command failed" } : {});
    const more = iconBtn("more", "More actions", (e) => popover(e.currentTarget, (el, close) => menuItems(el, [
      { label: "Apply anyway", icon: "warn", run: () => api(`/api/tasks/${t.id}/apply`, { force: true }).then(() => { say("Applied anyway"); settle(applied()); }, (x) => say(x.message)) },
      { label: "Discard changes", icon: "trash", run: () => discard().catch((x) => say(x.message)) },
    ], close), { label: "More actions" }));
    actions = h("div", { class: "actions" }, review, applyBtn,
      btn("Discard", "quiet", act(discard)),
      failedCmd ? more : null);
  }
  const warn = failedCmd && !t.applied && !t.discarded
    ? h("p", { class: "warnline" }, icon("warn"), "A “done when” command failed, so Apply is off. Use More actions to apply anyway.") : null;
  return h("div", { class: "card changes" }, head, list,
    t.criteria?.length ? criteriaList(t.criteria) : null, warn,
    holder, actions, h("p", { class: "err", role: "alert" }));
}

// ---------- ideas from the proactive loop ----------

export function proposalCard(p) {
  const fb = h("input", { type: "text", placeholder: "What should it do differently? (optional)", "aria-label": "Why not" });
  const form = h("div", { class: "decline", hidden: true }, fb,
    btn("Decline", "quiet", act(async () => { await api(`/api/proposals/${p.id}`, { approve: false, note: fb.value }); say("Declined"); hooks.refresh(true); })));
  return h("div", { class: "reply" }, h("div", { class: "card idea", role: "group", "aria-label": `Idea: ${p.title}` },
    h("p", { class: "card-title" }, icon("idea"), `An idea: ${p.title}`),
    h("p", {}, p.spec), h("p", { class: "muted small" }, `Why: ${p.why}`),
    h("div", { class: "actions" }, btn("Accept", "primary", act(async () => { await api(`/api/proposals/${p.id}`, { approve: true }); say("Accepted"); hooks.refresh(true); })),
      btn("Not now", "quiet", () => { form.hidden = false; fb.focus(); })),
    form), h("p", { class: "routeline" }, "Proactive idea · runs at most at L1 if you accept"));
}

// ---------- updates ----------

const STORE = { flatpak: "Your software store (or `flatpak update`) installs it.", source: "This copy runs from source: update it with `git pull`." };

export function updateCard(u) {
  const send = (when, said) => act(async () => { await api("/api/update/install", { when }); say(said); hooks.refresh(true); });
  if (u.news) {
    const n = u.news;
    const text = n.ok ? `Tandem updated to ${n.to}.` : n.rolled_back ? u.error || `Tandem went back to ${n.from}.` : u.error || `The update to ${n.to} didn't finish.`;
    return h("div", { class: "reply" }, h("div", { class: `card update${n.ok ? "" : " warn"}`, role: "group", "aria-label": "Update" },
      h("p", { class: "card-title" }, icon(n.ok ? "check" : "warn"), text),
      h("div", { class: "actions" }, btn("OK", "quiet", send("seen", "Noted")))));
  }
  const when = typeof u.when === "number" ? `Installs tonight at ${new Date(u.when * 1000).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })}.`
    : u.when === "now" ? "Installing as soon as the running agents stop…" : "";
  const how = u.installable ? null : h("p", { class: "muted small" }, STORE[u.kind] || "Download the new version to replace this one: ",
    STORE[u.kind] ? null : h("a", { href: "https://github.com/kaorii-ako/Tandem/releases/latest", target: "_blank", rel: "noopener noreferrer" }, "Tandem releases"));
  return h("div", { class: "reply" }, h("div", { class: "card update", role: "group", "aria-label": `Tandem ${u.available} is available` },
    h("p", { class: "card-title" }, icon("retry"), `Tandem ${u.available} is available (you have ${u.version})`),
    u.notes ? md(u.notes) : null, when ? h("p", { class: "muted small" }, when) : null, how,
    h("div", { class: "actions" },
      u.installable && u.when !== "now" ? btn("Update now", "primary", send("now", "Updating once agents stop")) : null,
      u.installable && typeof u.when !== "number" ? btn("Tonight", "quiet", send("tonight", "Will update tonight")) : null,
      btn("Skip this version", "quiet", send("skip", "Skipped")))),
    h("p", { class: "routeline" }, "Signed release from GitHub · your data is backed up first and restored if it fails"));
}

// ---------- agent reports ----------

function reportCard(t) {
  // An agent's report: lines with dates become a dated list; the rest stays Markdown.
  const lines = String(t.result || "").split("\n");
  const dated = lines.filter((l) => /\b\d{4}-\d{2}-\d{2}\b/.test(l));
  if (dated.length < 2) return null;
  const rest = lines.filter((l) => !dated.includes(l)).join("\n").trim();
  return h("div", { class: "card report" },
    h("ul", { class: "dated" }, dated.slice(0, 20).map((l) => {
      const d = l.match(/\d{4}-\d{2}-\d{2}/)[0];
      const urgent = /urgent/i.test(l);
      return h("li", { class: urgent ? "urgent" : "" }, h("time", { datetime: d }, d), h("span", {}, l.replace(d, "").replace(/^[\s:\-*]+/, "")));
    })), rest ? md(rest) : null);
}

// ---------- stocks (paper only; every number comes from the API) ----------

const DISCLAIMER = "Paper trading and education only. Not investment advice.";
const foot = () => h("p", { class: "disclaimer" }, DISCLAIMER);

export function stockSnapshotCard(d) {
  const r = d.regime, st = d.stats;
  const kind = { "risk on": "go", mixed: "warn", "risk off": "stop" }[r.label] || "";
  const setups = d.rows.flatMap((row) => row.setups.filter((s) => s.trade).map((s) => ({ sym: row.symbol, s })));
  return h("div", { class: "card stock" },
    h("p", { class: "card-title" }, icon("chart"), "Stock desk"),
    h("dl", { class: "stats" },
      h("div", {}, h("dt", {}, "Market"), h("dd", {}, chip(r.label, kind))),
      h("div", {}, h("dt", {}, "Paper equity"), h("dd", {}, money(st.equity))),
      h("div", {}, h("dt", {}, "Since start"), h("dd", {}, signed(st.return_pct, 2, "%"))),
      h("div", {}, h("dt", {}, "Open"), h("dd", {}, String(d.positions.length)))),
    h("p", { class: "muted small" }, `${d.rules.benchmark}: ${r.why}.`),
    setups.length ? h("ul", { class: "plainlist" }, setups.slice(0, 6).map(({ sym, s }) => h("li", {},
      h("button", { type: "button", class: "linkish", onclick: () => hooks.send(`/analyze ${sym}`) }, sym), ` · ${s.label}`)))
      : h("p", { class: "muted small" }, "No tradeable setups on the last bar."),
    d.positions.length ? h("ul", { class: "plainlist" }, d.positions.map((p) => h("li", {},
      `${p.symbol} ${p.side} ${p.qty} @ ${num(p.entry)} · stop ${num(p.stop)} · ${signed(p.r_now, 1, "R")}`))) : null,
    foot());
}

export function summaryCard(data) {
  const r = data.regime, st = data.stats;
  const size = { 1: "full size", 0.5: "half size", 0: "no new trades" }[r.factor] ?? "";
  return h("div", { class: "card stock" },
    h("p", { class: "card-title" }, icon("chart"), `After the close · ${data.day}`),
    h("dl", { class: "stats" },
      h("div", {}, h("dt", {}, "Market"), h("dd", {}, `${r.label}${size ? ` (${size})` : ""}`)),
      h("div", {}, h("dt", {}, "Paper equity"), h("dd", {}, money(st.equity))),
      h("div", {}, h("dt", {}, "Since start"), h("dd", {}, signed(st.return_pct, 2, "%")))),
    data.entries.length ? h("div", {}, h("p", { class: "label" }, "Entries"), h("ul", { class: "plainlist" }, data.entries.map((t) =>
      h("li", {}, `${t.side === "sell" ? "Shorted" : "Bought"} ${t.qty} ${t.symbol} at ${num(t.price)} · ${t.reason}`)))) : null,
    data.exits.length ? h("div", {}, h("p", { class: "label" }, "Exits"), h("ul", { class: "plainlist" }, data.exits.map((t) =>
      h("li", {}, `${t.side === "buy" ? "Covered" : "Sold"} ${t.qty} ${t.symbol} at ${num(t.price)} (${signed(t.r_multiple, 1, "R")}) · ${t.reason}`)))) : null,
    data.watch.length ? h("div", {}, h("p", { class: "label" }, "Watching"), h("ul", { class: "plainlist" }, data.watch.map((w) =>
      h("li", {}, h("button", { type: "button", class: "linkish", onclick: () => hooks.send(`/analyze ${w.symbol}`) }, w.symbol), ` · ${w.label}`)))) : null,
    !data.entries.length && !data.exits.length && !data.watch.length ? h("p", { class: "muted" }, "No setups today.") : null,
    foot());
}

// The daily chart: closes as a line (or candles when there is room), with 10/20 EMA, 50 SMA and AVWAP.
export function chartSvg(c, { w = 640, hgt = 220 } = {}) {
  const n = c.close.length;
  const all = [...c.high, ...c.low, ...c.ema10, ...c.ema20, ...c.sma50, ...c.avwap].filter((x) => x != null);
  const lo = Math.min(...all), hi = Math.max(...all);
  const pad = 8, x = (i) => pad + (i * (w - pad * 2)) / Math.max(1, n - 1);
  const y = (v) => pad + (hgt - pad * 2) * (1 - (v - lo) / (hi - lo || 1));
  const NS = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("viewBox", `0 0 ${w} ${hgt}`);
  svg.setAttribute("class", "chart");
  svg.setAttribute("role", "img");
  const last = c.close[n - 1];
  svg.setAttribute("aria-label", `Daily closes for the last ${n} days, from ${c.days[0]} to ${c.days[n - 1]}; last close ${num(last)}. Lines: 10 EMA, 20 EMA, 50 SMA and AVWAP from ${c.avwap_from}.`);
  const line = (vals, cls) => {
    let d = "", pen = false;
    vals.forEach((v, i) => { if (v == null) { pen = false; return; } d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`; pen = true; });
    const p = document.createElementNS(NS, "path");
    p.setAttribute("d", d); p.setAttribute("class", cls); p.setAttribute("fill", "none");
    svg.append(p);
  };
  for (const g of [0.25, 0.5, 0.75]) {
    const l = document.createElementNS(NS, "line");
    l.setAttribute("x1", pad); l.setAttribute("x2", w - pad); l.setAttribute("y1", pad + g * (hgt - pad * 2)); l.setAttribute("y2", pad + g * (hgt - pad * 2));
    l.setAttribute("class", "grid"); svg.append(l);
  }
  const bw = (w - pad * 2) / n;
  if (bw >= 3) {  // candles
    for (let i = 0; i < n; i++) {
      const up = c.close[i] >= c.open[i];
      const wick = document.createElementNS(NS, "line");
      wick.setAttribute("x1", x(i)); wick.setAttribute("x2", x(i)); wick.setAttribute("y1", y(c.high[i])); wick.setAttribute("y2", y(c.low[i]));
      wick.setAttribute("class", up ? "wick up" : "wick down"); svg.append(wick);
      const r = document.createElementNS(NS, "rect");
      const top = y(Math.max(c.open[i], c.close[i])), bot = y(Math.min(c.open[i], c.close[i]));
      r.setAttribute("x", (x(i) - bw * 0.35).toFixed(1)); r.setAttribute("width", (bw * 0.7).toFixed(1));
      r.setAttribute("y", top.toFixed(1)); r.setAttribute("height", Math.max(1, bot - top).toFixed(1));
      r.setAttribute("class", up ? "body up" : "body down"); svg.append(r);
    }
  } else line(c.close, "close");
  line(c.sma50, "ma sma50"); line(c.ema20, "ma ema20"); line(c.ema10, "ma ema10"); line(c.avwap, "ma avwap");
  return svg;
}

const legend = () => h("p", { class: "legend" },
  h("span", { class: "k ema10" }, "10 EMA"), h("span", { class: "k ema20" }, "20 EMA"),
  h("span", { class: "k sma50" }, "50 SMA"), h("span", { class: "k avwap" }, "AVWAP"));

export function analysisCard(a, { compact = false } = {}) {
  if (!a.ok) return h("div", { class: "card stock" }, h("p", { class: "card-title" }, icon("chart"), a.symbol), h("p", { class: "muted" }, a.why || "No data."), foot());
  const ck = a.checks, m = a.metrics;
  const tick = (ok, text) => h("li", { class: ok ? "passed" : "failed" }, h("span", { class: "cmark", "aria-hidden": "true" }, icon(ok ? "check" : "x")),
    h("span", { class: "ctext" }, text), h("span", { class: "cstate" }, ok ? "Yes" : "No"));
  const trade = a.setups.find((s) => s.trade);
  const up = a.change >= 0;
  return h("div", { class: `card stock analysis${compact ? " compact" : ""}`, "data-symbol": a.symbol },
    h("div", { class: "quote" }, h("p", { class: "sym" }, a.symbol),
      h("p", { class: "px" }, num(a.last)), h("p", { class: `chg ${up ? "up" : "down"}` }, `${signed(a.change)} (${signed(a.change_pct, 2, "%")})`),
      h("p", { class: "muted small" }, `close of ${a.day}`)),
    chartSvg(a.chart, compact ? { w: 360, hgt: 160 } : {}), legend(),
    h("ul", { class: "criteria" },
      tick(ck.above_sma50, `Above the 50-day SMA (${num(m.sma50)})`),
      tick(ck.above_sma200, `Above the 200-day SMA (${num(m.sma200)})`),
      tick(ck.beats_market, `Stronger than ${a.bench}${a.rs_vs_bench != null ? ` (${signed(a.rs_vs_bench, 1)} pts over 3 and 6 months)` : ""}`),
      tick(ck.moves_enough, `Moves enough (ADR ${num(m.adr, 1)}%)`)),
    h("p", { class: "label" }, "Setup"),
    a.setups.length ? h("ul", { class: "plainlist" }, a.setups.map((s) => h("li", {}, s.trade ? chip("Paper trade", "go") : chip("Watch"), " ", s.label)))
      : h("p", { class: "muted" }, `No setup: ${a.why_not.join("; ")}.`),
    a.plan ? h("p", { class: "plan" }, `${trade ? "The paper desk would" : "If it set up, the desk would"} buy ${a.plan.qty} at ${num(a.plan.entry)} with the stop at ${num(a.plan.stop)} `,
      `(risk ${num(a.plan.risk_per_share)} a share, ${a.plan.risk_pct}% of equity${a.plan.factor < 1 ? ` × ${a.plan.factor} for the market` : ""}).`) : null,
    !compact && a.news?.length ? h("div", {}, h("p", { class: "label" }, "Headlines"), h("ul", { class: "plainlist news" }, a.news.map((n) =>
      h("li", {}, n.link ? h("a", { href: n.link, target: "_blank", rel: "noopener noreferrer" }, n.title) : n.title, n.publisher ? h("span", { class: "muted small" }, ` · ${n.publisher}`) : null)))) : null,
    h("p", { class: "muted small" }, a.rules_note), foot());
}

export function watchlistCard(d) {
  return h("div", { class: "card stock" }, h("p", { class: "card-title" }, icon("chart"), "Watchlist"),
    d.rows.length ? h("table", { class: "wl" },
      h("thead", {}, h("tr", {}, h("th", { scope: "col" }, "Ticker"), h("th", { scope: "col" }, "Last"), h("th", { scope: "col" }, "Day"),
        h("th", { scope: "col", class: "opt" }, "vs 10 EMA"), h("th", { scope: "col", class: "opt" }, "vs 20 EMA"), h("th", { scope: "col" }, "Setup"))),
      h("tbody", {}, d.rows.map((r) => h("tr", {},
        h("th", { scope: "row" }, h("button", { type: "button", class: "linkish", onclick: () => hooks.send(`/analyze ${r.symbol}`), "aria-label": `Analyze ${r.symbol}` }, r.symbol)),
        r.ok ? [h("td", {}, num(r.last)), h("td", { class: r.change_pct >= 0 ? "up" : "down" }, signed(r.change_pct, 2, "%")),
          h("td", { class: "opt" }, signed(r.vs_ema10, 1, "%")), h("td", { class: "opt" }, signed(r.vs_ema20, 1, "%")),
          h("td", {}, r.setup ? chip(r.setup.length > 22 ? r.setup.slice(0, 22) + "…" : r.setup, r.trade ? "go" : "") : "–")]
          : h("td", { colspan: "5", class: "muted" }, r.why)))))
      : h("p", { class: "muted" }, "Nothing watched yet. Add tickers in Settings › Stocks."),
    foot());
}

export function journalCard(j) {
  const s = j.stats;
  return h("div", { class: "card stock" }, h("p", { class: "card-title" }, icon("book"), "Paper journal"),
    h("dl", { class: "stats" },
      h("div", {}, h("dt", {}, "Closed"), h("dd", {}, String(s.closed))),
      h("div", {}, h("dt", {}, "Win rate"), h("dd", {}, s.win_rate == null ? "–" : `${num(s.win_rate, 0)}%`)),
      h("div", {}, h("dt", {}, "Average R"), h("dd", {}, s.avg_r == null ? "–" : signed(s.avg_r, 2, "R"))),
      h("div", {}, h("dt", {}, "Expectancy"), h("dd", {}, s.expectancy_r == null ? "–" : `${signed(s.expectancy_r, 2, "R")} a trade`))),
    s.best ? h("p", { class: "muted small" }, `Best ${s.best.symbol} ${signed(s.best.r_multiple, 1, "R")} · worst ${s.worst.symbol} ${signed(s.worst.r_multiple, 1, "R")} · total ${money(s.total_pnl)}`) : null,
    j.trades.length ? h("ul", { class: "plainlist" }, j.trades.slice(0, 10).map((t) => h("li", {},
      `${t.day} · ${t.symbol} ${t.side} ${t.qty} at ${num(t.price)} · ${signed(t.r_multiple, 1, "R")} · ${t.reason}`)))
      : h("p", { class: "muted" }, "No closed paper trades yet."),
    foot());
}

// ---------- Today (empty chat) ----------

const SECTION_LABEL = { needs: "Needs you", calendar: "Today", coursework: "Due soon", email: "Waiting for a reply", issues: "Issues due",
  report: "Latest report", ci: "Failing CI", prs: "Pull requests", changes: "Changes to review", regime: "Market",
  account: "Paper account", setups: "Setups", alerts: "Price alerts" };

export function todayCard(d, onItem) {
  const secs = Object.entries(d.sections).filter(([, s]) => s.items.length || s.error);
  if (!secs.length) return null;
  return h("section", { class: "today", "aria-label": "Today" }, h("h2", { class: "today-h" }, "Today"),
    secs.map(([k, s]) => h("div", { class: "tsec" },
      h("p", { class: "label" }, SECTION_LABEL[k] || k, s.source && k !== "needs" ? h("span", { class: "src" }, ` · ${s.source}`) : null),
      s.error ? h("p", { class: "muted small" }, `Couldn't read ${s.source}: ${s.error}`) : null,
      h("ul", {}, s.items.map((it) => h("li", {}, h("button", { type: "button", class: "titem", onclick: () => onItem(it) }, it.text)))))));
}
