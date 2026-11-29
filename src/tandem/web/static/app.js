// Tandem app: chat with your agents, watch them work, approve what matters. Vanilla JS, no build step.

import { avatar, TANDEM } from "./avatars.js";
import { orb } from "./orb.js";
const TOKEN = document.querySelector('meta[name="tandem-token"]').content;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const $ = (s, el = document) => el.querySelector(s);

// ---------- helpers ----------

async function api(path, body) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Tandem-Token": TOKEN },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  if (!r.ok) throw new Error(typeof data.detail === "string" ? data.detail : data.error || r.statusText);
  return data;
}
function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}
const icon = (id) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("aria-hidden", "true");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", `#i-${id}`);
  s.append(u);
  return s;
};
const say = (m) => { $("#live").textContent = m; };
const short = (id) => (id ? id.slice(-8) : "");
const btn = (label, cls, onclick, ic) => h("button", { class: `btn small ${cls || ""}`, type: "button", onclick }, ic ? icon(ic) : null, label);
function ago(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
function statusChip(text, kind = "") { return h("span", { class: `status ${kind}` }, text); }
async function waitJob(job, onTick) {
  for (;;) {
    const j = await api(`/api/jobs/${job.id}`);
    onTick?.(j);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new Error(j.error || j.message || "failed");
    await new Promise((r) => setTimeout(r, 600));
  }
}

function flap(el, text) { el.textContent = String(text); }

function diffView(diff) {
  const pre = h("pre", { class: "diff mono" });
  for (const line of diff.split("\n").slice(0, 1500)) {
    const cls = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : "";
    pre.append(cls ? h("span", { class: cls }, line) : line, "\n");
  }
  return pre;
}

// ---------- shell: status, kill switch, navigation ----------

let status = null, settings = null;
const VIEWS = { chat: "Chat", tasks: "Tasks", spaces: "Spaces", stocks: "Stocks", account: "Account", models: "Models", memory: "Memory", settings: "Settings" };
let view = "chat";

// Public mode: non-admins don't see the machine's models, settings or the shared paper desk.
const ADMIN_VIEWS = ["stocks", "models", "settings"];
function applyUser(u) {
  if (!u) return;
  for (const v of ADMIN_VIEWS) $(`.nav a[data-view="${v}"]`).closest("li").hidden = !u.admin;
  $(`.nav a[data-view="account"]`).closest("li").hidden = !u.public;
  $("#scope").closest("label").hidden = !u.admin;  // folders on this machine are the admin's
  $("#opt-review").closest("label").hidden = !(u.admin || u.own_model);  // a review needs a model account
  if (!u.public && view === "account") location.hash = "#chat";
  let who = $("#who");
  if (u.public && !who) {
    who = h("div", { class: "who", id: "who" }, h("span", {}, `Signed in as ${u.name}`),
      h("button", { type: "button", class: "linkish", onclick: async () => { await api("/api/auth/logout", {}).catch(() => {}); location.href = "/login"; } }, "Sign out"));
    $(".side-foot").prepend(who);
  }
  if (!u.admin && ADMIN_VIEWS.includes(view)) location.hash = "#chat";
}

function renderStatus() {
  const s = status;
  if (!s) return;
  applyUser(s.user);
  const need = s.approvals + s.proposals;
  const via = { account: "Anthropic account", google_cloud: "Google Cloud", vertex: "Vertex AI", api_key: "API key" }[s.claude_auth];
  $("#engine-text").textContent = `${s.local_model} on ${s.managed ? "Tandem's llama.cpp" : s.provider}` +
    (s.harness !== "builtin" ? ` via ${s.harness}` : "") + (s.claude_model ? ` · Claude via ${via}` : " · local-only");
  $("#engine").title = $("#engine-text").textContent;
  $("#dot").className = `dot${s.killed ? " stop" : s.daemon ? "" : " off"}`;
  $("#spend").textContent = s.spent_today == null ? "" : `$${s.spent_today.toFixed(2)} of $${s.daily_cap.toFixed(2)} Claude spend today`;
  const k = $("#kill");
  k.disabled = s.killed;
  k.lastChild.textContent = s.killed ? "Halted" : "Stop all agents";
  const bt = $("#b-tasks");
  bt.hidden = !need; bt.textContent = need;
  // the band: what needs you, or which view you're in
  const band = $("#band");
  band.classList.toggle("halted", s.killed);
  band.classList.toggle("calm", !s.killed && need === 0);
  const running = s.counts.running || 0;
  band.classList.toggle("nogate", !s.killed && !need && !running);
  flap($("#gate"), s.killed ? "!" : need || running || "");
  flap($("#band-title"), s.killed ? "All agents halted" : need ? `${need} decision${need === 1 ? "" : "s"} need${need === 1 ? "s" : ""} you` : VIEWS[view]);
  $("#band-sub").textContent = s.killed ? "Nothing runs until you resume. Sandboxes are kept."
    : [running ? `${running} working` : "Idle", s.counts.queued ? `${s.counts.queued} queued` : null,
       s.counts.held_for_claude ? `${s.counts.held_for_claude} held` : null].filter(Boolean).join(" · ");
  const act = $("#band-action");
  act.hidden = !((s.killed && s.user?.admin !== false) || need);
  $("#band-action-label").textContent = s.killed ? "Resume agents" : "Review";
}

$("#kill").addEventListener("click", async () => {
  const t0 = performance.now();
  await api("/api/kill", {}).catch(() => {});
  say(`All agents halted in ${Math.round(performance.now() - t0)} ms`);
  refresh();
});
$("#band-action").addEventListener("click", async () => {
  if (status?.killed) { await api("/api/kill/release", {}); say("Agents resumed"); return refresh(); }
  location.hash = view === "chat" ? "#chat" : "#tasks";
  if (view === "chat") $(".needs-me")?.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth" });
});

function route() {
  const v = (location.hash || "#chat").slice(1);
  view = VIEWS[v] ? v : "chat";
  for (const k of Object.keys(VIEWS)) {
    $(`#v-${k}`).hidden = k !== view;
    const a = $(`.nav a[data-view="${k}"]`);
    if (k === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  renderStatus();
  ({ chat: loadChat, tasks: loadTasks, spaces: loadSpaces, stocks: loadStocks, account: loadAccount, models: loadModels, memory: loadMemory, settings: loadSettings })[view]();
  if (view === "chat") $("#msg").focus();
}
addEventListener("hashchange", route);

// ---------- chat ----------

let chatSig = "", chatData = null;

let whoami = null;
async function loadChat() {
  if (!whoami) whoami = await api("/api/auth/me").catch(() => ({ admin: true }));
  if (!settings && (!whoami.public || whoami.admin)) settings = await api("/api/settings").catch(() => null);
  fillScopes();
  await fillSpaces();
  await refreshChat(true);
}

async function fillSpaces() {
  const sel = $("#space");
  const d = await api("/api/spaces").catch(() => ({ spaces: [] }));
  const keep = conv.space;
  sel.replaceChildren(h("option", { value: "" }, "No space"), ...d.spaces.map((s) => h("option", { value: s.id }, s.name)));
  sel.value = d.spaces.some((s) => s.id === keep) ? keep : "";
  sel.closest("label").hidden = !d.spaces.length;
  spaceList = d.spaces;
  renderChats();
  if (!sel.dataset.wired) {
    sel.dataset.wired = "1";
    sel.addEventListener("change", () => { if (sel.value !== conv.space) openConv({ space: sel.value, agent: "" }); });
  }
}

// conversations: Tandem (general), each space's room, and a direct message with each agent
let spaceList = [];
let conv = (() => { try { return JSON.parse(localStorage.getItem("tandem.conv")) || { space: "", agent: "" }; } catch { return { space: "", agent: "" }; } })();
const sameConv = (c) => c.space === conv.space && c.agent === conv.agent;
function persona() {
  for (const s of spaceList) {
    const a = s.agents.find((x) => x.id === conv.agent);
    if (a) return { name: a.name, where: s.name, about: a.instructions, av: (cls) => avatar(a.id, cls), agent: a, space: s };
  }
  const s = spaceList.find((x) => x.id === conv.space);
  if (s) return { name: s.name, where: "room", about: s.description, av: (cls) => avatar(s.id, cls), space: s };
  return { name: "Tandem", where: "", about: "", av: (cls) => avatar("tandem", cls, TANDEM) };
}
function openConv(c) {
  conv = c;
  try { localStorage.setItem("tandem.conv", JSON.stringify(c)); } catch {}
  $("#space").value = c.space;
  renderChats(); refreshChat(true); $("#msg").focus();
}
function renderChats() {
  if (conv.agent && !spaceList.some((s) => s.agents.some((a) => a.id === conv.agent))) conv = { space: "", agent: "" };
  if (conv.space && !spaceList.some((s) => s.id === conv.space)) conv = { space: "", agent: "" };
  const firstLine = (t) => (t || "").split(/(?<=[.!?])\s|\n/)[0];
  const item = (c, name, sub, av) => h("li", {}, h("button", { type: "button", class: "chat-item", "aria-current": sameConv(c) ? "true" : null, onclick: () => openConv(c) },
    av, h("span", { class: "chat-txt" }, h("b", {}, name), h("small", {}, sub))));
  const list = [item({ space: "", agent: "" }, "Tandem", "Your assistant for anything", avatar("tandem", "chat-av", TANDEM))];
  for (const s of spaceList) {
    list.push(h("li", { class: "chat-group" }, h("button", { type: "button", "aria-current": sameConv({ space: s.id, agent: "" }) ? "true" : null,
      onclick: () => openConv({ space: s.id, agent: "" }), title: `${s.name} room: every agent's work in this space` }, s.name)));
    for (const a of s.agents) list.push(item({ space: s.id, agent: a.id }, a.name, firstLine(a.instructions), avatar(a.id, "chat-av")));
    if (!s.agents.length) list.push(h("li", { class: "chat-none" }, h("a", { href: "#spaces" }, "Add an agent")));
  }
  $("#chats").replaceChildren(...list);
  const p = persona();
  $("#chat-title").replaceChildren(h("span", { class: "pill" }, p.av("pill-av"), h("b", {}, p.name),
    p.where ? h("small", {}, p.agent ? `in ${p.where}` : "room") : null, h("i", { class: "online", title: "Runs on your local model" })));
  $("#msg").placeholder = `Message ${p.name}`;
}

function fillScopes() {
  const sel = $("#scope"), keep = sel.value;
  sel.replaceChildren(h("option", { value: "" }, "No folder"));  // rebuilt so new grants show up without a reload
  for (const a of settings?.autonomy || []) {
    const name = a.path.split("/").filter(Boolean).pop() || a.path;
    sel.append(h("option", { value: a.path }, `${name} · ${a.level === "L1" ? "can edit a copy" : "read only"}`));
  }
  try { const last = keep || localStorage.getItem("tandem.scope"); if (last != null) sel.value = last; } catch {}
  if (sel.selectedIndex < 0) sel.value = "";
  if (!sel.dataset.wired) {
    sel.dataset.wired = "1";
    sel.addEventListener("change", () => { try { localStorage.setItem("tandem.scope", sel.value); } catch {} });
  }
}

async function refreshChat(force = false) {
  const d = await api(`/api/chat?space=${encodeURIComponent(conv.space)}&agent=${encodeURIComponent(conv.agent)}`);
  status = d.status; renderStatus();
  const sig = JSON.stringify([d.messages.map((m) => m.id), Object.values(d.tasks).map((t) => [t.status, t.updated_at, t.run?.steps]),
                              d.proposals.map((p) => p.id)]);
  if (sig === chatSig && !force) return;
  chatSig = sig; chatData = d;
  const box = $("#convo");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 120;
  box.replaceChildren(...renderConvo(d));
  if (atBottom || force) box.scrollTop = box.scrollHeight;
}

function renderConvo(d) {
  if (!d.messages.length && !d.proposals.length) return [emptyChat()];
  const out = [];
  for (const m of d.messages) {
    if (m.role === "user") {
      out.push(h("div", { class: "msg user" }, h("div", {},
        h("div", { class: "bubble" }, m.text),
        h("span", { class: "meta" }, ago(m.created_at)))));
      const t = d.tasks[m.task_id];
      if (t) out.push(agentReply(t, m));
    }
  }
  for (const p of d.proposals) out.push(proposalBubble(p));
  return out;
}

function emptyChat() {
  const folder = (settings?.autonomy || []).find((a) => a.level === "L1");
  const name = folder ? folder.path.split("/").pop() : null;
  const ideas = [
    name ? `Summarize what's in ${name} and what looks unfinished` : "Explain what a mixture-of-experts model is, briefly",
    name ? `Add tests for the most important function in ${name}` : "Write a shell one-liner that finds the 10 largest files here",
    name ? `Find TODO comments in ${name} and list them by file` : "Draft a checklist for setting up a new laptop",
  ];
  const per = persona(), sp = per.space;
  const byName = {
    school: ["Make a study plan for my exams this month", "Explain this topic like a patient tutor: photosynthesis", "Quiz me with 5 questions on what I'm studying"],
    dev: ["Check my repo: failing tests, TODOs, uncommitted work", "Review the last commit for bugs", "Write a README section on how to run this project"],
    life: ["Plan my week around what I told you matters", "Make a grocery list for 5 simple dinners", "Help me draft a polite reply declining an invite"],
    stocks: ["Pre-market plan for my watchlist (paper only)", "Explain what a stop loss is and how to size one", "Summarize my paper positions and their risk"],
  };
  const pickIdeas = sp && byName[sp.name.toLowerCase()];
  if (pickIdeas) ideas.splice(0, 3, ...pickIdeas);
  if (per.agent) ideas.splice(0, 3, "Do your usual routine now", "What can you help me with?", ...(pickIdeas || ideas).slice(0, 1));
  return h("div", { class: "empty-chat" },
    per.av("hero-av"),
    h("h2", {}, per.agent ? per.name : sp ? `${sp.name} room` : "What should we do?"),
    h("p", {}, per.agent ? (per.about || "").split("\n")[0].slice(0, 220)
      : sp ? `Everything you ask here is filed in ${sp.name}, with its memory and folder.`
      : "Runs on your own computer first. Tandem asks before using a cloud model, and changes wait for your review."),
    h("div", { class: "suggest" }, ideas.map((t) => h("button", { type: "button", onclick: () => { $("#msg").value = t; grow(); $("#msg").focus(); } }, t))));
}

const LIVE = { queued: "Queued", running: "Working", waiting_approval: "Needs you", held_for_claude: "Held", done: "Done", failed: "Couldn't finish", cancelled: "Stopped" };
const KIND = { running: "run", waiting_approval: "warn", held_for_claude: "warn", done: "go", failed: "stop", cancelled: "stop" };

function routeText(t) {
  const r = t.run;
  if (!r) return "";
  const who = r.provider === "claude" ? `Claude (${r.model})` : `${r.model}, local`;
  const esc = t.signals.length ? ` · after ${t.signals.map((s) => s.replaceAll("_", " ")).join(", ")}` : "";
  return `${who}${r.role !== "worker" ? ` · ${r.role}` : ""}${t.status === "running" ? ` · step ${r.steps}` : ""}${esc}`;
}

function agentReply(t, m) {
  const body = h("div", { class: "body" });
  const p = persona();
  const head = h("div", { class: "head" }, h("span", { class: "who" }, p.name), statusChip(LIVE[t.status], KIND[t.status]),
    h("span", { class: "via" }, routeText(t)), t.pin_local ? h("span", { class: "via" }, "· private") : null);
  body.append(head);
  const steps = Object.entries(t.steps || {});
  if (t.status === "queued") body.append(h("div", { class: "text muted" }, "On it. Waiting for a free agent."));
  if (t.status === "running") {
    body.append(h("div", { class: "text muted thinking" }, orb(t.run?.steps ? "working" : "composing", 20),
      steps.length ? `${t.steps.done || 0} of ${steps.reduce((a, [, n]) => a + n, 0)} plan steps done` : t.run?.steps ? `Working · step ${t.run.steps}` : "Thinking"));
  }
  if (t.status === "waiting_approval") {
    body.append(h("div", { class: "text" }, "I need your OK before I do this:"));
    for (const a of t.approvals) body.append(approvalCard(a));
  }
  if (t.status === "held_for_claude") {
    body.append(h("div", { class: "text muted" }, t.result || "Waiting for Claude."),
      h("div", { class: "actions" }, t.can_allow_claude ? allowClaudeBtn(t.id)
        : btn("Set up Claude", "quiet", () => { location.hash = "#settings"; })));
  }
  if (t.status === "failed" || t.status === "cancelled") {
    body.append(h("div", { class: "text muted" }, t.result || "Stopped."),
      h("div", { class: "actions" }, btn("Try again", "quiet", () => { $("#msg").value = m.text; grow(); $("#msg").focus(); })));
  }
  if (t.status === "done") {
    body.append(md(t.result || "Done."));
    if (t.files.length) body.append(changesCard(t));
  }
  return h("div", { class: "msg agent" }, p.av("avatar"), body);
}

// Model output is untrusted: build DOM nodes, never innerHTML. Handles **bold**, `code`, # headings,
// - and 1. lists, and ``` fenced blocks (shown verbatim: a "# comment" inside one is not a heading).
function md(text) {
  const out = h("div", { class: "text md" });
  let fence = null;
  for (const line of String(text).split("\n")) {
    if (/^\s*```/.test(line)) {
      if (fence) { out.append(fence); fence = null; }
      else fence = h("pre", { class: "mdpre" }, h("code", {}));
      continue;
    }
    if (fence) { fence.firstChild.append(line + "\n"); continue; }
    const m = line.match(/^\s*(#{1,4})\s+(.*)$/);
    const li = line.match(/^\s*[-*]\s+(.*)$/);
    const ol = line.match(/^\s*(\d{1,3})[.)]\s+(.*)$/);
    const el = m ? h("div", { class: "mdh" }) : li ? h("div", { class: "mdli" })
      : ol ? h("div", { class: "mdol", "data-n": `${ol[1]}.` }) : h("div", {});
    const body = m ? m[2] : li ? li[1] : ol ? ol[2] : line;
    for (const part of body.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
      if (!part) continue;
      if (part.startsWith("**") && part.endsWith("**")) el.append(h("strong", {}, part.slice(2, -2)));
      else if (part.startsWith("`") && part.endsWith("`")) el.append(h("code", {}, part.slice(1, -1)));
      else el.append(part);
    }
    if (!body.trim()) el.append("\u00a0");
    out.append(el);
  }
  if (fence) out.append(fence);  // an unclosed fence still shows its code
  return out;
}

// Claude only runs after a person says yes for that task; this is that yes.
function allowClaudeBtn(id) {
  return btn("Use Claude for this", "on-ground", async (e) => {
    const b = e.currentTarget; b.disabled = true;
    try { await api(`/api/tasks/${id}/allow-claude`, {}); say("Claude allowed for this task"); chatSig = ""; tasksSig = ""; refresh(); }
    catch (x) { say(x.message); b.disabled = false; }
  });
}

function markSvg() {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 256 256"); s.setAttribute("aria-hidden", "true");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", "#i-mark"); s.append(u);
  return s;
}

function approvalCard(a) {
  let args = a.args;
  try { args = JSON.stringify(JSON.parse(a.args), null, 2); } catch {}
  const decide = (approve) => async () => { await api(`/api/approvals/${a.id}`, { approve }); say(approve ? "Approved" : "Rejected"); refresh(); };
  return h("div", { class: "card needs-me" },
    h("b", {}, a.tool.replaceAll("_", " ")),
    h("pre", { class: "args mono" }, args),
    a.tainted ? h("div", { class: "warnline" }, icon("warn"), "Requested after reading untrusted content (a file, page or email)") : null,
    a.rationale ? h("p", { class: "note" }, `Agent's reason (unverified): ${a.rationale.slice(0, 300)}`) : null,
    h("div", { class: "actions" }, btn("Approve", "on-ground", decide(true)), btn("Reject", "quiet", decide(false))));
}

function changesCard(t) {
  const holder = h("div", {});
  const err = h("p", { class: "error", role: "alert" });
  const card = h("div", { class: "card" },
    h("b", {}, `${t.files.length} file${t.files.length === 1 ? "" : "s"} changed in a sandbox copy`),
    h("div", { class: "files" }, t.files.slice(0, 12).map((f) => h("code", {}, f))),
    holder,
    t.applied ? h("p", { class: "note" }, statusChip("Applied", "go"), "  written to your folder")
      : h("div", { class: "actions" },
        btn("Review changes", "quiet", async (e) => {
          if (holder.firstChild) { holder.replaceChildren(); return; }
          const d = await api(`/api/tasks/${t.id}`);
          const run = [...d.runs].reverse().find((r) => r.diff);
          holder.replaceChildren(diffView(run?.diff || ""));
        }),
        btn("Apply to folder", "on-ground", async (e) => {
          e.currentTarget.disabled = true;
          try { await api(`/api/tasks/${t.id}/apply`, {}); say("Applied to your folder"); chatSig = ""; refresh(); }
          catch (x) { err.textContent = x.message; }
        }),
        btn("Discard", "quiet", async () => { await api(`/api/tasks/${t.id}/discard`, {}); say("Discarded"); })),
    err);
  return card;
}

function proposalBubble(p) {
  const fb = h("input", { type: "text", placeholder: "Feedback (optional)", "aria-label": "Feedback" });
  const decide = (approve) => async () => { await api(`/api/proposals/${p.id}`, { approve, note: fb.value }); say(approve ? "Accepted" : "Declined"); chatSig = ""; refresh(); };
  return h("div", { class: "msg agent" }, avatar("tandem", "avatar", TANDEM), h("div", { class: "body" },
    h("div", { class: "head" }, h("span", { class: "who" }, "Tandem"), statusChip("Idea", "warn")),
    h("div", { class: "text" }, `While things were quiet I thought of something: ${p.title}`),
    h("div", { class: "card needs-me" }, h("p", { class: "note", style: "margin-top:0" }, p.spec), h("p", { class: "note" }, `Why: ${p.why}`),
      h("div", { style: "margin-top:10px" }, fb),
      h("div", { class: "actions" }, btn("Do it", "on-ground", decide(true)), btn("Not now", "quiet", decide(false))))));
}

const msg = $("#msg");
function grow() { msg.style.height = "auto"; msg.style.height = `${Math.min(msg.scrollHeight, innerHeight * 0.4)}px`; }
msg.addEventListener("input", grow);
msg.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
});
$("#composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = msg.value.trim();
  if (!text) return;
  const send = $("#send");
  send.disabled = true;
  try {
    await api("/api/chat", { text, agent: conv.agent || null, space: conv.agent ? null : conv.space || null, scope: $("#scope").value || null, pin_local: $("#opt-private").checked,
                             team: $("#opt-team").checked, review: $("#opt-review").checked });
    msg.value = ""; grow();
    await refreshChat(true);
  } catch (x) { say(x.message); alert_(x.message); }
  send.disabled = false; msg.focus();
});
function alert_(text) {
  const box = $("#convo");
  box.append(h("div", { class: "msg agent" }, avatar("tandem", "avatar", TANDEM), h("div", { class: "body" },
    h("div", { class: "text muted" }, `That didn't go through: ${text}`))));
  box.scrollTop = box.scrollHeight;
}

// ---------- tasks (the board) ----------

const LABEL = { queued: "Queued", running: "Working", waiting_approval: "Needs you", held_for_claude: "Held", done: "Done", failed: "Failed", cancelled: "Halted" };
const open = new Set();
let tasksSig = "", needsSig = "";

async function loadTasks() { tasksSig = needsSig = ""; await Promise.all([renderTasks(), renderNeeds(), renderAudit()]); }

async function renderNeeds() {
  const [apps, props] = await Promise.all([api("/api/approvals"), api("/api/proposals")]);
  const sig = JSON.stringify([apps.map((a) => a.id), props.map((p) => p.id)]);
  if (sig === needsSig) return;
  needsSig = sig;
  const items = apps.map((a) => h("div", { class: "item" }, h("div", { class: "note" }, `for “${a.title}”`), approvalCard(a)));
  for (const p of props) items.push(h("div", { class: "item" }, proposalBubble(p)));
  if (!items.length) items.push(h("p", { class: "empty" }, "Nothing waiting. External actions (email, network writes, deleting outside the sandbox) appear here before they happen."));
  $("#needs").replaceChildren(...items);
}

async function renderTasks() {
  const board = await api("/api/board");
  const order = ["waiting_approval", "running", "queued", "held_for_claude", "failed", "done", "cancelled"];
  const all = order.flatMap((k) => board[k]).filter((t) => !t.parent_id);
  const sig = JSON.stringify([all.map((t) => [t.id, t.status, t.updated_at]), [...open]]);
  if (sig === tasksSig) return;
  tasksSig = sig;
  $("#task-count").textContent = all.length ? `${all.length}` : "";
  if (!all.length) { $("#tasks").replaceChildren(h("p", { class: "empty" }, "No tasks yet. Ask for something in Chat.")); return; }
  const rows = [];
  for (const t of all) {
    const tags = JSON.parse(t.tags || "[]");
    rows.push(h("div", { class: "row", role: "button", tabindex: "0", "aria-expanded": open.has(t.id) ? "true" : "false",
      onclick: () => toggle(t.id), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(t.id); } } },
      statusChip(LABEL[t.status], KIND[t.status]),
      h("span", { class: "title" }, t.title, h("span", { class: "meta" }, [short(t.id), t.source, ...tags].join(" · "))),
      h("span", { class: "when" }, ago(t.updated_at))));
    if (open.has(t.id)) rows.push(await detail(t.id));
  }
  $("#tasks").replaceChildren(...rows);
}
function toggle(id) { open.has(id) ? open.delete(id) : open.add(id); tasksSig = ""; renderTasks(); }

async function detail(id) {
  const d = await api(`/api/tasks/${id}`);
  const t = d.task;
  const ladder = h("ol", { class: "ladder" }, d.runs.map((r) => h("li", {},
    h("span", { class: `rung ${r.provider === "claude" ? "claude" : ""}`, title: `rung ${r.attempt}` }, String(r.attempt)),
    h("span", {}, h("span", { class: "who" }, `${r.role} · ${r.provider}:${r.model}`),
      r.fail_signal ? h("span", { class: "sig" }, `  ${r.fail_signal.replaceAll("_", " ")}`) : null),
    h("span", { class: "fit" }, `${r.steps} steps · $${r.cost_usd.toFixed(4)}`),
    h("span", { class: "why" }, `Why: ${r.route_reason}${r.fail_detail ? ` · ${r.fail_detail.slice(0, 240)}` : ""}${r.tainted ? " · read untrusted content" : ""}`))));
  const withDiff = [...d.runs].reverse().find((r) => r.has_sandbox && r.diff);
  return h("div", { class: "detail" },
    h("p", { class: "note", style: "margin:12px 0" }, t.spec.slice(0, 600)), ladder,
    d.children.length ? h("div", { class: "board", style: "margin-top:14px" }, d.children.map((c, i) =>
      h("div", { class: "row", style: "grid-template-columns:28px 1fr auto;min-height:44px" },
        h("span", { class: "fit" }, String(i + 1)), h("span", {}, c.title), statusChip(LABEL[c.status], KIND[c.status])))) : null,
    t.result ? (() => { const r = md(t.result); r.classList.add("result"); return r; })() : null,
    d.can_allow_claude ? h("div", { class: "actions" }, allowClaudeBtn(id)) : null,
    withDiff ? diffView(withDiff.diff) : null,
    withDiff && t.status === "done" ? h("div", { class: "actions" },
      btn("Apply to folder", "on-ground", async (e) => { e.currentTarget.disabled = true; await api(`/api/tasks/${id}/apply`, {}).catch((x) => say(x.message)); say("Applied"); }),
      btn("Discard", "quiet", async () => { await api(`/api/tasks/${id}/discard`, {}); say("Discarded"); })) : null);
}

async function renderAudit() {
  const a = await api("/api/audit?n=40");
  $("#audit").replaceChildren(...a.entries.map((e) => h("div", {},
    h("span", {}, new Date(e.ts).toLocaleTimeString()), h("span", {}, e.actor), h("span", {}, e.event), h("span", { title: e.data }, e.data))));
}
$("#verify").addEventListener("click", async () => {
  const a = await api("/api/audit?n=1&verify=true");
  $("#verify-result").textContent = a.verified ? "chain intact" : `broken at entry ${a.broken_at}`;
});

// ---------- models ----------

const FIT = { fast: "Fast: all on GPU", moe: "Good: experts in RAM", offload: "Slow: split GPU/CPU", cpu: "CPU only", too_big: "Too big", unknown: "" };

async function loadModels() {
  const box = $("#models");
  box.replaceChildren(h("p", { class: "note" }, "Reading your machine…"));
  const d = await api("/api/models");
  const L = d.local, rec = d.recommendations, p = d.probe;
  const err = h("p", { class: "error", role: "alert" }), out = h("p", { class: "note" });
  const lead = h("div", { class: "lead" },
    h("div", {}, h("h2", {}, L.model || "No model"),
      h("p", { class: "note" }, `${L.managed ? "Tandem's llama.cpp" : L.provider} · ${L.base_url}` +
        (p && !p.error ? ` · last test ${p.tok_s} tok/s, ${p.ok ? "ready" : p.chat_only ? "chat only" : "partly ready"}` : "")),
      h("p", { class: "note" }, statusChip(d.running ? "Running" : "Stopped", d.running ? "go" : "warn")),
      h("p", { class: "note", id: "hw-use" }, usage(d.hardware))),
    L.managed ? h("div", { class: "actions" },
      d.running ? btn("Stop", "quiet", async () => { await api("/api/models/stop", {}); loadModels(); })
        : btn("Start", "on-ground", async (e) => {
          e.currentTarget.disabled = true; out.textContent = "Starting…";
          try { await waitJob(await api("/api/models/start", {}), (j) => { out.textContent = j.message || "Starting…"; }); loadModels(); }
          catch (x) { err.textContent = x.message; }
        }, "play")) : null);
  const rows = rec.chat.filter((m) => m.repo);
  const list = h("div", { class: "board models" }, rows.map((m) => {
    const here = (d.llama.models || []).some((f) => f.file === m.file);
    const current = L.managed && L.gguf === m.name;
    return h("div", { class: `row ${m.fit}`, style: "grid-template-columns:1fr auto auto auto" },
      h("span", {}, h("span", { class: "name" }, m.name), m.name === rec.pick ? h("span", { class: "tag" }, "Recommended") : null,
        here ? h("span", { class: "tag inst" }, "Downloaded") : null,
        h("span", { class: "why" }, [m.params, m.quant, m.note].filter(Boolean).join(" · "))),
      h("span", { class: "fit size" }, `${m.size_gb} GB`),
      h("span", { class: `fit ${m.fit}` }, FIT[m.fit]),
      current ? statusChip("In use", "go") : m.fit === "too_big" ? h("span", {}) :
        btn(here ? "Use" : `Get and use`, m.name === rec.pick ? "on-ground" : "quiet", (e) => useModel(m, e.currentTarget, out, err), here ? null : "down"));
  }));
  box.replaceChildren(lead, out, err,
    h("h2", {}, "Quantized models for this machine"),
    h("p", { class: "note", style: "margin-bottom:14px" }, `Sized against ${rec.budget.where}. Mixture-of-experts models keep their experts in system RAM and still run quickly. Switching downloads the file (verified), restarts llama.cpp and tests the model before Tandem uses it.`),
    list);
}

function usage(hw) {
  if (!hw) return "";
  const m = hw.memory, parts = (hw.gpus || []).map((g) => g.used_gb != null
    ? `${g.name.replace(/\s*\[.*\]/, "")}: ${g.used_gb} of ${g.vram_gb} GB video memory in use` : `${g.name}: ${g.vram_gb} GB`);
  if (m.total_gb) parts.push(`RAM: ${(m.total_gb - m.available_gb).toFixed(1)} of ${m.total_gb} GB in use`);
  return parts.join(" · ");
}

async function useModel(m, b, out, err) {
  b.disabled = true; err.textContent = "";
  try {
    const job = await api("/api/models/use", { name: m.name });
    await waitJob(job, (j) => {
      out.textContent = j.total ? `${j.message || "Downloading"} · ${Math.round(j.done / j.total * 100)}% of ${(j.total / 1e9).toFixed(1)} GB` : (j.message || "Working…");
    });
    say(`${m.name} is now in use`); loadModels(); refresh();
  } catch (x) { err.textContent = x.message; b.disabled = false; out.textContent = ""; }
}

// ---------- memory ----------

async function loadMemory(q = "") {
  const box = $("#memory");
  const input = h("input", { type: "text", value: q, placeholder: "Search memory…", "aria-label": "Search memory" });
  const go = () => loadMemory(input.value);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  const teach = h("input", { type: "text", placeholder: "e.g. Always run the tests before finishing", "aria-label": "Standing instruction" });
  const priv = h("input", { type: "checkbox", id: "mem-priv" });
  const items = await api(`/api/memory?q=${encodeURIComponent(q)}`);
  box.replaceChildren(
    h("div", { class: "searchbar" }, input, btn("Search", "quiet", go)),
    h("div", { class: "card", style: "max-width:760px;margin:0 0 28px" },
      h("b", {}, "Teach a standing instruction"),
      h("p", { class: "note" }, "Agents follow these on every task. Only you can add them; nothing an agent reads can become one."),
      h("div", { class: "searchbar", style: "margin:12px 0 0" }, teach,
        btn("Save", "on-ground", async () => {
          if (!teach.value.trim()) return;
          await api("/api/memory", { content: teach.value, procedural: true, private: priv.checked }); say("Saved"); loadMemory(q);
        })),
      h("label", { class: "toggles", style: "margin-top:8px" }, priv, " Private (never sent to Claude)")),
    h("h2", {}, q ? `Results for “${q}”` : "Recent memories"),
    items.length ? h("div", {}, items.map((m) => h("div", { class: "mem" },
      h("div", { class: "chips" }, statusChip(m.kind), m.untrusted ? statusChip("From untrusted content", "warn") : null,
        m.private ? statusChip("Private", "run") : null),
      h("p", {}, m.content),
      h("div", { class: "src" }, `from ${m.source_type}: ${m.source_ref.slice(0, 80)} · ${ago(m.created_at)}`))))
      : h("p", { class: "empty" }, "Nothing remembered yet. Finished tasks leave a short note here."));
}

// ---------- spaces and agents ----------

const PRESETS = [
  // the first template works with no account; the rest join once you connect one
  ["School", ["study_plan", "school_brief"], "A weekly study plan and quizzes from your notes; add the Classroom brief after connecting Google"],
  ["Dev", ["repo_check", "dev_watcher"], "Tests, git state and TODOs in your project; add the CI watcher after connecting GitHub"],
  ["Life", ["weekly_review", "life_brief"], "A Sunday review of your week; add the daily brief after connecting Google"],
  ["Stocks", ["trade_plan", "stocks_screener"], "A pre-market paper-trading plan and an after-close note on setups"],
];

async function loadSpaces() {
  const box = $("#spaces");
  const d = await api("/api/spaces");
  const err = h("p", { class: "error", role: "alert" });
  const act = (fn) => async (e) => {
    const b = e.currentTarget; b.disabled = true; err.textContent = "";
    try { await fn(); await loadSpaces(); } catch (x) { err.textContent = x.message; b.disabled = false; }
  };
  const have = new Set(d.spaces.map((s) => s.name.toLowerCase()));
  const name = h("input", { type: "text", placeholder: "New space, e.g. Side project", "aria-label": "Space name", style: "max-width:280px" });
  const presets = PRESETS.filter(([n]) => !have.has(n.toLowerCase()));

  box.replaceChildren(
    h("p", { class: "note", style: "margin:0 0 18px" }, "A space keeps its own agents, memory, accounts and alert rules. Agents run on the local model with only the tools you give them; anything that sends or changes something still asks you first."),
    presets.length ? h("div", { class: "choice", style: "margin-bottom:18px" }, presets.map(([n, tpls, why]) =>
      h("button", { type: "button", class: "preset", onclick: act(async () => {
        const { id } = await api("/api/spaces", { name: n });
        // account-based agents would fail on schedule until connected; they stay one pick away in the template list
        for (const template of tpls.filter((t) => !d.templates[t].accounts.length)) await api(`/api/spaces/${id}/agents`, { template });
        say(`${n} space created`);
      }) }, h("b", {}, `Add ${n}`), h("span", {}, why)))) : "",
    h("div", { class: "searchbar" }, name, btn("Create space", "quiet", act(async () => {
      if (!name.value.trim()) throw new Error("name the space first");
      await api("/api/spaces", { name: name.value });
    }))),
    err,
    ...(d.spaces.length ? d.spaces.map((s) => spaceCard(s, d, act)) : [h("p", { class: "empty" }, "No spaces yet. Add one above.")]));
}

function spaceCard(s, d, act) {
  const tpl = h("select", { class: "plainselect", "aria-label": `Agent template for ${s.name}` },
    h("option", { value: "" }, "From scratch…"),
    Object.entries(d.templates).map(([k, t]) => h("option", { value: k }, t.name)));
  const nm = h("input", { type: "text", placeholder: "Agent name", "aria-label": "Agent name" });
  const ins = h("textarea", { rows: "3", placeholder: "What should this agent do? Be specific.", "aria-label": "Agent instructions" });
  const sched = h("input", { type: "text", placeholder: "Cron, e.g. 0 7 * * * (optional)", "aria-label": "Agent schedule", class: "mono" });
  const custom = h("div", { class: "fields", style: "margin-top:12px" }, nm, sched, ins);
  tpl.addEventListener("change", () => { custom.hidden = !!tpl.value; });
  const teach = h("input", { type: "text", placeholder: `A standing instruction for ${s.name} agents`, "aria-label": "Space instruction" });
  const counts = Object.entries(s.counts || {}).map(([k, v]) => `${v} ${LABEL[k]?.toLowerCase() || k}`).join(" · ");
  const accounts = h("div", { class: "chips" }, d.accounts.map((a) => {
    const on = s.accounts.includes(a);
    return h("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": on ? "true" : "false",
      onclick: act(() => api(`/api/spaces/${s.id}`, { accounts: on ? s.accounts.filter((x) => x !== a) : [...s.accounts, a] })) }, a);
  }));
  const alerts = h("div", { class: "chips" }, d.events.map((ev) => {
    const on = s.alert_events.includes(ev);
    return h("button", { type: "button", class: `chip ${on ? "on" : ""}`, "aria-pressed": on ? "true" : "false",
      onclick: act(() => api(`/api/spaces/${s.id}`, { alert_events: on ? s.alert_events.filter((x) => x !== ev) : [...s.alert_events, ev] })) }, ev);
  }));
  return h("section", { class: "space card" },
    h("div", { class: "space-head" },
      h("div", {}, h("h2", {}, s.name), h("p", { class: "note" }, [s.description, s.scope_dir ? `Folder: ${s.scope_dir}` : null, counts].filter(Boolean).join(" · ") || "No tasks yet.")),
      btn("Archive", "quiet", act(async () => { if (confirm(`Archive ${s.name}? Its agents stop; tasks and memory are kept.`)) await api(`/api/spaces/${s.id}/archive`, {}); }))),
    h("div", { class: "space-meta" },
      h("div", {}, h("span", { class: "label" }, "Accounts"), accounts),
      h("div", {}, h("span", { class: "label" }, s.alert_events.length ? "Alerts (this space)" : "Alerts (using the global rules)"), alerts)),
    h("h3", {}, "Agents"),
    s.agents.length ? h("div", { class: "board agents" }, s.agents.map((a) => h("div", { class: "row" },
      h("span", {}, h("span", { class: "name" }, a.name), h("span", { class: "why" }, a.instructions.slice(0, 140) + (a.instructions.length > 140 ? "…" : ""))),
      h("span", { class: "fit mono" }, a.schedule || "manual"),
      h("span", {}, a.pin_local ? statusChip("Private", "run") : null, " ", statusChip(a.enabled ? "On" : "Off", a.enabled ? "go" : "")),
      h("span", { class: "act" },
        btn("Run now", "quiet", act(async () => { await api(`/api/agents/${a.id}/run`, {}); say(`${a.name} queued`); })),
        btn(a.enabled ? "Pause" : "Resume", "quiet", act(() => api(`/api/agents/${a.id}`, { enabled: !a.enabled }))),
        btn("Remove", "quiet", act(async () => { if (confirm(`Remove ${a.name}?`)) await api(`/api/agents/${a.id}/delete`, {}); }))))))
      : h("p", { class: "empty" }, "No agents in this space yet."),
    h("details", { class: "addagent" }, h("summary", {}, "Add an agent"),
      h("div", { style: "margin:12px 0 0;max-width:360px" }, tpl), custom,
      h("div", { class: "actions", style: "margin-top:12px" },
        btn("Add agent", "on-ground", act(() => api(`/api/spaces/${s.id}/agents`, tpl.value ? { template: tpl.value }
          : { name: nm.value, instructions: ins.value, schedule: sched.value, tools: null }))))),
    h("details", { class: "addagent" }, h("summary", {}, "Teach this space"),
      h("div", { class: "searchbar", style: "margin:12px 0 0" }, teach,
        btn("Save", "quiet", act(async () => {
          if (!teach.value.trim()) return;
          await api("/api/memory", { content: teach.value, procedural: true, space: s.id }); say("Saved");
        })))),
    s.recent.length ? h("div", { class: "auditlog", style: "margin-top:14px" }, s.recent.map((t) => h("div", {},
      h("span", {}, ago(t.updated_at)), h("span", {}, LABEL[t.status] || t.status), h("span", {}, short(t.id)), h("span", { title: t.title }, t.title)))) : null);
}

// ---------- account (public mode): password, two-factor, your own model, users ----------

async function loadAccount() {
  const box = $("#account");
  const d = await api("/api/account");
  const err = h("p", { class: "error", role: "alert" }), out = h("p", { class: "note" });
  const act = (fn, done) => async (e) => {
    const b = e.currentTarget; b.disabled = true; err.textContent = ""; out.textContent = "";
    try { await fn(); if (done) say(done); await loadAccount(); } catch (x) { err.textContent = x.message; b.disabled = false; }
  };
  const field = (label, input) => h("div", { class: "field" }, h("label", {}, label), input);
  const pw = (id, ac, ph) => h("input", { type: "password", id, autocomplete: ac, placeholder: ph || "" });

  // password
  const oldPw = pw("pw-old", "current-password"), newPw = pw("pw-new", "new-password", "at least 10 characters");
  const pwCard = h("section", { class: "card wide" }, h("h2", {}, "Password"),
    h("div", { class: "fields" }, field("Current password", oldPw), field("New password", newPw)),
    h("div", { class: "actions" }, btn("Change password", "quiet", act(async () => {
      const r = await api("/api/account/password", { old: oldPw.value, new: newPw.value });
      document.querySelector('meta[name="tandem-token"]').content = r.csrf;
    }, "Password changed; other devices are signed out"))));

  // two-factor
  const tfa = h("section", { class: "card wide" }, h("h2", {}, "Two-factor sign-in"));
  if (d.two_factor) {
    const p = pw("tfa-pw", "current-password", "your password");
    tfa.append(h("p", { class: "note" }, statusChip("On", "go"), "  Signing in asks for a code from your authenticator app."),
      h("div", { class: "searchbar", style: "margin-top:12px" }, p,
        btn("Turn off", "quiet", act(() => api("/api/account/2fa/off", { password: p.value }), "Two-factor sign-in is off"))));
  } else {
    const setup = h("div", {});
    tfa.append(h("p", { class: "note" }, "Off. Add a code from an authenticator app (Google Authenticator, 1Password, Aegis…) to every sign-in."),
      h("div", { class: "actions" }, btn("Set up", "quiet", async (e) => {
        e.currentTarget.disabled = true;
        try {
          const s = await api("/api/account/2fa/begin", {});
          const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6", placeholder: "6-digit code", "aria-label": "Code from the app", style: "max-width:180px" });
          setup.replaceChildren(
            h("p", { class: "note" }, "In your authenticator app, add an account with this setup key (or open the link on your phone):"),
            h("p", { class: "codeline mono", style: "letter-spacing:0.08em" }, s.secret.match(/.{1,4}/g).join(" ")),
            h("p", { class: "note" }, h("a", { href: s.uri }, "Open in authenticator app")),
            h("div", { class: "searchbar", style: "margin-top:12px" }, code,
              btn("Confirm", "on-ground", act(() => api("/api/account/2fa/confirm", { code: code.value }), "Two-factor sign-in is on"))));
          code.focus();
        } catch (x) { err.textContent = x.message; }
      })), setup);
  }

  // your own model account
  const m = d.model || {};
  const prov = h("select", { class: "plainselect", "aria-label": "Provider" },
    h("option", { value: "anthropic", selected: m.provider !== "openai" }, "Claude (Anthropic API key)"),
    h("option", { value: "openai", selected: m.provider === "openai" }, "OpenAI-compatible (OpenAI, Codex models, OpenRouter…)"));
  const model = h("input", { type: "text", value: m.model || "", placeholder: "e.g. claude-sonnet-5-5", list: "claude-models", class: "mono" });
  const list = h("datalist", { id: "claude-models" }, Object.keys(d.claude_prices).map((n) => h("option", { value: n })));
  const base = h("input", { type: "url", value: m.base_url || "https://api.openai.com/v1", class: "mono" });
  const key = pw("model-key", "off", m.key_hint ? `kept (${m.key_hint})` : "paste your API key");
  const pin = h("input", { type: "number", min: "0", step: "0.01", value: m.in_per_mtok ?? "" });
  const pout = h("input", { type: "number", min: "0", step: "0.01", value: m.out_per_mtok ?? "" });
  const cap = h("input", { type: "number", min: "0", step: "0.5", value: m.daily_usd ?? 1 });
  const baseField = field("API address", base);
  const sync = () => {
    baseField.hidden = prov.value !== "openai";
    model.placeholder = prov.value === "openai" ? "e.g. gpt-5.1-codex" : "e.g. claude-sonnet-5-5";
    const p = prov.value === "anthropic" && d.claude_prices[model.value];
    if (p) { pin.value = p.in_per_mtok; pout.value = p.out_per_mtok; }
  };
  prov.addEventListener("change", sync); model.addEventListener("change", sync); sync();
  const modelCard = h("section", { class: "card wide" }, h("h2", {}, "Your model account"),
    h("p", { class: "note" }, d.admin
      ? "Your tasks use this machine's Claude (Settings). Other people add their own account here."
      : "When the local model can't finish one of your tasks, Tandem asks you, then uses this account. Your key is encrypted on this machine and never shown again. Spending stops at your daily cap."),
    d.model ? h("p", { class: "note" }, statusChip("Saved", "go"), `  ${m.model} · $${d.spent_today.toFixed(4)} of $${m.daily_usd.toFixed(2)} today`) : null,
    h("div", { class: "fields", style: "margin-top:14px" }, field("Provider", prov), field("Model", model), baseField, field("API key", key),
      field("Input price (USD per million tokens)", pin), field("Output price (USD per million tokens)", pout), field("Daily cap (USD)", cap)), list,
    h("div", { class: "actions" },
      btn(d.model ? "Save changes" : "Save", "on-ground", act(() => api("/api/account/model", {
        provider: prov.value, model: model.value.trim(), api_key: key.value, base_url: prov.value === "openai" ? base.value.trim() : "",
        in_per_mtok: Number(pin.value), out_per_mtok: Number(pout.value), daily_usd: Number(cap.value) }), "Model account saved")),
      d.model ? btn("Test", "quiet", async (e) => {
        const b = e.currentTarget; b.disabled = true; out.textContent = "Checking…"; err.textContent = "";
        const r = await api("/api/account/model/verify", {}).catch((x) => ({ ok: false, error: x.message }));
        out.textContent = r.ok ? `It works: ${m.model} is available on your account.` : ""; err.textContent = r.ok ? "" : r.error;
        b.disabled = false;
      }) : null,
      d.model ? btn("Remove", "quiet", act(async () => { if (confirm("Remove your model account? The key is deleted.")) await api("/api/account/model/delete", {}); }, "Removed")) : null));

  const adminNote = h("section", { class: "card wide" }, h("h2", {}, "Models"),
    h("p", { class: "note" }, "As an admin, your tasks use this machine's local model and Claude (see Settings). Other people can add their own Claude or OpenAI-compatible account here, so their tasks never use yours."));
  const signOut = btn("Sign out", "quiet", async () => { await api("/api/auth/logout", {}).catch(() => {}); location.href = "/login"; });
  const parts = [h("div", { class: "actions", style: "margin:0 0 18px" }, h("span", { class: "note", style: "margin:0" }, `Signed in as ${d.name}${d.admin ? " (admin)" : ""}.`), signOut), out, err,
    d.admin ? adminNote : modelCard, tfa, pwCard];
  if (d.admin) parts.push(await usersCard(act));
  box.replaceChildren(...parts);
}

async function usersCard(act) {
  const users = await api("/api/users");
  const name = h("input", { type: "text", placeholder: "username", autocomplete: "off", "aria-label": "New username" });
  const pass = h("input", { type: "password", placeholder: "first password (10+ characters)", autocomplete: "new-password", "aria-label": "First password" });
  const admin = h("input", { type: "checkbox", id: "new-admin" });
  return h("section", { class: "card wide" }, h("h2", {}, "People"),
    h("p", { class: "note" }, "Everyone gets their own tasks, spaces and memory. Only admins can use this machine's folders, accounts and Claude."),
    h("div", { class: "board agents", style: "margin-top:12px" }, users.map((u) => h("div", { class: "row" },
      h("span", {}, h("span", { class: "name" }, u.username), h("span", { class: "why" }, `since ${new Date(u.created_at).toLocaleDateString()}`)),
      h("span", { class: "chips" }, u.is_admin ? statusChip("Admin", "run") : null, u.two_factor ? statusChip("2FA", "go") : null,
        u.own_model ? statusChip("Own model", "") : null, u.disabled ? statusChip("Disabled", "stop") : null),
      h("span", {}),
      h("span", { class: "act" },
        btn(u.disabled ? "Enable" : "Disable", "quiet", act(() => api(`/api/users/${encodeURIComponent(u.username)}/${u.disabled ? "enable" : "disable"}`, {}))),
        btn("Reset password", "quiet", act(async () => {
          const p = prompt(`New password for ${u.username} (10+ characters):`);
          if (p) await api(`/api/users/${encodeURIComponent(u.username)}/password`, { password: p });
        }, "Password reset; they are signed out")),
        u.two_factor ? btn("Turn off 2FA", "quiet", act(() => api(`/api/users/${encodeURIComponent(u.username)}/2fa-off`, {}), "Two-factor sign-in turned off")) : null)))),
    h("h3", {}, "Add someone"),
    h("div", { class: "fields" }, name, pass),
    h("label", { class: "toggles", style: "margin-top:10px" }, admin, " Admin (can run this machine's models, accounts and Claude)"),
    h("div", { class: "actions" }, btn("Add", "on-ground", act(() => api("/api/users", { username: name.value.trim(), password: pass.value, admin: admin.checked }), "Added"))));
}

// ---------- stocks (paper trading only) ----------

const money = (x) => `$${Number(x).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
const num = (x, d = 2) => (x == null ? "–" : Number(x).toFixed(d));
const signed = (x, d = 2, unit = "") => (x == null ? "–" : `${x >= 0 ? "+" : ""}${num(x, d)}${unit}`);

async function loadStocks() {
  const box = $("#stocks");
  const d = await api("/api/stocks");
  const err = h("p", { class: "error", role: "alert" }), out = h("p", { class: "note" });
  const act = (fn) => async (e) => {
    const b = e.currentTarget; b.disabled = true; err.textContent = "";
    try { await fn(); await loadStocks(); } catch (x) { err.textContent = x.message; b.disabled = false; }
  };
  const sym = h("input", { type: "text", placeholder: "Ticker, e.g. NVDA", "aria-label": "Ticker to watch", style: "max-width:200px", autocomplete: "off" });
  const aSym = h("input", { type: "text", placeholder: "Ticker", "aria-label": "Alert ticker", style: "max-width:120px" });
  const aOp = h("select", { class: "plainselect", "aria-label": "Alert direction" }, h("option", { value: "above" }, "above"), h("option", { value: "below" }, "below"));
  const aPx = h("input", { type: "number", min: "0", step: "0.01", placeholder: "Price", "aria-label": "Alert price", style: "max-width:120px" });
  const st = d.stats, r = d.regime;
  const kind = { "risk on": "go", mixed: "warn", "risk off": "stop" }[r.label] || "";
  const setupText = (row) => row.setups.length
    ? row.setups.map((s) => h("span", { class: `tag ${s.trade ? "" : "inst"}`, title: s.trade ? "the paper desk trades this" : "watch only" }, s.label))
    : h("span", { class: "why" }, row.ok ? "no setup" : row.why);
  const rows = d.rows.length ? d.rows : d.watchlist.map((s) => ({ symbol: s, setups: [], ok: false, why: "no prices yet: Run now" }));

  box.replaceChildren(
    h("div", { class: "lead" },
      h("div", {}, h("h2", {}, "Stock desk"),
        h("p", { class: "note" }, statusChip(d.enabled ? "Running" : "Off", d.enabled ? "go" : "warn"), "  ",
          d.enabled ? `Runs after the US close each weekday${d.last_day ? `; last bar ${d.last_day}` : ""}. Price alerts and news every ${d.rules.alerts_every_min} min while the market is open.`
            : "Turn it on to run the screener and paper trades after each US close.")),
      h("div", { class: "actions", style: "margin-top:0" },
        btn(d.enabled ? "Turn off" : "Turn on", d.enabled ? "quiet" : "on-ground", act(() => api("/api/stocks/enable", { enabled: !d.enabled }))),
        btn("Run now", "quiet", act(async () => {
          out.textContent = "Fetching delayed prices…";
          const res = await api("/api/stocks/run", {});
          out.textContent = res.ok ? (res.new_day ? `Processed ${res.day}.` : `Already up to date with ${res.day}.`) : res.why;
          if (res.errors && Object.keys(res.errors).length) err.textContent = Object.entries(res.errors).map(([k, v]) => `${k}: ${v}`).join(" · ");
        })))),
    out, err,
    h("dl", { class: "check" },
      h("div", {}, h("dt", {}, "Paper equity"), h("dd", {}, money(st.equity))),
      h("div", {}, h("dt", {}, "Since start"), h("dd", {}, signed(st.return_pct, 2, "%"))),
      h("div", {}, h("dt", {}, "Closed trades"), h("dd", {}, String(st.closed))),
      h("div", {}, h("dt", {}, "Win rate · avg R"), h("dd", {}, st.closed ? `${num(st.win_rate, 0)}% · ${num(st.avg_r)}R` : "–")),
      h("div", {}, h("dt", {}, "Market"), h("dd", {}, statusChip(r.label, kind)))),
    h("p", { class: "note" }, `${d.rules.benchmark}: ${r.why}. Risk per trade ${d.rules.risk_pct}% of equity at full size, stop at the day's low or ${d.rules.stop_pct}%, a third sold at ${d.rules.partial_r}R, the rest when it closes below the 10 EMA.`),
    rulesCard(d, loadStocks, err),

    h("h2", {}, "Watchlist"),
    h("div", { class: "searchbar" }, sym, btn("Watch", "on-ground", act(() => api("/api/stocks/watchlist", { symbol: sym.value })))),
    rows.length ? h("div", { class: "board stocks" },
      h("div", { class: "row head" }, h("span", {}, "Ticker"), h("span", {}, "Close"), h("span", { class: "opt" }, "RS"), h("span", { class: "opt" }, "ADR"),
        h("span", { class: "opt" }, "vs 50 SMA"), h("span", {}, "Setups"), h("span", {})),
      rows.map((row) => h("div", { class: "row" },
        h("span", { class: "name" }, row.symbol, row.trend ? h("span", { class: "why" }, "uptrend") : null),
        h("span", { class: "fit" }, num(row.close)), h("span", { class: "fit opt" }, row.rs_rank ?? "–"),
        h("span", { class: "fit opt" }, row.adr == null ? "–" : `${num(row.adr, 1)}%`),
        h("span", { class: "fit opt" }, signed(row.ext50, 0, "%")),
        h("span", { class: "setups" }, setupText(row)),
        btn("Remove", "quiet", act(() => api("/api/stocks/watchlist", { symbol: row.symbol, remove: true }))))))
      : h("p", { class: "empty" }, "Nothing watched yet. Add a few strong stocks to start."),

    h("h2", {}, "Paper positions"),
    d.positions.length ? h("div", { class: "board stocks pos" }, d.positions.map((p) => h("div", { class: "row" },
      h("span", { class: "name" }, p.symbol, p.side === "short" ? h("span", { class: "tag" }, "Short") : null, h("span", { class: "why" }, p.setup)),
      h("span", { class: "fit" }, `${p.qty} @ ${num(p.entry)}`), h("span", { class: "fit" }, `stop ${num(p.stop)}`),
      h("span", { class: "fit" }, `now ${num(p.last)}`), h("span", { class: "fit" }, signed(p.r_now, 1, "R")),
      h("span", { class: "fit" }, p.partial_taken ? "third taken, trailing" : ""))))
      : h("p", { class: "empty" }, "No open paper positions."),

    h("h2", {}, "Price alerts"),
    h("div", { class: "searchbar" }, aSym, aOp, aPx,
      btn("Add alert", "quiet", act(() => api("/api/stocks/alerts", { symbol: aSym.value, op: aOp.value, price: Number(aPx.value) })))),
    d.alerts.length ? h("div", { class: "board stocks pos" }, d.alerts.map((a) => h("div", { class: "row" },
      h("span", { class: "name" }, a.symbol), h("span", { class: "fit" }, `${a.op} ${num(a.price)}`),
      h("span", {}, statusChip(a.status === "fired" ? `Fired at ${num(a.fired_price)}` : "Active", a.status === "fired" ? "go" : "")),
      h("span", {}), h("span", {}),
      a.status === "active" ? btn("Delete", "quiet", act(() => api(`/api/stocks/alerts/${a.id}/delete`, {}))) : h("span", {}))))
      : h("p", { class: "empty" }, "No alerts. You get a DM when a price crosses the level you set."),

    h("h2", {}, "Recent paper trades"),
    d.trades.length ? h("div", { class: "auditlog" }, d.trades.map((t) => h("div", {},
      h("span", {}, t.day), h("span", {}, `${t.side} ${t.qty} ${t.symbol}`),
      h("span", {}, `${num(t.price)}${t.r_multiple != null ? ` · ${signed(t.r_multiple, 1, "R")}` : ""}`),
      h("span", { title: t.reason }, t.reason)))) : h("p", { class: "empty" }, "No trades yet."),

    h("p", { class: "note", style: "margin-top:28px" }, "Paper trading only: no brokerage, no real money, free delayed prices that can be wrong or late. ",
      "The rules are a fixed reading of third-party summaries of Martin Luk's and Ariel Hernandez's discretionary momentum styles. They only flag candidates; neither trader made or checked them. Not investment advice."),
    h("div", { class: "actions" }, btn("Reset paper account", "quiet", act(async () => {
      if (confirm("Reset the paper account? Positions and trade history are cleared.")) await api("/api/stocks/reset", {});
    }))));
}

// ---------- settings forms: alerts and connected accounts (names in the config, secrets in the vault) ----------

function secretField(label, envName, env, onSaved) {
  // the env var name is config; the value goes to Tandem's encrypted store and is never shown again
  const st = env[envName] || { set: false, stored: false };
  const input = h("input", { type: "password", autocomplete: "off", placeholder: st.set ? "saved; paste to replace" : "paste it here",
    "aria-label": `${label} (${envName})` });
  const wrap = h("div", { class: "field" },
    h("label", {}, label, " ", statusChip(st.set ? (st.stored ? "Saved" : "From environment") : "Not set", st.set ? "go" : "warn")),
    h("div", { class: "searchbar", style: "margin:0" }, input,
      btn("Save", "quiet", async (e) => {
        if (!envName) return;
        const b = e.currentTarget; b.disabled = true;
        try { await api("/api/settings/secrets", { name: envName, value: input.value }); input.value = ""; onSaved("Saved (encrypted)"); }
        catch (x) { onSaved(null, x.message); }
        b.disabled = false;
      })),
    h("span", { class: "why mono" }, `kept as ${envName || "(name not set)"}`));
  return wrap;
}

const ACCESS = { L0: "Read only", L1: "Read and write" };

function foldersCard(s, done) {
  const set = async (body) => { try { await api("/api/settings/folders", body); done(body.remove ? "Folder no longer shared" : "Folder access saved"); } catch (x) { done(null, x.message); } };
  const level = (a) => {
    const sel = h("select", { class: "plainselect", "aria-label": `Access to ${a.path}` },
      Object.entries(ACCESS).map(([v, t]) => h("option", { value: v, selected: a.level === v }, t)));
    sel.addEventListener("change", () => set({ path: a.path, level: sel.value }));
    return sel;
  };
  const path = h("input", { type: "text", class: "mono", placeholder: "/home/you/projects/app", "aria-label": "Folder to share" });
  const rows = s.autonomy.map((a) => h("div", { class: "row", style: "grid-template-columns:1fr auto auto" },
    h("span", { class: "name mono" }, a.path), level(a), btn("Stop sharing", "quiet", () => set({ path: a.path, remove: true }))));
  const add = h("select", { class: "plainselect", "aria-label": "Access for the new folder" },
    Object.entries(ACCESS).map(([v, t]) => h("option", { value: v }, t)));
  return h("section", { class: "card wide", id: "folders-card", style: "margin-top:28px" }, h("h2", {}, "Folders"),
    h("p", { class: "note" }, "Tandem's agents can only see folders you share here. They always work on a copy; with read and write, you review the changes and apply them yourself."),
    rows.length ? h("div", { class: "board" }, rows) : h("p", { class: "note" }, "No folders shared yet."),
    h("div", { class: "actions" }, path, add, btn("Share folder", "on-ground", () => path.value.trim() && set({ path: path.value.trim(), level: add.value }))));
}

function alertsCard(s, done) {
  const n = s.notify;
  const t = (v, ph) => h("input", { type: "text", value: v ?? "", placeholder: ph || "", class: "mono" });
  const dUser = t(n.discord_user_id, "your Discord user id"), tChat = t(n.telegram_chat_id, "your Telegram chat id");
  const server = t(n.ntfy_server, "https://ntfy.sh");
  const events = ["failed", "held", "claude", "approval", "watchdog", "notify"];
  const label = { failed: "a task failed", held: "a task is held", claude: "Claude is needed", approval: "an approval waits",
                  watchdog: "the watchdog finds a problem", notify: "reports and stock summaries" };
  const boxes = events.map((ev) => h("label", {}, h("input", { type: "checkbox", value: ev, checked: n.events.includes(ev) }), ` ${label[ev]}`));
  const save = async () => done(await api("/api/settings/notify", {
    discord_user_id: dUser.value.trim(), telegram_chat_id: tChat.value.trim(), ntfy_server: server.value.trim(),
    discord_token_env: n.discord_token_env || "TANDEM_DISCORD_BOT_TOKEN",
    telegram_token_env: n.telegram_token_env || "TANDEM_TELEGRAM_BOT_TOKEN",
    ntfy_topic_env: n.ntfy_topic_env || "TANDEM_NTFY_TOPIC",
    events: boxes.map((b) => b.firstChild).filter((c) => c.checked).map((c) => c.value) }) && "Alerts saved");
  const envs = { discord: n.discord_token_env || "TANDEM_DISCORD_BOT_TOKEN", telegram: n.telegram_token_env || "TANDEM_TELEGRAM_BOT_TOKEN",
                 ntfy: n.ntfy_topic_env || "TANDEM_NTFY_TOPIC" };
  return h("section", { class: "card wide", style: "margin-top:28px" }, h("h2", {}, "Alerts"),
    h("p", { class: "note" }, "Where Tandem messages you. Fill in one or more, save, then send a test. Telegram replies (/yes, /no, /claude, /kill, /status) work only from your own chat."),
    h("h3", {}, "Telegram"), h("div", { class: "fields" }, secretField("Bot token (from @BotFather)", envs.telegram, s.env, done), h("div", { class: "field" }, h("label", {}, "Chat id"), tChat)),
    h("h3", {}, "Discord"), h("div", { class: "fields" }, secretField("Bot token", envs.discord, s.env, done), h("div", { class: "field" }, h("label", {}, "Your user id"), dUser)),
    h("h3", {}, "Phone push (ntfy)"), h("div", { class: "fields" }, secretField("Topic (long and random: anyone who knows it can read it)", envs.ntfy, s.env, done),
      h("div", { class: "field" }, h("label", {}, "Server"), server)),
    h("h3", {}, "Send me a message when"), h("div", { class: "toggles" }, boxes),
    h("div", { class: "actions" }, btn("Save alerts", "on-ground", async (e) => { const b = e.currentTarget; b.disabled = true; await save().catch((x) => done(null, x.message)); b.disabled = false; }),
      s.notify.channels.length ? btn("Send test", "quiet", async () => {
        try { const r = await api("/api/notify/test", {}); done(Object.entries(r).map(([k, v]) => `${k}: ${v}`).join(" · ")); }
        catch (x) { done(null, x.message); }
      }) : null));
}

function accountsCard(s, done) {
  const c = s.connectors_cfg;
  const t = (v, ph) => h("input", { type: "text", value: v ?? "", placeholder: ph || "", class: "mono" });
  const repos = t((c.github_repos || []).join(", "), "owner/name, owner/other (empty: PRs involving you)");
  const gid = t(c.google_client_id, "….apps.googleusercontent.com"), team = t(c.linear_team, "KAO"), cuser = t(c.composio_user_id, "default");
  const save = async () => done(await api("/api/settings/connectors", {
    github_repos: repos.value.split(",").map((x) => x.trim()).filter(Boolean), google_client_id: gid.value.trim(),
    linear_team: team.value.trim().toUpperCase(), composio_user_id: cuser.value.trim() || "default",
    google_client_secret_env: c.google_client_secret_env || "TANDEM_GOOGLE_CLIENT_SECRET" }) && "Accounts saved");
  const conn = (k) => statusChip(s.connectors[k].connected ? "Connected" : "Not connected", s.connectors[k].connected ? "go" : "");
  return h("section", { class: "card wide" }, h("h2", {}, "Connected accounts"),
    h("p", { class: "note" }, "Agents read these on their own; anything that sends or changes something waits for your approval. Tokens are stored encrypted on this machine."),
    h("h3", {}, "GitHub ", conn("github")), h("div", { class: "fields" }, secretField("Token (fine-grained: Actions, PRs, issues)", c.github_token_env, s.env, done),
      h("div", { class: "field" }, h("label", {}, "Repositories to watch"), repos)),
    h("h3", {}, "Google ", conn("google")), h("p", { class: "note" }, "Create an OAuth client of type Desktop app in Google Cloud, paste its id and secret, save, then Connect Google above."),
    h("div", { class: "fields" }, h("div", { class: "field" }, h("label", {}, "Client id"), gid),
      secretField("Client secret", c.google_client_secret_env || "TANDEM_GOOGLE_CLIENT_SECRET", s.env, done)),
    h("h3", {}, "Linear ", conn("linear")), h("div", { class: "fields" }, secretField("API key", c.linear_api_key_env, s.env, done), h("div", { class: "field" }, h("label", {}, "Team key"), team)),
    h("h3", {}, "Notion ", conn("notion")), h("div", { class: "fields" }, secretField("Integration token", c.notion_token_env, s.env, done)),
    h("h3", {}, "Composio ", conn("composio")), h("div", { class: "fields" }, secretField("API key", c.composio_api_key_env, s.env, done), h("div", { class: "field" }, h("label", {}, "User id"), cuser)),
    h("div", { class: "actions" }, btn("Save accounts", "on-ground", async (e) => { const b = e.currentTarget; b.disabled = true; await save().catch((x) => done(null, x.message)); b.disabled = false; })));
}

function rulesCard(d, reload, err) {
  const r = d.rules;
  const n = (k, step) => h("input", { type: "number", step: step || "0.1", value: r[k], "aria-label": k });
  const f = { benchmark: h("input", { type: "text", value: r.benchmark, class: "mono" }), starting_cash: n("starting_cash", "1000"),
    risk_pct: n("risk_pct", "0.05"), stop_pct: n("stop_pct"), partial_r: n("partial_r", "0.5"), max_positions: n("max_positions", "1"),
    max_position_pct: n("max_position_pct", "1"), extended_pct: n("extended_pct", "1"), min_adr_pct: n("min_adr_pct"),
    daily_after: h("input", { type: "text", value: r.daily_after, class: "mono" }), alerts_every_min: n("alerts_every_min", "1"),
    allow_shorts: h("input", { type: "checkbox", checked: r.allow_shorts }), news: h("input", { type: "checkbox", checked: r.news }) };
  const L = { benchmark: "Market benchmark", starting_cash: "Starting cash (on reset)", risk_pct: "Risk per trade (%, max 2)",
    stop_pct: "Widest stop (%)", partial_r: "Take a third at (R)", max_positions: "Max open positions", max_position_pct: "Max position size (% of equity)",
    extended_pct: "Very extended (% over 50 SMA)", min_adr_pct: "Minimum daily range (ADR %)", daily_after: "Daily run after (New York time)",
    alerts_every_min: "Price and news checks (minutes)" };
  return h("details", { class: "addagent", style: "max-width:1000px;margin-top:22px" }, h("summary", {}, "Rules"),
    h("div", { class: "fields", style: "margin-top:12px" }, Object.entries(L).map(([k, l]) => h("div", { class: "field" }, h("label", {}, l), f[k]))),
    h("div", { class: "toggles" }, h("label", {}, f.news, " Watchlist news alerts"),
      h("label", {}, f.allow_shorts, " Paper-short very extended stocks that lose the 10 EMA")),
    h("div", { class: "actions" }, btn("Save rules", "on-ground", async (e) => {
      const b = e.currentTarget; b.disabled = true;
      const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value.trim()]));
      try { await api("/api/stocks/rules", body); say("Rules saved"); reload(); } catch (x) { err.textContent = x.message; b.disabled = false; }
    })));
}

// ---------- settings ----------

async function loadSettings() {
  settings = await api("/api/settings"); fillScopes();
  const s = settings, box = $("#settings");
  const cs = s.claude_status;
  const signed = { account: cs.account.signed_in, google_cloud: cs.google.signed_in, vertex: cs.google.signed_in, api_key: cs.api_key.present }[s.claude.auth];
  const out = h("p", { class: "note" }), err = h("p", { class: "error", role: "alert" });
  const save = async (patch) => { try { await api("/api/settings", patch); say("Saved"); loadSettings(); refresh(); } catch (x) { err.textContent = x.message; } };
  const daily = h("input", { type: "number", min: "0", step: "0.5", value: s.budget.daily_usd, "aria-label": "Daily cap", style: "max-width:120px" });
  const per = h("input", { type: "number", min: "0", step: "0.05", value: s.budget.per_task_usd, "aria-label": "Per-task cap", style: "max-width:120px" });
  const method = h("select", { "aria-label": "Claude sign-in method", class: "plainselect" },
    [["account", "Anthropic account (Google sign-in works)"], ["google_cloud", "Google Cloud"], ["vertex", "Vertex AI"], ["api_key", "API key"]]
      .map(([v, t]) => h("option", { value: v, selected: s.claude.auth === v }, t)));
  method.addEventListener("change", () => save({ claude_auth: method.value }));
  const harness = h("select", { "aria-label": "Harness", class: "plainselect" },
    Object.entries({ builtin: "Tandem's built-in agent", pi: "pi", opencode: "OpenCode" })
      .map(([v, t]) => h("option", { value: v, selected: s.harness.local === v, disabled: !s.harnesses[v]?.installed }, t)));
  harness.addEventListener("change", () => save({ harness: harness.value }));
  const signin = async (kind) => {
    out.textContent = "Finish signing in in your browser…"; err.textContent = "";
    try {
      const r = await waitJob(await api("/api/claude/login", { kind }), (j) => {
        if (j.result?.url) out.replaceChildren("If no browser opened, ", h("a", { href: j.result.url, target: "_blank", rel: "noopener" }, "open the sign-in page"), ".");
      });
      out.textContent = "Signed in. Checking…"; await verify();
    } catch (x) { err.textContent = x.message; out.textContent = ""; }
  };
  const verify = async () => {
    const r = await api("/api/claude/verify", { auth: s.claude.auth, gcp_project: s.claude.gcp_project, gcp_workspace_id: s.claude.gcp_workspace_id, gcp_region: s.claude.gcp_region });
    out.textContent = r.ok ? `Claude is reachable (${r.models.slice(0, 2).join(", ")}).` : ""; err.textContent = r.ok ? "" : r.error;
  };
  box.replaceChildren(
    h("dl", { class: "kv", style: "max-width:1000px" },
      h("dt", {}, "Local model"), h("dd", {}, `${s.local.model} on ${s.local.managed ? "Tandem's llama.cpp" : s.local.provider}`),
        h("div", { class: "act" }, btn("Change", "quiet", () => { location.hash = "#models"; })),
      h("dt", {}, "Agent harness"), h("dd", {}, harness), h("div", { class: "act" }, h("span", { class: "note" }, s.harnesses[s.harness.local]?.note || "")),
      h("dt", {}, "Use Claude"), h("dd", {}, s.claude.enabled ? `Yes, ${s.claude.worker}` : "No, local-only"),
        h("div", { class: "act" }, btn(s.claude.enabled ? "Turn off" : "Turn on", "quiet", () => save({ claude_enabled: !s.claude.enabled }))),
      h("dt", {}, "Ask before Claude"), h("dd", {}, s.claude.ask_first ? "Yes: Claude runs only on tasks you allow" : "No: Claude steps in when local attempts fail"),
        h("div", { class: "act" }, btn(s.claude.ask_first ? "Turn off" : "Turn on", "quiet", () => save({ claude_ask_first: !s.claude.ask_first }))),
      h("dt", {}, "Claude sign-in"), h("dd", {}, method, " ", statusChip(signed ? "Signed in" : "Not signed in", signed ? "go" : "warn")),
        h("div", { class: "act" },
          s.claude.auth === "account" ? btn("Sign in with browser", "on-ground", () => signin("account")) :
          s.claude.auth === "api_key" ? h("span", {}) : btn("Sign in with Google", "on-ground", () => signin("google")),
          " ", btn("Check", "quiet", verify)),
      h("dt", {}, "Accounts"), h("dd", {}, h("div", { class: "chips" }, Object.entries(s.connectors).map(([k, v]) =>
          h("span", { class: `chip ${v.connected ? "on" : ""}`, title: v.connected ? "connected" : v.how }, `${k}${v.connected ? "" : " (not connected)"}`)))),
        h("div", { class: "act" }, !s.connectors.google.connected ? btn("Connect Google", "quiet", async () => {
          out.textContent = "Finish signing in in your browser…"; err.textContent = "";
          try {
            await waitJob(await api("/api/connectors/google/login", {}), (j) => {
              if (j.result?.url) out.replaceChildren("If no browser opened, ", h("a", { href: j.result.url, target: "_blank", rel: "noopener" }, "open the Google sign-in page"), ".");
            });
            out.textContent = "Google connected."; loadSettings();
          } catch (x) { err.textContent = x.message; out.textContent = ""; }
        }) : h("span", {})),
      h("dt", {}, "Alerts"), h("dd", {}, s.notify.channels.length ? `By ${s.notify.channels.join(", ")}` : "Not set up yet"),
        h("div", { class: "act" }, btn("Set up", "quiet", () => $("#alerts-card")?.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth" }))),
      h("dt", {}, "Spending caps"), h("dd", {}, "$ ", daily, " per day   $ ", per, " per task"),
        h("div", { class: "act" }, btn("Save", "quiet", () => save({ daily_usd: Number(daily.value), per_task_usd: Number(per.value) }))),
      h("dt", {}, "Keep awake"), h("dd", {}, s.keep_awake ? "On: the computer won't sleep while a task runs" : "Off: the computer may sleep mid-task"),
        h("div", { class: "act" }, btn(s.keep_awake ? "Turn off" : "Turn on", "quiet", () => save({ keep_awake: !s.keep_awake }))),
      h("dt", {}, "Desktop control"), h("dd", {}, s.desktop ? "On: agents may ask to take screenshots and use the mouse and keyboard; you approve every action" : "Off: agents can't see or touch your screen"),
        h("div", { class: "act" }, btn(s.desktop ? "Turn off" : "Turn on", "quiet", () =>
          (s.desktop || confirm("Let agents ask to see your screen and use the mouse and keyboard? Each action still waits for your yes.")) && save({ desktop: !s.desktop }))),
      h("dt", {}, "Proactive ideas"), h("dd", {}, s.proactive ? "On: suggests tasks when idle (never runs them)" : "Off"),
        h("div", { class: "act" }, btn(s.proactive ? "Turn off" : "Turn on", "quiet", () => save({ proactive: !s.proactive }))),
      h("dt", {}, "Folders"), h("dd", {}, s.autonomy.length ? `${s.autonomy.length} shared` : "None shared: tasks work in an empty scratch folder"),
        h("div", { class: "act" }, btn("Edit", "quiet", () => $("#folders-card")?.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth" }))),
      h("dt", {}, "Config file"), h("dd", { class: "mono" }, s.config_path), h("div", {})),
    out, err);
  const done = (msg, problem) => {
    if (problem) { err.textContent = problem; return; }
    err.textContent = ""; if (msg) { out.textContent = msg; say(msg); }
    const y = $("#v-settings").scrollTop; loadSettings().then(() => { $("#v-settings").scrollTop = y; });
  };
  box.append(foldersCard(s, done));
  const alerts = alertsCard(s, done);
  alerts.id = "alerts-card";
  box.append(alerts, accountsCard(s, done));
}

// ---------- loop ----------

let busy = false;
async function refresh() {
  if (busy) return;
  busy = true;
  try {
    if (view === "chat") await refreshChat();
    else {
      status = await api("/api/status"); renderStatus();
      if (view === "tasks") await Promise.all([renderTasks(), renderNeeds(), renderAudit()]);
    }
  } catch (e) {
    $("#engine-text").textContent = `Tandem isn't responding (${e.message})`;
    $("#dot").className = "dot off";
  }
  busy = false;
}

route();
setInterval(() => { if (!document.hidden) refresh(); }, 1500);
