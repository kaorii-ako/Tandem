// Tandem dashboard: the departures board for your agents. Polls; no framework.

const TOKEN = document.querySelector('meta[name="tandem-token"]').content;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const $ = (s, el = document) => el.querySelector(s);

async function api(path, body) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Tandem-Token": TOKEN },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || data.error || r.statusText);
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

function flap(el, text) {
  text = String(text);
  el.dataset.target = text;
  if (el.textContent === text || el.dataset.flipping) return;
  if (reduceMotion.matches) { el.textContent = text; return; }
  el.dataset.flipping = "1";
  el.animate([{ transform: "rotateX(0deg)", opacity: 1 }, { transform: "rotateX(-88deg)", opacity: 0.3 }],
    { duration: 90, easing: "cubic-bezier(0.55, 0, 1, 0.45)" }).onfinish = () => {
    el.textContent = el.dataset.target;
    el.animate([{ transform: "rotateX(88deg)", opacity: 0.3 }, { transform: "rotateX(0deg)", opacity: 1 }],
      { duration: 150, easing: "cubic-bezier(0.23, 1, 0.32, 1)" }).onfinish = () => {
      delete el.dataset.flipping;
      if (el.textContent !== el.dataset.target) flap(el, el.dataset.target);
    };
  };
}

const LABEL = { queued: "Queued", running: "Working", waiting_approval: "Needs you", held_for_claude: "Held",
                done: "Done", failed: "Failed", cancelled: "Halted" };
const KIND = { running: "run", waiting_approval: "warn", held_for_claude: "warn", done: "go", failed: "stop", cancelled: "stop" };

function ago(iso) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}

// ---------- state ----------

let status = null;
const open = new Set();          // expanded task ids
const statusEls = new Map();     // task id -> flap element (so status changes flip in place)

// ---------- band + kill switch ----------

function renderBand() {
  const s = status;
  const band = $("#band");
  const need = s.approvals + s.proposals;
  const c = s.counts;
  band.classList.toggle("halted", s.killed);
  band.classList.toggle("calm", !s.killed && need === 0);
  flap($("#gate"), s.killed ? "!" : need);
  flap($("#band-title"), s.killed ? "All agents halted"
    : need ? `${need} decision${need === 1 ? "" : "s"} need${need === 1 ? "s" : ""} you`
    : (c.running || 0) ? `${c.running} agent${c.running === 1 ? "" : "s"} working` : "Nothing needs you");
  const bits = [];
  if (c.queued) bits.push(`${c.queued} queued`);
  if (c.held_for_claude) bits.push(`${c.held_for_claude} held`);
  bits.push(`$${s.spent_today.toFixed(2)} of $${s.daily_cap.toFixed(2)} today`);
  $("#band-sub").textContent = s.killed ? "Nothing runs until you resume. Running tasks were cancelled; their sandboxes are kept." : bits.join(" · ");
  $("#band-action-label").textContent = s.killed ? "Resume agents" : need ? "Review below" : "New task";
  const via = { account: "Anthropic account", google_cloud: "Google Cloud", vertex: "Vertex AI", api_key: "API key" }[s.claude_auth];
  $("#where").textContent = `${s.local_model} on ${s.managed ? "Tandem's llama.cpp" : s.provider}` +
    (s.harness !== "builtin" ? ` via ${s.harness}` : "") +
    (s.claude_model ? ` · ${s.claude_model} (${via}) on escalation` : " · local-only");
  $("#dot").className = `dot${s.killed ? " stop" : s.daemon ? "" : " off"}`;
  const k = $("#kill");
  k.disabled = s.killed;
  k.lastChild.textContent = s.killed ? "Halted" : "Stop all agents";
}

$("#kill").addEventListener("click", async () => {
  const t0 = performance.now();
  try {
    await api("/api/kill", {});
    say(`All agents halted in ${Math.round(performance.now() - t0)} ms`);
  } catch (e) { say(`Kill failed: ${e.message}`); }
  await refresh();
});

$("#band-action").addEventListener("click", async () => {
  if (status?.killed) { await api("/api/kill/release", {}); say("Agents resumed"); return refresh(); }
  if (status && status.approvals + status.proposals) { $("#needs").scrollIntoView({ behavior: reduceMotion.matches ? "auto" : "smooth" }); return; }
  const f = $("#newtask");
  f.hidden = !f.hidden;
  if (!f.hidden) $("#nt-spec").focus();
});

// ---------- new task ----------

$("#nt-cancel").addEventListener("click", () => { $("#newtask").hidden = true; });
$("#newtask").addEventListener("submit", async (e) => {
  e.preventDefault();
  $("#nt-error").textContent = "";
  try {
    const r = await api("/api/tasks", {
      spec: $("#nt-spec").value, scope: $("#nt-scope").value.trim() || null, verify: $("#nt-verify").value.trim() || null,
      pin_local: $("#nt-private").checked, team: $("#nt-team").checked, tags: $("#nt-review").checked ? ["review"] : [],
    });
    $("#newtask").reset(); $("#newtask").hidden = true;
    open.add(r.id); say("Task queued"); refresh();
  } catch (err) { $("#nt-error").textContent = err.message; }
});

// ---------- needs you ----------

let needsSig = "", tasksSig = "";

async function renderNeeds() {
  const [apps, props] = await Promise.all([api("/api/approvals"), api("/api/proposals")]);
  const sig = JSON.stringify([apps.map((a) => a.id), props.map((p) => p.id)]);
  if (sig === needsSig) return;  // don't wipe a half-typed feedback box
  needsSig = sig;
  const wrap = $("#needs");
  const items = [];
  for (const a of apps) {
    let args = a.args;
    try { args = JSON.stringify(JSON.parse(a.args), null, 2); } catch {}
    const decide = (approve) => async () => { await api(`/api/approvals/${a.id}`, { approve }); say(approve ? "Approved" : "Rejected"); refresh(); };
    items.push(h("div", { class: "item" },
      h("div", { class: "what" }, h("span", { class: "status warn" }, "Approve?"), a.tool.replace("_", " ")),
      h("div", { class: "note" }, `for “${a.title}”`),
      h("pre", { class: "args mono" }, args),
      a.tainted ? h("div", { class: "warnline" }, icon("warn"), "Requested after the agent read untrusted content") : null,
      a.rationale ? h("p", { class: "note" }, `Agent's stated reason (unverified): ${a.rationale.slice(0, 300)}`) : null,
      h("div", { class: "actions" },
        h("button", { class: "btn small on-ground", type: "button", onclick: decide(true) }, "Approve"),
        h("button", { class: "btn small quiet", type: "button", onclick: decide(false) }, "Reject"))));
  }
  for (const p of props) {
    const fb = h("input", { type: "text", placeholder: "Feedback (optional, shapes future ideas)", "aria-label": "Feedback" });
    const decide = (approve) => async () => { await api(`/api/proposals/${p.id}`, { approve, note: fb.value }); say(approve ? "Accepted" : "Declined"); refresh(); };
    items.push(h("div", { class: "item" },
      h("div", { class: "what" }, h("span", { class: "status" }, `Idea · ${p.max_level}`), p.title),
      h("p", { class: "note" }, p.spec),
      h("p", { class: "note" }, `Why: ${p.why}`),
      h("div", { style: "margin-top:10px" }, fb),
      h("div", { class: "actions" },
        h("button", { class: "btn small on-ground", type: "button", onclick: decide(true) }, "Accept"),
        h("button", { class: "btn small quiet", type: "button", onclick: decide(false) }, "Decline"))));
  }
  if (!items.length) items.push(h("p", { class: "empty" }, "Nothing waiting. External actions (email, network writes, deleting outside the sandbox) will appear here before they happen."));
  wrap.replaceChildren(...items);
}

// ---------- tasks ----------

function statusChip(id, st) {
  let el = statusEls.get(id);
  if (!el) { el = h("span", { class: "flap" }, LABEL[st]); statusEls.set(id, el); }
  else flap(el, LABEL[st]);
  return h("span", { class: `status ${KIND[st] || ""}` }, h("span", { class: "flapwrap" }, el));
}

async function renderTasks() {
  const board = await api("/api/board");
  const order = ["waiting_approval", "running", "queued", "held_for_claude", "failed", "done", "cancelled"];
  const all = order.flatMap((k) => board[k]).filter((t) => !t.parent_id);
  const sig = JSON.stringify([all.map((t) => [t.id, t.status, t.updated_at]), [...open]]);
  if (sig === tasksSig) return;  // keep scroll position inside open diffs
  tasksSig = sig;
  $("#task-count").textContent = all.length ? `${all.length}` : "";
  const list = $("#tasks");
  if (!all.length) {
    list.replaceChildren(h("p", { class: "empty" }, "No tasks yet. Start one with New task, or from a terminal: tandem run \"…\" --scope <folder>"));
    return;
  }
  const rows = [];
  for (const t of all) {
    const tags = JSON.parse(t.tags || "[]");
    const row = h("div", { class: "row", role: "button", tabindex: "0", "aria-expanded": open.has(t.id) ? "true" : "false",
      onclick: () => toggle(t.id), onkeydown: (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); toggle(t.id); } } },
      statusChip(t.id, t.status),
      h("span", { class: "title" }, t.title, h("span", { class: "meta" },
        [short(t.id), t.source, ...tags.filter((x) => x !== "team"), tags.includes("team") ? "team" : null].filter(Boolean).join(" · "))),
      h("span", { class: "when" }, ago(t.updated_at)));
    rows.push(row);
    if (open.has(t.id)) rows.push(await detail(t.id));
  }
  list.replaceChildren(...rows);
}

function toggle(id) { open.has(id) ? open.delete(id) : open.add(id); renderTasks(); }
// child steps update without the root's updated_at changing: re-render open details now and then
setInterval(() => { if (open.size && !document.hidden) { tasksSig = ""; renderTasks(); } }, 6000);

function diffView(diff) {
  const pre = h("pre", { class: "diff mono" });
  for (const line of diff.split("\n").slice(0, 1500)) {
    const cls = line.startsWith("+") && !line.startsWith("+++") ? "add" : line.startsWith("-") && !line.startsWith("---") ? "del" : line.startsWith("@@") ? "hunk" : "";
    pre.append(cls ? h("span", { class: cls }, line) : line, "\n");
  }
  return pre;
}

async function detail(id) {
  const d = await api(`/api/tasks/${id}`);
  const t = d.task;
  const ladder = h("ol", { class: "ladder" }, d.runs.map((r) => h("li", {},
    h("span", { class: `rung ${r.provider === "claude" ? "claude" : ""}`, title: `rung ${r.attempt}` }, String(r.attempt)),
    h("span", {}, h("span", { class: "who" }, `${r.role} · ${r.provider}:${r.model}`),
      r.fail_signal ? h("span", { class: "sig" }, `  ${r.fail_signal.replaceAll("_", " ")}`) : null),
    h("span", { class: "fit" }, `${r.steps} steps · $${r.cost_usd.toFixed(4)}`),
    h("span", { class: "why" }, `Why: ${r.route_reason}${r.fail_detail ? ` · ${r.fail_detail.slice(0, 240)}` : ""}${r.tainted ? " · read untrusted content" : ""}`))));
  const kids = d.children.length ? h("div", { class: "board", style: "margin-top:14px" }, d.children.map((c, i) =>
    h("div", { class: "row", style: "grid-template-columns:28px 1fr auto;min-height:44px" },
      h("span", { class: "fit" }, String(i + 1)), h("span", {}, c.title), statusChip(c.id, c.status)))) : null;
  const withDiff = [...d.runs].reverse().find((r) => r.has_sandbox && r.diff);
  const actions = withDiff && t.status === "done" ? h("div", { class: "actions" },
    h("button", { class: "btn small on-ground", type: "button", onclick: async (e) => {
      e.target.disabled = true;
      try { await api(`/api/tasks/${id}/apply`, {}); say("Applied to your folder"); e.target.textContent = "Applied"; }
      catch (err) { say(err.message); e.target.disabled = false; alertLine.textContent = err.message; }
    } }, "Apply to folder"),
    h("button", { class: "btn small quiet", type: "button", onclick: async (e) => {
      await api(`/api/tasks/${id}/discard`, {}); say("Sandbox discarded"); e.target.textContent = "Discarded"; e.target.disabled = true;
    } }, "Discard")) : null;
  const alertLine = h("p", { class: "error", role: "alert" });
  return h("div", { class: "detail" },
    h("p", { class: "note", style: "margin:12px 0" }, t.spec.slice(0, 600)),
    ladder, kids,
    t.result ? h("div", { class: "result" }, t.result) : null,
    withDiff ? diffView(withDiff.diff) : null, actions, alertLine);
}

// ---------- audit ----------

async function renderAudit() {
  const a = await api("/api/audit?n=40");
  $("#audit").replaceChildren(...a.entries.map((e) => h("div", {},
    h("span", {}, new Date(e.ts).toLocaleTimeString()), h("span", {}, e.actor), h("span", {}, e.event),
    h("span", { title: e.data }, e.data))));
}
$("#verify").addEventListener("click", async () => {
  const a = await api("/api/audit?n=1&verify=true");
  $("#verify-result").textContent = a.verified ? "chain intact" : `broken at entry ${a.broken_at}`;
});

// ---------- loop ----------

let busy = false;
async function refresh() {
  if (busy) return;
  busy = true;
  try {
    status = await api("/api/status");
    renderBand();
    await Promise.all([renderNeeds(), renderTasks(), renderAudit()]);
  } catch (e) {
    $("#where").textContent = `Daemon unreachable (${e.message})`;
    $("#dot").className = "dot off";
  }
  busy = false;
}

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 2000);
