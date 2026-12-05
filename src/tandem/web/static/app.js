// Tandem app: one calm conversation and a composer. Everything else is a card, a popover, the palette or a sheet.

import { $, $$, api, btn, chip, elapsed, h, icon, iconBtn, mark, md, reduceMotion, say, short, shout, store, fill } from "./core.js";
import * as cards from "./cards.js";
import { closePopover, closeSheet, menuItems, popover, sheetOpen, trap, wireSheet } from "./overlay.js";
import { SECTIONS, SHORTCUTS, openActivity, openSettings, visibleSections } from "./sheets.js";

const S = {
  status: null, user: { admin: true, public: false, name: "you" }, settings: null, spaces: [], playbooks: [],
  thread: null, threads: [], data: null, space: store.get("space") || "", sig: "",
  opts: { scope: null, private: false, team: false, review: false, criteria: [] },
  local: new Map(),  // thread id (or "new") -> cards this browser added (stock cards, the interview); not saved
  threadQuery: "", threadResults: null,
  sse: false, pushedSheet: false,
};
const KEY = (t) => t || "new";

// ---------- theme ----------

function setTheme(v) {
  store.set("theme", v);
  applyTheme();
}
function applyTheme() {
  const v = store.get("theme");
  if (v === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = v === "light" ? "light" : "dark";
}
applyTheme();

// ---------- hooks the cards and sheets use ----------

Object.assign(cards.hooks, {
  refresh: (force) => refresh(force), prefill, send: (t) => sendText(t), openActivity: () => go("#activity"),
  openSettings: (sec) => go(`#settings/${sec || "general"}`), status: () => S.status, settings: () => S.settings, user: () => S.user,
  setSettings: (s) => { if (s) { S.settings = s; renderPills(); } }, setTheme, closeSheet: () => closeSheet(), startInterview, reloadPlaybooks: () => loadPlaybooks(),
  reloadSpaces: loadSpaces, reloadFolders: async () => { S.settings = await api("/api/settings").catch(() => S.settings); },
  onSheetClose: ({ fromRoute } = {}) => {
    if (fromRoute) return;
    if (S.pushedSheet) { S.pushedSheet = false; history.back(); }
    else history.replaceState(null, "", chatHash());
  },
});

// ---------- routing: #chat/<id>, #activity, #settings[/section]; old links still land ----------

const OLD = { tasks: "#activity", approvals: "#activity", spaces: "#settings/spaces", stocks: "#settings/stocks", models: "#settings/models",
  memory: "#settings/memory", account: "#settings/account", settings: "#settings", dashboard: "#activity" };
const chatHash = () => (S.thread ? `#chat/${S.thread}` : "#chat");

function go(hash) {
  if (location.hash === hash) { route(); return; }
  if (/^#(settings|activity)/.test(hash) && !/^#(settings|activity)/.test(location.hash)) S.pushedSheet = true;
  location.hash = hash;
}

async function route() {
  let hs = location.hash.slice(1) || "chat";
  if (OLD[hs]) { history.replaceState(null, "", OLD[hs]); hs = OLD[hs].slice(1); }
  const [head, arg] = hs.split("/");
  if (head === "activity") { await openActivity(arg); return; }
  if (head === "settings") {
    if (sheetOpen() && $("#sheet .sindex")) { $(`#set-${arg}`)?.scrollIntoView({ block: "start" }); return; }
    await openSettings(arg); return;
  }
  if (sheetOpen()) closeSheet({ fromRoute: true });
  S.pushedSheet = false;
  if (head === "chat") {
    if (arg && arg !== S.thread) await openThread(arg);
    else if (!arg && S.thread && !location.hash) await openThread(S.thread);
  }
}
addEventListener("hashchange", route);

// ---------- top bar ----------

function renderTop() {
  const s = S.status;
  if (!s) return;
  const running = s.running || s.counts?.running || 0;
  const need = (s.approvals || 0) + (s.proposals || 0) + (s.counts?.held_for_claude || 0);
  const rb = $("#running");
  rb.hidden = !running;
  $("#running-text").textContent = running > 1 ? `Working · ${running}` : "Working";
  const nb = $("#needs");
  nb.hidden = !need;
  $("#needs-n").textContent = String(need);
  nb.setAttribute("aria-label", `${need} ${need === 1 ? "thing needs" : "things need"} you`);
  const k = $("#stop-all");
  k.classList.toggle("hot", !!running);
  k.setAttribute("aria-pressed", s.killed ? "true" : "false");
  $("#killstrip").hidden = !s.killed;
  $("#resume").hidden = !S.user.admin;
  $("#resume-note").hidden = S.user.admin;
  document.body.classList.toggle("killed", !!s.killed);
  const sp = S.spaces.find((x) => x.id === S.space);
  $("#space-name").textContent = sp ? sp.name : "No space";
  document.body.dataset.tint = sp?.tint || "";
  document.body.dataset.kind = sp?.kind || "general";
  $("#model-line").textContent = s.local_model ? `${s.local_model}${s.claude_model ? (s.user?.admin ? " · Claude asks first" : "") : " · local only"}` : "";
  const mb = $("#menu-btn");
  if (S.user.public && S.user.name) { fill(mb, h("span", { class: "initial", "aria-hidden": "true" }, S.user.name[0].toUpperCase())); }
  $("#rail-avatar").textContent = S.user.name?.[0]?.toUpperCase() || "T";
  $("#sidebar-user-name").textContent = S.user.name || "Tandem workspace";
  renderWorkspace();
}

$("#brand").addEventListener("click", () => newChat());
$("#stop-all").addEventListener("click", stopAll);
$("#resume").addEventListener("click", async () => {
  try { await api("/api/kill/release", {}); say("Agents resumed"); }
  catch (x) { shout(`Resume failed: ${x.message}`); localNote(`Resume failed: ${x.message}. Agents are still stopped.`); }
  refresh(true);
});
$("#needs").addEventListener("click", () => go("#activity"));
$("#running").addEventListener("click", (e) => popover(e.currentTarget, (el) => {
  const s = S.status;
  const via = { account: "Anthropic account", google_cloud: "Google Cloud", vertex: "Vertex AI", api_key: "API key" }[s.claude_auth];
  el.append(h("div", { class: "pad" },
    h("p", { class: "engine" }, h("span", { class: `dot ${s.killed ? "stop" : s.daemon ? "" : "off"}`, "aria-hidden": "true" }),
      `${s.local_model || "No model"} on ${s.managed ? "Tandem's llama.cpp" : s.provider}${s.harness !== "builtin" ? ` via ${s.harness}` : ""}`),
    h("p", { class: "muted small" }, s.claude_model ? `Claude via ${via}` : "Local only"),
    s.spent_today != null ? h("p", { class: "muted small" }, `$${s.spent_today.toFixed(2)} of $${s.daily_cap.toFixed(2)} Claude spend today`) : null,
    h("p", { class: "muted small" }, `${s.running || 0} running · ${s.counts?.queued || 0} queued`),
    h("div", { class: "actions" }, btn("Open Activity", "quiet", () => { closePopover(false); go("#activity"); }))));
}, { label: "What's running" }));

async function stopAll() {
  const t0 = performance.now();
  try {
    await api("/api/kill", {});
    shout(`All agents stopped in ${Math.round(performance.now() - t0)} ms`);
  } catch (x) {
    shout(`Stop failed: ${x.message}. Try again, or run tandem kill.`);  // never claim agents stopped when they didn't
    localNote(`Stop all agents failed: ${x.message}. Agents may still be running. Try again, or run tandem kill.`);
  }
  refresh(true);
}

$("#menu-btn").addEventListener("click", (e) => popover(e.currentTarget, (el, close) => {
  const items = [
    { label: "New chat", icon: "plus", hint: "Ctrl Shift O", run: () => newChat() },
    { label: "Chats", icon: "chats", run: () => chatsPopover($("#menu-btn")) },
    { label: "Activity", icon: "activity", run: () => go("#activity") },
    { label: "Settings", icon: "gear", hint: "Ctrl ,", run: () => go("#settings") },
    { label: "Keyboard shortcuts", icon: "keyboard", run: () => go("#settings/shortcuts") },
  ];
  if (S.thread) items.splice(2, 0, { label: "Export this chat", icon: "copy", run: () => { location.href = `/api/threads/${S.thread}/export`; } });
  if (S.user.public) items.push("sep", { heading: `Signed in as ${S.user.name}` },
    { label: "Sign out", icon: "out", run: async () => { await api("/api/auth/logout", {}).catch(() => {}); location.href = "/login"; } });
  if (S.user.admin && !S.user.public) items.push("sep", { label: "Quit Tandem", icon: "power", run: quit });
  menuItems(el, items, close);
}, { label: "Menu", cls: "menu-pop" }));

async function quit() {
  if (!confirm("Quit Tandem? Every agent stops and the background service exits. Open Tandem again to start it.")) return;
  const r = await api("/api/quit", {}).catch((x) => ({ error: x.message }));
  if (r.quitting) document.title = "Tandem has quit"; // the app window closes itself on this title
  document.body.replaceChildren(h("main", { class: "quit" }, mark("mark big"), h("h1", {}, r.quitting ? "Tandem has quit" : "Tandem is still running"),
    h("p", { class: "muted" }, r.quitting ? "You can close this window." : "This copy wasn't started by the app; stop it where you started it (tandem up).")));
}

// ---------- spaces ----------

async function loadSpaces() {
  const d = await api("/api/spaces").catch(() => ({ spaces: [] }));
  S.spaces = d.spaces;
  if (S.space && !S.spaces.some((x) => x.id === S.space)) S.space = "";
  $("#space-btn").hidden = false;
  renderTop(); renderPills();
}

function setSpace(id, { quiet = false } = {}) {
  S.space = id || "";
  store.set("space", S.space || null);
  renderTop(); renderPills();
  loadPlaybooks().then(() => { if (!S.thread) renderChat(true); });  // /names belong to their space
  if (!S.thread) renderChat(true);
  if (!quiet) say(`Space: ${S.spaces.find((x) => x.id === S.space)?.name || "none"}`);
}

function spacePopover(anchor) {
  popover(anchor, (el, close) => {
    menuItems(el, [
      { heading: "Space" },
      { label: "No space", icon: "circle", checked: !S.space, run: () => switchSpace("") },
      ...S.spaces.map((sp, i) => ({ label: sp.name, icon: `kind-${sp.kind || "general"}`, checked: S.space === sp.id, hint: i < 9 ? `Ctrl ${i + 1}` : "",
        run: () => switchSpace(sp.id) })),
      "sep",
      { label: "Manage spaces", icon: "gear", run: () => go("#settings/spaces") },
    ], close);
  }, { label: "Choose a space" });
}
function switchSpace(id) {
  // a chat belongs to one space: switching starts a new chat there, unless this chat is still empty
  if (S.thread && (S.data?.messages?.length || 0) && id !== (S.threadSpace || "")) { setSpace(id); newChat({ keepSpace: true }); }
  else setSpace(id);
}
$("#space-btn").addEventListener("click", (e) => spacePopover(e.currentTarget));

// ---------- chats ----------

async function loadThreads(q = "", { sidebar = true } = {}) {
  const d = await api(`/api/threads?limit=20&q=${encodeURIComponent(q)}`).catch(() => ({ threads: [] }));
  if (!q) S.threads = d.threads;
  if (sidebar) {
    S.threadResults = d.threads;
    renderThreadList(d.threads, q);
  }
  return d.threads;
}

function renderThreadList(threads = S.threadResults || S.threads, query = S.threadQuery) {
  const list = $("#thread-list");
  if (!list) return;
  if (!threads.length) {
    fill(list, h("li", { class: "thread-empty" }, query ? "No chats match that search." : "Your chats will show up here."));
    return;
  }
  fill(list, ...threads.map((t) => {
    const space = S.spaces.find((x) => x.id === t.space_id);
    const detail = [space?.name, `${t.messages || 0} messages`].filter(Boolean).join(" · ");
    return h("li", {}, h("button", { type: "button", class: `thread-item${t.id === S.thread ? " current" : ""}`,
      "aria-current": t.id === S.thread ? "page" : null, onclick: () => go(`#chat/${t.id}`) },
    h("span", { class: "thread-avatar", "aria-hidden": "true" }, icon(space ? `kind-${space.kind || "general"}` : "chat")),
    h("span", { class: "thread-copy" }, h("span", { class: "thread-title" }, t.title),
      h("span", { class: "thread-detail" }, detail || "Tandem chat"))));
  }));
}

function renderWorkspace() {
  const thread = S.threads.find((t) => t.id === S.thread);
  $("#chat-title").textContent = thread?.title || "New chat";
  const status = S.status || {};
  const indicator = $("#agent-indicator");
  const state = status.killed ? "Paused" : status.daemon ? "Ready" : "Offline";
  const model = status.local_model || status.provider || "Model not configured";
  $("#agent-state").textContent = state;
  $("#agent-model").textContent = model;
  $(".agent-badge").setAttribute("aria-label", `Tandem agent · ${state} · ${model}`);
  indicator.classList.toggle("offline", !status.daemon || status.killed);
  indicator.title = `Agent ${state.toLowerCase()}`;
  renderThreadList();
}

$("#thread-new").addEventListener("click", () => newChat());
$("#thread-new-list").addEventListener("click", () => newChat());
$("#thread-search").addEventListener("input", (e) => {
  S.threadQuery = e.currentTarget.value;
  clearTimeout(S.threadSearchTimer);
  S.threadSearchTimer = setTimeout(() => loadThreads(S.threadQuery), 120);
});
$("#nav-activity").addEventListener("click", () => go("#activity"));
$("#nav-spaces").addEventListener("click", () => go("#settings/spaces"));
$("#nav-memory").addEventListener("click", () => go("#settings/memory"));
$("#nav-settings").addEventListener("click", () => go("#settings"));

function chatsPopover(anchor) {
  popover(anchor, (el, close) => {
    const input = h("input", { type: "search", placeholder: "Search chats", "aria-label": "Search chats", autofocus: true });
    const list = h("div", { class: "menu", role: "menu" });
    const load = async () => {
      const ths = await loadThreads(input.value, { sidebar: false });
      fill(list, ...(ths.length ? ths.map((t) => h("button", { type: "button", role: "menuitem", class: `mitem${t.id === S.thread ? " current" : ""}`,
        onclick: () => { close(); go(`#chat/${t.id}`); } }, icon("chat"), h("span", { class: "mlabel" }, t.title),
        h("span", { class: "mhint" }, S.spaces.find((x) => x.id === t.space_id)?.name || ""))) : [h("p", { class: "muted small pad" }, "No chats yet.")]),
        h("div", { class: "sep" }), h("button", { type: "button", role: "menuitem", class: "mitem", onclick: () => { close(); openPalette("chat:"); } },
          icon("search"), h("span", { class: "mlabel" }, "Show all")));
    };
    let tm;
    input.addEventListener("input", () => { clearTimeout(tm); tm = setTimeout(load, 150); });
    el.append(h("div", { class: "pad" }, input), list);
    load();
  }, { label: "Chats", cls: "chats-pop" });
}

function newChat({ keepSpace = false } = {}) {
  S.thread = null; S.threadSpace = null; S.data = null; S.sig = "";
  S.opts.criteria = [];
  clearTimeout(S.threadSearchTimer);
  S.threadQuery = "";
  S.threadResults = null;
  $("#thread-search").value = "";
  history.replaceState(null, "", "#chat");
  if (!keepSpace) renderTop();
  renderChat(true);
  renderWorkspace();
  $("#msg").focus();
}

async function openThread(id) {
  S.thread = id; S.sig = ""; S.limit = 80;
  store.set("thread", id);
  await refresh(true);
  const th = S.threads.find((t) => t.id === id) || (await loadThreads()).find((t) => t.id === id);
  S.threadSpace = th?.space_id || "";
  if (th && th.space_id !== undefined && (th.space_id || "") !== S.space) setSpace(th.space_id || "", { quiet: true });
  renderWorkspace();
}

// ---------- the conversation ----------

// Any action whose failure isn't handled where it happens still tells you, instead of failing silently.
addEventListener("unhandledrejection", (e) => {
  const m = e.reason?.message;
  if (!m || m === "signed out") return;
  e.preventDefault();
  say(`That didn't work: ${m}`);
});

let observer = null;
const visibleTasks = new Set();

function agentMessage(content, id = null) {
  return h("div", { class: "msg agent", id },
    h("span", { class: "agent-avatar", "aria-hidden": "true" }, mark("mark")),
    h("div", { class: "agent-content" }, content));
}

async function refresh(force = false) {
  try {
    if (!S.thread) {
      S.status = await api("/api/status");
      S.user = S.status.user || S.user;
      renderTop();
      if (force) renderChat(true);
      return;
    }
    const d = await api(`/api/chat?thread=${S.thread}&limit=${S.limit || 80}`);
    S.status = d.status; S.user = d.status.user || S.user;
    renderTop();
    const sig = JSON.stringify([d.messages.map((m) => m.id), Object.values(d.tasks).map((t) => [t.status, t.updated_at, t.run?.steps, t.applied, t.discarded, JSON.stringify(t.criteria)]),
      d.proposals.map((p) => p.id), (S.local.get(KEY(S.thread)) || []).length, updateSig(d.status.update)]);
    if (sig === S.sig && !force) return;
    S.sig = sig; S.data = d;
    renderChat(false);
  } catch (e) {
    if (e.message === "signed out") return;
    if (e.status === 404 && S.thread) {  // a chat you can't see (or that's gone): start fresh, don't retry forever
      newChat();
      localNote("That chat isn't available. This is a new one.");
      return;
    }
    $("#conn-note").hidden = false;
    $("#conn-note").textContent = `Tandem isn't responding (${e.message}). Retrying…`;
    return;
  }
  $("#conn-note").hidden = true;
}

const updateSig = (u) => (u ? JSON.stringify([u.available, u.skipped, u.when, u.installable, u.news?.at]) : "");

async function showEarlier() {
  const first = $("#convo").children[1];  // keep the oldest visible message where it is on screen
  const top = first?.getBoundingClientRect().top;
  S.limit = (S.limit || 80) + 200;
  await refresh(true);
  if (first?.isConnected) scrollBy(0, first.getBoundingClientRect().top - top);
}

function renderChat(resetScroll) {
  const box = $("#convo");
  const d = S.data;
  renderWorkspace();
  const local = S.local.get(KEY(S.thread)) || [];
  const empty = !S.thread || (!d?.messages?.length && !local.length);
  document.body.classList.toggle("empty", empty);
  if (empty) { renderEmpty(); renderTray(); return; }
  const atBottom = innerHeight + scrollY >= document.documentElement.scrollHeight - 140;
  const out = [];  // [key, signature, build]: only entries whose signature changed are rebuilt
  if (d.more) out.push(["more", String(d.messages[0]?.id), () => h("div", { class: "earlier" }, btn("Show earlier messages", "quiet", showEarlier))]);
  const items = [...d.messages.map((m) => ({ at: m.created_at, m })), ...local.map((c, i) => ({ at: c.at, c, i }))]
    .sort((a, b) => a.at.localeCompare(b.at));
  for (const it of items) {
    if (it.c) { out.push([`l-${it.i}`, "", () => agentMessage(it.c.build())]); continue; }
    const m = it.m;
    if (m.role === "user") out.push([`u-${m.id}`, "", () => userMsg(m)]);
    if (m.role === "note") out.push([`n-${m.id}`, "", () => agentMessage(noteCard(m))]);
    const t = m.task_id && d.tasks[m.task_id];
    if (t && (m.role === "user" || m.role === "agent")) {
      out.push([`t-${t.id}-${m.id}`, JSON.stringify(t), () => agentMessage(cards.taskReply(t, m), `t-${t.id}`)]);
    }
  }
  // ideas are not about any one chat: show them in your newest chat only (they always wait in Activity too)
  if (!S.threads.length || S.threads[0].id === S.thread) {
    for (const p of d.proposals) out.push([`p-${p.id}`, JSON.stringify(p), () => agentMessage(cards.proposalCard(p))]);
    const u = d.status.update;
    if (u && (u.news || (u.available && !u.skipped))) out.push(["update", updateSig(u), () => agentMessage(cards.updateCard(u))]);
  }
  reconcile(box, out);
  watchReplies();
  renderTray();
  renderSend();
  if (resetScroll || atBottom) scrollTo({ top: document.documentElement.scrollHeight, behavior: "auto" });
  for (const a of d.messages.length ? Object.values(d.tasks).flatMap((t) => t.approvals || []) : []) announceApproval(a);
  for (const t of Object.values(d.tasks)) {  // the log itself is silent, so a finished reply is announced once
    const was = taskSeen.get(t.id);
    taskSeen.set(t.id, t.status);
    if (was && was !== t.status && ["done", "failed", "held_for_claude"].includes(t.status)) shout(`${{ done: "Reply ready", failed: "Task failed", held_for_claude: "Waiting for your OK to ask Claude" }[t.status]}: ${t.title || ""}`);
  }
}
const taskSeen = new Map();

// Keep unchanged messages as they are: focus, open details, typed notes and screen readers stay put.
let shown = { thread: null, nodes: new Map() };
function reconcile(box, out) {
  if (shown.thread !== S.thread || box.children.length !== shown.nodes.size) shown = { thread: S.thread, nodes: new Map() };
  const next = new Map();
  const kids = out.map(([key, sig, build]) => {
    const old = shown.nodes.get(key);
    const el = old && old.sig === sig ? old.el : build();
    if (old && old.el !== el && old.el.contains(document.activeElement)) requestAnimationFrame(() => el.querySelector("button")?.focus());
    next.set(key, { sig, el });
    return el;
  });
  kids.forEach((el, i) => { if (box.children[i] !== el) box.insertBefore(el, box.children[i] || null); });
  while (box.children.length > kids.length) box.lastElementChild.remove();
  shown.nodes = next;
}

// Cards a command saved into the conversation. Their numbers came from code, so a reload shows the same card.
const NOTE_CARDS = {
  stocks_summary: (d) => cards.summaryCard(d),
  stock_desk: (d) => cards.stockSnapshotCard(d),
  stock_analysis: (d) => cards.analysisCard(d),
  stock_compare: (d) => h("div", { class: "compare" }, cards.analysisCard(d.a, { compact: true }),
    d.b ? cards.analysisCard(d.b, { compact: true }) : null),
  stock_watchlist: (d) => cards.watchlistCard(d),
  stock_journal: (d) => cards.journalCard(d),
  today: (d) => cards.todayCard(d, todayAction) || h("p", { class: "muted" }, "Nothing for today from your connected sources."),
};
function noteCard(m) {
  const build = m.kind && NOTE_CARDS[m.kind];
  return build && m.data ? build(m.data) : md(m.text);
}

const announced = new Set();
function announceApproval(a) {
  if (announced.has(a.id)) return;
  announced.add(a.id);
  shout(`Approval needed: ${a.tool.replaceAll("_", " ")}`);
}

function userMsg(m) {
  const more = iconBtn("more", "Message actions", (e) => popover(e.currentTarget, (el, close) => menuItems(el, [
    { label: "Copy", icon: "copy", run: () => navigator.clipboard?.writeText(m.text).then(() => say("Copied")) },
    { label: "Edit and send again", icon: "retry", run: () => prefill(m.text) },
    { label: "Save as playbook", icon: "bookmark", run: () => savePlaybook(m.text) },
  ], close), { label: "Message actions" }), { class: "msg-more" });
  return h("div", { class: "msg user" }, h("div", { class: "bubble" }, m.text), more);
}

// Background tasks tray: this chat's running tasks whose reply is scrolled out of view.
function watchReplies() {
  observer?.disconnect();
  visibleTasks.clear();
  observer = new IntersectionObserver((entries) => {
    for (const e of entries) { const id = e.target.id.slice(2); if (e.isIntersecting) visibleTasks.add(id); else visibleTasks.delete(id); }
    renderTray();
  });
  for (const el of $$("#convo [id^='t-']")) observer.observe(el);
}

function activeTasks() {
  const d = S.data;
  if (!d) return [];
  return Object.values(d.tasks).filter((t) => ["running", "queued", "waiting_approval"].includes(t.status));
}

function renderTray() {
  const tray = $("#tray");
  const hidden = activeTasks().filter((t) => !visibleTasks.has(t.id));
  tray.hidden = !hidden.length || document.body.classList.contains("empty");
  if (tray.hidden) return;
  const open = tray.dataset.open === "1";
  $("#tray-text").textContent = `${hidden.length} task${hidden.length === 1 ? "" : "s"} running`;
  $("#tray-toggle").setAttribute("aria-expanded", String(open));
  $("#tray-list").hidden = !open;
  fill($("#tray-list"), ...hidden.map((t) => h("li", {},
    h("span", { class: "pulse", "aria-hidden": "true" }),
    h("button", { type: "button", class: "linkish", onclick: () => $(`#t-${t.id}`)?.scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth", block: "center" }) }, t.title),
    h("span", { class: "muted small tick", "data-since": t.updated_at }, elapsed(t.updated_at)),
    btn("Cancel", "plain", async (e) => { e.currentTarget.disabled = true; say(await api(`/api/tasks/${t.id}/cancel`, {}).then(() => "Task stopped", (x) => `Couldn't stop it: ${x.message}`)); refresh(true); }))));
}
$("#tray-toggle").addEventListener("click", () => { const t = $("#tray"); t.dataset.open = t.dataset.open === "1" ? "0" : "1"; renderTray(); });

setInterval(() => { for (const el of $$(".tick")) { const since = el.dataset.since || el.closest("[data-since]")?.dataset.since; if (since) el.textContent = elapsed(since); } }, 1000);

// ---------- the empty chat: greeting, Today, suggestions ----------

let todayToken = 0;
async function renderEmpty() {
  const box = $("#convo");
  const sp = S.spaces.find((x) => x.id === S.space);
  const greet = { life: "What should we sort out today?", dev: "What are we building?", stocks: "What should I look into?" }[sp?.kind] || "What can your agent take on?";
  const hero = h("div", { class: "hero" },
    h("span", { class: "hero-mark", "aria-hidden": "true" }, mark("mark")),
    h("h1", { class: "greet" }, greet),
    h("p", { class: "hero-copy" }, "Give Tandem a task. It can plan, use your configured tools, and keep working in the background. Review changes and approvals before they take effect."),
    h("div", { id: "today-slot" }));
  fill(box, hero);
  renderSend();
  const my = ++todayToken;
  const [today, chips] = await Promise.all([api(`/api/today${S.space ? `?space=${S.space}` : ""}`).catch(() => null), suggestionChips(sp)]);
  if (my !== todayToken || !document.body.classList.contains("empty")) return;
  const card = today ? cards.todayCard(today, todayAction) : null;
  const u = S.status?.update; // a new chat has no messages to carry the update card, so it sits above Today
  const upd = u && (u.news || (u.available && !u.skipped)) ? cards.updateCard(u) : null;
  $("#today-slot")?.replaceChildren(...[upd, card].filter(Boolean));
  fill($("#chips"), ...chips.slice(0, 4).map((c) => h("button", { type: "button", class: "schip", onclick: c.run }, c.label)));
}

function todayAction(it) {
  if (it.approval || it.task) { go(`#activity/${it.task || ""}`); return; }
  if (it.send) { sendText(it.send); return; }
  prefill(it.text);
}

async function suggestionChips(sp) {
  const out = [];
  const [apps, board] = await Promise.all([api("/api/approvals").catch(() => []), api("/api/board").catch(() => null)]);
  // only this space's state (all of it when no space is chosen), and only actions that fit the space's kind
  const kind = sp?.kind || "general";
  const inSpace = (taskSpace) => !sp || taskSpace === sp.id;
  const spaceOf = new Map(Object.values(board || {}).flat().map((t) => [t.id, t.space_id]));
  const a = [...apps].reverse().find((x) => inSpace(spaceOf.get(x.task_id)));
  if (a) out.push({ label: `Review: ${a.tool.replaceAll("_", " ")} for “${a.title.slice(0, 40)}”`, run: () => go(`#activity/${a.task_id}`) });
  const held = board?.held_for_claude?.find((t) => !t.parent_id && inSpace(t.space_id));
  if (held) out.push({ label: `Decide on Claude for “${held.title.slice(0, 40)}”`, run: () => go(`#activity/${held.id}`) });
  if (kind === "dev") {
    const dev = (sp?.agents || []).find((x) => x.template === "dev_watcher");
    if (dev) out.push({ label: "Run the Dev watcher", run: async () => { await api(`/api/agents/${dev.id}/run`, {}); say("Dev watcher queued; its report arrives in this space's chat"); } });
  }
  if (kind === "life") {
    const brief = (sp?.agents || []).find((x) => x.template === "life_brief" || x.template === "school_brief");
    if (brief) out.push({ label: `Run ${brief.name}`, run: async () => { await api(`/api/agents/${brief.id}/run`, {}); say(`${brief.name} queued`); } });
  }
  if (kind === "stocks" && S.user.admin) {
    const st = S.stocksCache || (S.stocksCache = await api("/api/stocks").catch(() => null));
    if (st?.enabled && st.watchlist.length) out.push({ label: "Check my watchlist", run: () => sendText("/watchlist") });
  }
  return out;
}

// ---------- composer ----------

const msg = $("#msg");
function grow() { msg.style.height = "auto"; msg.style.height = `${Math.min(msg.scrollHeight, innerHeight * 0.4)}px`; renderSend(); }
msg.addEventListener("input", () => { grow(); slashSuggest(); });
msg.addEventListener("keydown", (e) => {
  const list = $("#slash");
  if (!list.hidden) {
    const items = $$("[role=option]", list);
    let i = items.findIndex((x) => x.getAttribute("aria-selected") === "true");
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      i = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
      items.forEach((x, j) => x.setAttribute("aria-selected", String(j === i)));
      msg.setAttribute("aria-activedescendant", items[i].id);
      return;
    }
    if ((e.key === "Tab" || e.key === "Enter") && i >= 0 && !e.shiftKey) { e.preventDefault(); items[i].click(); return; }
    if (e.key === "Escape") { e.preventDefault(); hideSlash(); return; }
  }
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
});
function prefill(t) { msg.value = t; grow(); msg.focus(); }

function renderSend() {
  const b = $("#send");
  const running = activeTasks().filter((t) => t.status === "running" || t.status === "queued");
  const stop = !msg.value.trim() && running.length > 0;
  b.classList.toggle("stop", stop);
  fill(b, icon(stop ? "stop" : "send"));
  b.setAttribute("aria-label", stop ? "Stop this task" : "Send");
  b.title = stop ? "Stop this task" : "Send (Enter)";
  b.dataset.task = stop ? running[running.length - 1].id : "";
}

$("#composer").addEventListener("submit", async (e) => {
  e.preventDefault();
  const b = $("#send");
  if (b.dataset.task) {
    const id = b.dataset.task; b.disabled = true;
    say(await api(`/api/tasks/${id}/cancel`, {}).then(() => "Task stopped", (x) => `Couldn't stop it: ${x.message}`));
    b.disabled = false; refresh(true); return;
  }
  const text = msg.value.trim();
  if (!text) return;
  hideSlash();
  await sendText(text, true);
});

async function sendText(text, fromComposer = false) {
  if (await command(text)) { if (fromComposer) { msg.value = ""; grow(); } return; }
  const b = $("#send");
  b.disabled = true;
  const wasEmpty = document.body.classList.contains("empty");
  const first = wasEmpty ? $("#dock").getBoundingClientRect().top : 0;
  try {
    const o = S.opts;
    const r = await api("/api/chat", { text, space: S.space || null, scope: o.scope, pin_local: o.private, team: o.team, review: o.review,
      criteria: o.criteria, thread_id: S.thread, new_thread: !S.thread });
    if (fromComposer) { msg.value = ""; grow(); }
    o.criteria = []; renderPills();
    if (!S.thread) {
      if (S.local.has("new")) { S.local.set(r.thread_id, S.local.get("new")); S.local.delete("new"); }
      S.thread = r.thread_id; S.threadSpace = S.space; store.set("thread", r.thread_id);
      history.replaceState(null, "", `#chat/${r.thread_id}`);
    }
    await loadThreads(S.threadQuery);  // keeps "newest chat" current, so ideas follow the chat you just used
    await refresh(true);
    if (wasEmpty) settleDock(first);
  } catch (x) { say(x.message); localNote(`That didn't go through: ${x.message}`); }
  b.disabled = false;
  msg.focus();
}

// The composer glides from the middle of the screen to the bottom on the first message.
function settleDock(fromTop) {
  if (reduceMotion.matches) return;
  const dock = $("#dock");
  const to = dock.getBoundingClientRect().top;
  const dy = fromTop - to;
  if (Math.abs(dy) < 4) return;
  dock.animate([{ transform: `translateY(${dy}px)` }, { transform: "translateY(0)" }], { duration: 260, easing: "cubic-bezier(0.22, 1, 0.36, 1)" });
}

function addLocal(build) {
  const k = KEY(S.thread);
  const list = S.local.get(k) || [];
  list.push({ at: new Date().toISOString(), build });
  S.local.set(k, list);
  S.sig = "";
  if (!S.thread) {  // a card in a brand-new chat: show it without making a thread
    document.body.classList.remove("empty");
    fill($("#convo"), ...list.map((c) => agentMessage(c.build())));
    renderTray();
  } else renderChat(false);
  scrollTo({ top: document.documentElement.scrollHeight, behavior: reduceMotion.matches ? "auto" : "smooth" });
}
function localNote(text) { addLocal(() => h("div", { class: "reply" }, h("p", { class: "muted" }, text))); }
function localEcho(text) { addLocal(() => h("div", { class: "msg-echo" }, h("span", { class: "bubble" }, text))); }

// ---------- "+" menu and pills ----------

$("#plus").addEventListener("click", (e) => popover(e.currentTarget, (el, close) => {
  const o = S.opts, u = S.user;
  const items = [
    { label: "Space", icon: "spaces", hint: S.spaces.find((x) => x.id === S.space)?.name || "none", run: () => spacePopover($("#plus")) },
  ];
  if (u.admin) items.push({ label: "Folder", icon: "folder", hint: o.scope ? o.scope.split(/[\\/]/).pop() : "none", run: () => folderPopover($("#plus")) });
  items.push(
    { label: "Private", icon: "lock", checked: o.private, run: () => { o.private = !o.private; renderPills(); } },
    { label: "Plan first", icon: "plan", checked: o.team, run: () => { o.team = !o.team; renderPills(); } });
  if (u.admin || u.own_model) items.push({ label: "Claude reviews", icon: "review", checked: o.review, run: () => { o.review = !o.review; renderPills(); } });
  items.push({ label: "Done when…", icon: "target", hint: o.criteria.length ? String(o.criteria.length) : "", run: () => criteriaPopover($("#plus")) });
  menuItems(el, items, close);
}, { label: "Options for this message", place: "above" }));

function folderPopover(anchor) {
  popover(anchor, (el, close) => menuItems(el, [
    { heading: "Folder" },
    { label: "No folder", icon: "circle", checked: !S.opts.scope, run: () => { S.opts.scope = null; renderPills(); } },
    ...(S.settings?.autonomy || []).map((a) => ({ label: a.path.split(/[\\/]/).filter(Boolean).pop() || a.path, icon: "folder",
      hint: a.level === "L1" ? "edits a copy" : "read only", checked: S.opts.scope === a.path, run: () => { S.opts.scope = a.path; store.set("scope", a.path); renderPills(); } })),
    "sep", { label: "Share a folder", icon: "gear", run: () => go("#settings/folders") },
  ], close), { label: "Choose a folder", place: "above" });
}

function criteriaPopover(anchor) {
  popover(anchor, (el, close) => {
    const ta = h("textarea", { rows: "4", "aria-label": "Done when, one per line", autofocus: true,
      placeholder: "One per line, for example:\n`pytest -q`\nno new ruff errors\nREADME mentions the new flag" });
    ta.value = S.opts.criteria.join("\n");
    el.append(h("div", { class: "pad crit" }, h("p", { class: "label" }, "Done when"),
      h("p", { class: "muted small" }, "A command in `backticks` runs in the sandbox and must pass, or the attempt fails. Other lines are checked by the local model after it finishes; they never escalate anything."),
      ta, h("div", { class: "actions" }, btn("Done", "primary", () => {
        S.opts.criteria = ta.value.split("\n").map((x) => x.trim()).filter(Boolean).slice(0, 8);
        renderPills(); close(); msg.focus();
      }))));
  }, { label: "Done when", place: "above" });
}

function renderPills() {
  const o = S.opts, box = $("#pills");
  const pill = (label, ic, remove, onclick, cls = "") => h("span", { class: `pill ${cls}` },
    h("button", { type: "button", class: "pill-main", onclick: onclick || null, "aria-label": onclick ? `${label}: change` : null }, icon(ic), h("span", {}, label)),
    remove ? iconBtn("close", `Remove ${label}`, remove, { class: "pill-x" }) : null);
  const sp = S.spaces.find((x) => x.id === S.space);
  fill(box, ...[
    sp ? pill(sp.name, `kind-${sp.kind || "general"}`, () => setSpace(""), (e) => spacePopover(e.currentTarget), "space") : null,
    o.scope ? pill(o.scope.split(/[\\/]/).filter(Boolean).pop(), "folder", () => { o.scope = null; store.set("scope", null); renderPills(); }, (e) => folderPopover(e.currentTarget)) : null,
    o.private ? pill("Private", "lock", () => { o.private = false; renderPills(); }) : null,
    o.team ? pill("Plan first", "plan", () => { o.team = false; renderPills(); }) : null,
    o.review ? pill("Claude reviews", "review", () => { o.review = false; renderPills(); }) : null,
    o.criteria.length ? pill(`Done when · ${o.criteria.length}`, "target", () => { o.criteria = []; renderPills(); }, (e) => criteriaPopover(e.currentTarget)) : null].filter(Boolean));
}

// ---------- slash commands ----------

const COMMANDS = [
  { name: "new", hint: "Start a new chat", run: () => newChat() },
  { name: "today", hint: "Show the Today card here", run: () => todayHere() },
  { name: "tasks", hint: "Open Activity", run: () => go("#activity") },
  { name: "approvals", hint: "What needs your OK", run: () => go("#activity") },
  { name: "stocks", hint: "Market, paper account and setups", kinds: ["stocks"], admin: true, run: () => stockCmd("snapshot") },
  { name: "analyze", arg: "TICKER", hint: "Chart, trend checks and the paper plan", kinds: ["stocks"], admin: true, run: (a) => stockCmd("analyze", a) },
  { name: "compare", arg: "A B", hint: "Two analyses side by side", kinds: ["stocks"], admin: true, run: (a) => stockCmd("compare", a) },
  { name: "watchlist", hint: "Prices, distance from the EMAs, setups", kinds: ["stocks"], admin: true, run: () => stockCmd("watchlist") },
  { name: "journal", hint: "Closed paper trades and stats", kinds: ["stocks"], admin: true, run: () => stockCmd("journal") },
  { name: "repo", hint: "Pick the folder for this chat", kinds: ["dev"], admin: true, run: () => folderPopover($("#plus")) },
  { name: "ci", hint: "Latest CI for this folder's repository", kinds: ["dev"], run: () => sendText(`Check the latest GitHub Actions runs${S.opts.scope ? ` for the repository in ${S.opts.scope.split(/[\\/]/).pop()}` : ""} with github_ci_runs. For each failure give the job, the step and the likely cause from the log.`) },
  { name: "pr", hint: "Open pull requests that need you", kinds: ["dev"], run: () => sendText("List my open pull requests that need my review or have new comments, with github_list_prs. Group them by repository.") },
  { name: "review", arg: "path or PR", hint: "Review code locally (Claude only if you say yes)", kinds: ["dev"], run: (a) => a ? sendText(`Review ${a}: list bugs, risky changes and missing tests, most serious first. Don't change any files.`) : prefill("/review ") },
  { name: "about", hint: "Fill in About you, one question at a time", kinds: ["life"], run: () => startInterview() },
  { name: "models", hint: "Settings › Models", admin: true, run: () => go("#settings/models") },
  { name: "memory", hint: "Settings › Memory and About you", run: () => go("#settings/memory") },
  { name: "spaces", hint: "Settings › Spaces and agents", run: () => go("#settings/spaces") },
  { name: "settings", hint: "Open Settings", run: () => go("#settings") },
  { name: "account", hint: "Settings › Account", public: true, run: () => go("#settings/account") },
  { name: "claude", arg: "task id", hint: "Let Claude take a held task", run: (a) => allowClaudeCmd(a) },
  { name: "stop", hint: "Stop all agents", run: () => stopAll() },
];

function availableCommands() {
  const kind = S.spaces.find((x) => x.id === S.space)?.kind || "general";
  const cmds = COMMANDS.filter((c) => (!c.admin || S.user.admin) && (!c.public || S.user.public));
  const pb = S.playbooks.filter((p) => p.enabled).map((p) => ({ name: p.name, hint: `Playbook · ${p.text.slice(0, 60)}`, playbook: p,
    run: () => runPlaybook(p) }));
  const first = cmds.filter((c) => c.kinds?.includes(kind));
  const rest = cmds.filter((c) => !c.kinds?.includes(kind));
  return [...first, ...pb, ...rest];
}

function slashSuggest() {
  const v = msg.value;
  const m = v.match(/^\/([\w-]*)$/);
  if (!m) { hideSlash(); return; }
  const q = m[1].toLowerCase();
  const items = availableCommands().filter((c) => c.name.startsWith(q)).slice(0, 9);
  if (!items.length) { hideSlash(); return; }
  const list = $("#slash");
  fill(list, ...items.map((c, i) => h("li", { role: "option", id: `sl-${i}`, "aria-selected": i === 0 ? "true" : "false",
    onclick: () => { if (c.arg) prefill(`/${c.name} `); else { msg.value = ""; grow(); hideSlash(); c.run(""); } } },
    h("span", { class: "sname" }, `/${c.name}`, c.arg ? h("span", { class: "sarg" }, ` ${c.arg}`) : null), h("span", { class: "shint" }, c.hint))));
  list.hidden = false;
  msg.setAttribute("aria-expanded", "true");
  msg.setAttribute("aria-activedescendant", "sl-0");
}
function hideSlash() { $("#slash").hidden = true; msg.setAttribute("aria-expanded", "false"); msg.removeAttribute("aria-activedescendant"); }

async function command(text) {
  const kind = S.spaces.find((x) => x.id === S.space)?.kind;
  let m = text.match(/^\/([\w-]+)\s*(.*)$/s);
  if (!m && kind === "stocks") {  // "analyze NVDA" works without the slash in a Stocks space
    const n = text.match(/^(analyze|compare)\s+(.+)$/i);
    if (n) m = [text, n[1].toLowerCase(), n[2]];
  }
  if (!m) return false;
  const [, name, arg] = m;
  const c = availableCommands().find((x) => x.name === name.toLowerCase());
  if (!c) return false;
  await c.run(arg.trim());
  return true;
}

async function allowClaudeCmd(ref) {
  if (!ref) { prefill("/claude "); return; }
  const board = await api("/api/board");
  const t = Object.values(board).flat().find((x) => x.id.endsWith(ref.replace(/^#/, "")));
  if (!t) { localNote(`No task ending in ${ref}.`); return; }
  try { await api(`/api/tasks/${t.id}/allow-claude`, {}); say("Claude allowed for this task"); localNote(`Claude may now take “${t.title}”.`); refresh(true); }
  catch (x) { localNote(x.message); }
}

async function stockCmd(kind, arg = "") {
  const cmd = kind === "snapshot" ? "stocks" : kind;
  const syms = arg.toUpperCase().split(/[\s,]+/).filter(Boolean);
  if (!syms.length && (cmd === "analyze" || cmd === "compare")) { prefill(`/${kind} `); return; }
  try {
    // The server computes the numbers and saves the card, so it survives a reload.
    const r = await api("/api/chat/card", { command: cmd, args: syms.join(" "), thread_id: S.thread, space: S.space || null,
      new_thread: !S.thread });
    if (cmd === "stocks") S.stocksCache = null;
    if (!S.thread) {  // the card opened a new chat: keep it, the way a typed message does
      if (S.local.has("new")) { S.local.set(r.thread_id, S.local.get("new")); S.local.delete("new"); }
      S.thread = r.thread_id; S.threadSpace = S.space || ""; store.set("thread", r.thread_id);
      history.replaceState(null, "", `#chat/${r.thread_id}`);
      loadThreads(S.threadQuery);
    }
    S.sig = "";
    await refresh(true);
  } catch (x) { localNote(x.message); }
}

async function todayHere() { await stockCmd("today"); }  // saved like the stock cards, so it is still there after a reload

// ---------- playbooks ----------

async function loadPlaybooks() {
  const sp = S.space;  // a late answer for a space you already left must not overwrite the current one
  const d = await api(`/api/playbooks${sp ? `?space=${sp}` : ""}`).catch(() => ({ playbooks: [] }));
  if (S.space === sp) S.playbooks = d.playbooks;
}

async function runPlaybook(p) {
  const o = S.opts;
  const keep = { scope: o.scope, criteria: o.criteria };
  if (p.scope_dir && S.user.admin) o.scope = p.scope_dir;
  o.criteria = p.criteria?.length ? [...p.criteria] : [];  // lines you had pending stay for your next message
  await sendText(p.text);
  o.scope = keep.scope;  // the playbook's folder and done-when lines were for that one message
  o.criteria = keep.criteria;
  renderPills();
}

function savePlaybook(text) {
  addLocal(() => {
    const name = h("input", { type: "text", placeholder: "weekly-review", "aria-label": "Playbook name", class: "short" });
    const err = h("p", { class: "err", role: "alert" });
    const card = h("div", { class: "card" }, h("p", { class: "card-title" }, icon("bookmark"), "Save as a playbook"),
      h("p", { class: "muted small" }, `Run it later as /name${S.space ? " in this space" : ""}. The text is saved exactly as you wrote it.`),
      h("p", { class: "quote" }, text.slice(0, 300)),
      h("div", { class: "inline" }, name, btn("Save", "primary", async (e) => {
        const b = e.currentTarget; b.disabled = true;
        try {
          const p = await api("/api/playbooks", { name: name.value, text, space: S.space || null, scope: S.opts.scope, criteria: S.opts.criteria });
          await loadPlaybooks();
          card.replaceWith(h("p", { class: "decided go" }, icon("check"), `Saved. Type /${p.name} to run it.`));
        } catch (x) { err.textContent = x.message; b.disabled = false; }
      })), err);
    setTimeout(() => name.focus(), 0);
    return card;
  });
}

// ---------- About you, by chat ----------

async function startInterview() {
  const prof = await api("/api/profile");
  let i = 0;
  const qs = prof.questions;
  addLocal(() => {
    const card = h("div", { class: "card interview" });
    const step = () => {
      if (i >= qs.length) { fill(card, h("p", { class: "decided go" }, icon("check"), "That's everything. Edit it any time in Settings › Memory.")); return; }
      const [section, q] = qs[i];
      const ta = h("textarea", { rows: "2", "aria-label": q });
      fill(card, h("p", { class: "card-title" }, icon("user"), `About you · ${i + 1} of ${qs.length}`), h("p", {}, q), ta,
        h("div", { class: "actions" }, btn("Next", "primary", () => {
          const a = ta.value.trim();
          if (!a) { i++; step(); return; }
          fill(card, h("p", { class: "card-title" }, icon("user"), `Save this to ${prof.labels[section]}?`), h("p", { class: "quote" }, a),
            h("div", { class: "actions" },
              btn("Save", "primary", async (e) => {
                const b = e.currentTarget;
                b.disabled = true;
                try {
                  const cur = (await api("/api/profile")).sections[section];
                  await api("/api/profile", { section, text: cur ? `${cur}\n${a}` : a });
                } catch (x) { say(`Not saved: ${x.message}`); b.disabled = false; return; }
                say(`Saved to ${prof.labels[section]}`); i++; step();
              }),
              btn("Edit", "quiet", () => { step(); card.querySelector("textarea").value = a; }),
              btn("Skip", "plain", () => { i++; step(); })));
          card.querySelector("button").focus();
        }), btn("Skip", "plain", () => { i++; step(); }), btn("Stop", "plain", () => { i = qs.length; step(); })));
      setTimeout(() => ta.focus(), 0);
    };
    step();
    return card;
  });
}

// ---------- command palette (Ctrl/Cmd+K) ----------

const pal = $("#palette");
let palRestore = null;

async function openPalette(prefix = "") {
  palRestore = document.activeElement;
  closePopover(false);
  const input = $("#pal-input");
  input.value = prefix;
  if (!pal.open) pal.showModal();
  input.focus();
  const [board, ths] = await Promise.all([api("/api/board").catch(() => ({})), loadThreads("", { sidebar: false })]);
  const tasks = Object.values(board).flat().filter((t) => !t.parent_id);
  const groups = () => [
    ...availableCommands().map((c) => ({ g: "Commands", label: `/${c.name}${c.arg ? ` ${c.arg}` : ""}`, hint: c.hint, run: () => (c.arg ? prefill(`/${c.name} `) : c.run("")) })),
    ...ths.map((t) => ({ g: "Chats", key: "chat:", label: t.title, hint: S.spaces.find((x) => x.id === t.space_id)?.name || "", run: () => go(`#chat/${t.id}`) })),
    ...tasks.slice(0, 40).map((t) => ({ g: "Tasks", key: "task:", label: t.title, hint: `${cards.LIVE[t.status] || t.status} · #${short(t.id)}`, run: () => go(`#activity/${t.id}`) })),
    ...S.spaces.map((sp) => ({ g: "Spaces", label: sp.name, hint: "switch space", run: () => switchSpace(sp.id) })),
    ...visibleSections(S.user).map(([id, t]) => ({ g: "Settings", label: t, hint: "Settings", run: () => go(`#settings/${id}`) })),
  ];
  const all = groups();
  const list = $("#pal-list");
  const render = () => {
    let q = input.value.trim().toLowerCase();
    let pool = all;
    const pre = ["chat:", "task:"].find((p) => q.startsWith(p));
    if (pre) { pool = all.filter((x) => x.key === pre); q = q.slice(pre.length).trim(); }
    const hits = pool.filter((x) => !q || x.label.toLowerCase().includes(q) || x.hint?.toLowerCase().includes(q)).slice(0, 40);
    let lastG = "";
    fill(list, ...hits.flatMap((x, i) => {
      const out = [];
      if (x.g !== lastG) { out.push(h("li", { class: "pgroup", role: "presentation" }, x.g)); lastG = x.g; }
      out.push(h("li", { role: "option", id: `po-${i}`, class: "popt", "aria-selected": i === 0 ? "true" : "false",
        onclick: () => { closePalette(false); x.run(); } }, h("span", {}, x.label), h("span", { class: "phint" }, x.hint || "")));
      return out;
    }));
    if (!hits.length) fill(list, h("li", { class: "pempty", role: "presentation" }, "Nothing matches."));
    if (hits.length) input.setAttribute("aria-activedescendant", "po-0"); else input.removeAttribute("aria-activedescendant");
  };
  input.oninput = render;
  render();
}
function closePalette(restore = true) {
  if (!pal.open) return;
  pal.close();
  if (restore && palRestore?.isConnected) palRestore.focus();
}
$("#pal-input").addEventListener("keydown", (e) => {
  const items = $$("#pal-list [role=option]");
  let i = items.findIndex((x) => x.getAttribute("aria-selected") === "true");
  if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    if (!items.length) return;
    i = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
    items.forEach((x, j) => x.setAttribute("aria-selected", String(j === i)));
    items[i].scrollIntoView({ block: "nearest" });
    $("#pal-input").setAttribute("aria-activedescendant", items[i].id);
  }
  if (e.key === "Enter" && i >= 0) { e.preventDefault(); items[i].click(); }
});
pal.addEventListener("cancel", (e) => { e.preventDefault(); closePalette(); });
pal.addEventListener("click", (e) => { if (e.target === pal) closePalette(); });
pal.addEventListener("keydown", (e) => trap(pal, e));

// ---------- keyboard ----------

addEventListener("keydown", (e) => {
  const mod = e.ctrlKey || e.metaKey;
  const typing = /INPUT|TEXTAREA|SELECT/.test(document.activeElement?.tagName) || document.activeElement?.isContentEditable;
  if (mod && e.shiftKey && (e.code === "Period" || e.key === ">" || e.key === ".")) { e.preventDefault(); stopAll(); return; }
  if (mod && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); pal.open ? closePalette() : openPalette(); return; }
  if (mod && e.shiftKey && e.key.toLowerCase() === "o") { e.preventDefault(); closeSheet(); newChat(); return; }
  if (mod && !e.shiftKey && e.key === ",") { e.preventDefault(); go("#settings"); return; }
  if (mod && !e.shiftKey && /^[1-9]$/.test(e.key)) {
    const sp = S.spaces[Number(e.key) - 1];
    if (sp) { e.preventDefault(); switchSpace(sp.id); }
    return;
  }
  if (e.key === "Escape" && closePopover(true)) { e.preventDefault(); return; }
  if (e.key === "/" && !typing && !mod && !sheetOpen() && !pal.open) { e.preventDefault(); msg.focus(); }
});

// ---------- live updates: Server-Sent Events, polling as the fallback ----------

let pending = null;
function soon() { clearTimeout(pending); pending = setTimeout(() => refresh(), 120); }

function connectEvents() {
  if (!("EventSource" in window)) return;
  const es = new EventSource("/api/events");
  es.addEventListener("change", () => { S.stocksCache = null; soon(); });
  es.onopen = () => { S.sse = true; };
  es.onerror = () => { S.sse = false; };
}

let lastPoll = 0;
setInterval(() => {
  if (document.hidden) return;
  const every = S.sse ? 15000 : 1500;
  if (Date.now() - lastPoll >= every) { lastPoll = Date.now(); refresh(); }
}, 500);
document.addEventListener("visibilitychange", () => { if (!document.hidden) refresh(); });
addEventListener("scroll", () => document.body.classList.toggle("scrolled", scrollY > 4), { passive: true });

// ---------- start ----------

async function start() {
  wireSheet();
  let who = null;  // retry a hiccup; if it never answers, show the non-admin app rather than guess admin
  for (let i = 0; i < 4 && !who; i++) {
    who = await api("/api/auth/me").catch(() => null);
    if (!who && i < 3) await new Promise((r) => setTimeout(r, 300 * (i + 1)));  // a restart takes a moment
  }
  who ||= { public: true, admin: false };
  S.user = { ...S.user, public: who.public, admin: who.admin, name: who.user || "you" };
  if (S.user.admin) S.settings = await api("/api/settings").catch(() => null);
  const keepScope = store.get("scope");
  if (keepScope && S.settings?.autonomy?.some((a) => a.path === keepScope)) S.opts.scope = keepScope;
  await Promise.all([loadSpaces(), loadThreads(), loadPlaybooks()]);
  // open the chat in the link, or the last one if it was recent, or a new chat
  const m = location.hash.match(/^#chat\/(\w+)/);
  const last = store.get("thread");
  const recent = S.threads.find((t) => t.id === last && Date.now() - new Date(t.updated_at).getTime() < 2 * 3600e3);
  if (m) await openThread(m[1]);
  else if (!location.hash && recent) { history.replaceState(null, "", `#chat/${recent.id}`); await openThread(recent.id); }
  else { await refresh(true); if (!S.thread) renderChat(true); }
  if (/^#(settings|activity|tasks|spaces|stocks|models|memory|account|approvals|dashboard)/.test(location.hash)) route();
  connectEvents();
  if (!sheetOpen()) msg.focus();
}
start();
