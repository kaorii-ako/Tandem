// The Activity sheet and the Settings sheet. Settings is one scrolling page with a row of jump links at the top.
// The form logic below is carried over from the old views (folders, alerts, accounts, rules, secrets, people,
// models, memory, spaces, stocks, account); only the presentation changed.

import { $, ago, api, btn, chip, h, icon, iconBtn, money, num, reduceMotion, say, short, signed, store, waitJob, fill } from "./core.js";
import { approvalCard, askFirstCard, hooks, KIND, LIVE, proposalCard, taskDetail } from "./cards.js";
import { openSheet } from "./overlay.js";

const section = (id, title, ...kids) => h("section", { class: "sect", id: `set-${id}`, "aria-labelledby": `set-${id}-h` },
  h("h3", { id: `set-${id}-h` }, title), ...kids);
const note = (t, ...extra) => h("p", { class: "muted small" }, t, ...extra);
const field = (label, input, hint) => {
  const id = input.id || `f-${Math.random().toString(36).slice(2, 8)}`;
  input.id = id;
  return h("div", { class: "field" }, h("label", { for: id }, label), input, hint ? h("p", { class: "hint" }, hint) : null);
};
const inline = (...kids) => h("div", { class: "inline" }, ...kids);
const errEl = () => h("p", { class: "err", role: "alert" });
const okEl = () => h("p", { class: "ok", role: "status" });

// A setting row: what it is, how it's set now, and the one control that changes it.
const srow = (label, value, control) => h("div", { class: "srow" }, h("div", { class: "sl" }, h("p", { class: "sname" }, label),
  value ? h("p", { class: "sval" }, value) : null), h("div", { class: "sc" }, control || null));

function guard(box, fn) {
  return async (e) => {
    const b = e?.currentTarget;
    if (b) b.disabled = true;
    const err = box.querySelector(":scope > .err") || box.appendChild(errEl());
    err.textContent = "";
    try { await fn(); } catch (x) { err.textContent = x.message; }
    if (b?.isConnected) b.disabled = false;
  };
}

// ---------- Activity ----------

export async function openActivity(focusTask) {
  const body = openSheet("Activity", () => {}, { onClose: hooks.onSheetClose, wide: true });
  await fillActivity(body, focusTask);
}

const openRows = new Set();
async function fillActivity(body, focusTask) {
  const u = hooks.user();
  const [board, apps, props] = await Promise.all([api("/api/board"), api("/api/approvals"),
    u.admin ? api("/api/proposals").catch(() => []) : []]);
  const held = board.held_for_claude.filter((t) => !t.parent_id);
  const needs = h("div", { class: "group" });
  for (const a of apps) needs.append(h("div", { class: "nitem" }, approvalCard(a)));
  for (const t of held) {
    const d = await api(`/api/tasks/${t.id}`).catch(() => null);
    const v = d ? { id: t.id, can_allow_claude: d.can_allow_claude, result: d.task.result,
      signals: d.runs.map((r) => r.fail_signal).filter(Boolean) } : { id: t.id, can_allow_claude: false, result: "Held." };
    needs.append(h("div", { class: "nitem" }, h("p", { class: "muted small" }, `“${t.title}”`), askFirstCard(v)));
  }
  for (const p of props) needs.append(h("div", { class: "nitem" }, proposalCard(p)));
  const filter = h("input", { type: "search", placeholder: "Filter tasks", "aria-label": "Filter tasks", autocomplete: "off" });
  const list = h("div", { class: "tasklist" });
  const running = [...board.running, ...board.queued, ...board.waiting_approval].filter((t) => !t.parent_id);
  const recent = [...board.done, ...board.failed, ...board.cancelled].filter((t) => !t.parent_id)
    .sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  const render = () => {
    const q = filter.value.trim().toLowerCase();
    const rows = recent.filter((t) => !q || t.title.toLowerCase().includes(q) || t.id.endsWith(q));
    fill(list, ...(rows.length ? rows.slice(0, 60).map(taskRow) : [note(q ? "No tasks match." : "No finished tasks yet.")]));
  };
  filter.addEventListener("input", render);
  render();
  fill(body, 
    h("h3", { class: "ghead" }, "Needs you", apps.length + held.length + props.length ? h("span", { class: "count" }, String(apps.length + held.length + props.length)) : null),
    needs.childNodes.length ? needs : note("Nothing is waiting. Actions with outside effects (email, network writes, deleting outside the sandbox) wait here and in the chat before they happen."),
    h("h3", { class: "ghead" }, "Running"),
    running.length ? h("div", { class: "tasklist" }, running.map(taskRow)) : note("Nothing is running."),
    h("h3", { class: "ghead" }, "Recent"), filter, list);
  if (focusTask) body.querySelector(`[data-row="${focusTask}"]`)?.click();
}

function taskRow(t) {
  const tags = JSON.parse(t.tags || "[]");
  const wrap = h("div", { class: "trow-wrap" });
  const row = h("button", { type: "button", class: "trow", "data-row": t.id, "aria-expanded": openRows.has(t.id) ? "true" : "false",
    onclick: async () => {
      const ex = wrap.querySelector(".detail");
      if (ex) { ex.remove(); openRows.delete(t.id); row.setAttribute("aria-expanded", "false"); return; }
      openRows.add(t.id); row.setAttribute("aria-expanded", "true");
      wrap.append(await taskDetail(t.id));
    } },
    chip(LIVE[t.status] || t.status, KIND[t.status]), h("span", { class: "ttitle" }, t.title),
    h("span", { class: "tmeta" }, [short(t.id), t.source, ...tags.filter((x) => x !== "claude_ok")].join(" · ")),
    h("span", { class: "twhen" }, ago(t.updated_at)), icon("chevron", "chev"));
  wrap.append(row);
  if (["running", "queued", "waiting_approval"].includes(t.status)) {
    wrap.append(h("div", { class: "trow-act" }, btn("Stop", "plain", async (e) => {
      e.currentTarget.disabled = true;
      try { await api(`/api/tasks/${t.id}/cancel`, {}); say("Task stopped"); }
      catch (x) { say(`Stop failed: ${x.message}`); e.currentTarget && (e.currentTarget.disabled = false); }
      hooks.refresh(true);
    }, "stop")));
  }
  return wrap;
}

// ---------- Settings ----------

export const SECTIONS = [
  ["general", "General"], ["models", "Models", "admin"], ["memory", "Memory"], ["spaces", "Spaces and agents"],
  ["stocks", "Stocks", "admin"], ["alerts", "Alerts", "admin"], ["accounts", "Connected accounts", "admin"],
  ["folders", "Folders", "admin"], ["account", "Account", "public"], ["people", "People", "publicadmin"],
  ["care", "Health and backups", "admin"], ["advanced", "Advanced", "admin"], ["shortcuts", "Keyboard shortcuts"]];

export function visibleSections(u) {
  return SECTIONS.filter(([, , who]) => !who || (who === "admin" && u.admin) || (who === "public" && u.public)
    || (who === "publicadmin" && u.public && u.admin));
}

export async function openSettings(jump) {
  const u = hooks.user();
  const secs = visibleSections(u);
  const body = openSheet("Settings", () => {}, { onClose: hooks.onSheetClose, wide: true });
  const index = h("nav", { class: "sindex", "aria-label": "Settings sections" }, secs.map(([id, t]) =>
    h("a", { href: `#settings/${id}`, onclick: (e) => { e.preventDefault(); jumpTo(id, true); } }, t)));
  const boxes = Object.fromEntries(secs.map(([id, t]) => [id, section(id, t, note("Loading…"))]));
  fill(body, index, ...Object.values(boxes));
  const fillers = { general: fillGeneral, models: fillModels, memory: fillMemory, spaces: fillSpaces, stocks: fillStocks,
    alerts: fillAlerts, accounts: fillAccounts, folders: fillFolders, account: fillAccount, people: fillPeople,
    care: fillCare, advanced: fillAdvanced, shortcuts: fillShortcuts };
  const settings = u.admin ? await api("/api/settings").catch(() => null) : null;
  hooks.setSettings?.(settings);
  await Promise.all(secs.map(async ([id, t]) => {
    const box = boxes[id];
    try { await fillers[id](box, settings, () => reload(id)); }
    catch (x) { fill(box, h("h3", { id: `set-${id}-h` }, t), h("p", { class: "err", role: "alert" }, x.message)); }
  }));
  if (jump) jumpTo(jump, false);

  async function reload(id) {
    const s = u.admin ? await api("/api/settings").catch(() => settings) : null;
    hooks.setSettings?.(s);
    const box = boxes[id];
    const y = body.scrollTop;
    await fillers[id](box, s, () => reload(id));
    body.scrollTop = y;
  }
}

function jumpTo(id, push) {
  const el = $(`#set-${id}`);
  if (!el) return;
  el.scrollIntoView({ behavior: reduceMotion.matches || !push ? "auto" : "smooth", block: "start" });
  el.querySelector("h3")?.setAttribute("tabindex", "-1");
  el.querySelector("h3")?.focus({ preventScroll: true });
  history.replaceState(null, "", `#settings/${id}`);
}

const head = (box, title) => h("h3", { id: `${box.id}-h` }, title);
const titleOf = (id) => SECTIONS.find((s) => s[0] === id)[1];

// ---------- General ----------

async function fillGeneral(box, s, reload) {
  const err = errEl(), ok = okEl();
  const theme = h("select", { "aria-label": "Theme" }, [["system", "Match the system"], ["dark", "Dark"], ["light", "Light"]]
    .map(([v, t]) => h("option", { value: v, selected: (store.get("theme") || "dark") === v }, t)));
  theme.addEventListener("change", () => { hooks.setTheme(theme.value); say(`Theme: ${theme.selectedOptions[0].text}`); });
  const parts = [srow("Theme", "Dark is the default. Saved in this browser.", theme)];
  if (s) {
    const save = async (patch) => { try { await api("/api/settings", patch); say("Saved"); reload(); hooks.refresh(true); } catch (x) { err.textContent = x.message; } };
    const cs = s.claude_status;
    const cliBackend = s.claude.backend === "claude_code";
    const signed = cliBackend ? Boolean(cs.executable)
      : { account: cs.account.signed_in, google_cloud: cs.google.signed_in, vertex: cs.google.signed_in, api_key: cs.api_key.present }[s.claude.auth];
    const method = h("select", { "aria-label": "Claude sign-in method" },
      [["account", "Anthropic account"], ["google_cloud", "Google Cloud"], ["vertex", "Vertex AI"], ["api_key", "API key"]]
        .filter(([v]) => cliBackend || v !== "account" || cs.account.available !== false)
        .map(([v, t]) => h("option", { value: v, selected: s.claude.auth === v }, t)));
    method.addEventListener("change", () => save({ claude_auth: method.value }));
    const backend = h("select", { "aria-label": "Claude backend" },
      [["api", "Anthropic API", false], ["claude_code", "Claude Code subscription CLI", s.public_enabled]]
       .map(([v, t, disabled]) => h("option", { value: v, selected: s.claude.backend === v, disabled }, t)));
    backend.addEventListener("change", () => save({ claude_backend: backend.value }));
    const harness = h("select", { "aria-label": "Agent harness" },
      Object.entries({ builtin: "Tandem's built-in agent", pi: "pi", opencode: "OpenCode" })
        .map(([v, t]) => h("option", { value: v, selected: s.harness.local === v, disabled: !s.harnesses[v]?.installed }, t)));
    harness.addEventListener("change", () => save({ harness: harness.value }));
    const daily = h("input", { type: "number", min: "0", step: "0.5", value: s.budget.daily_usd, "aria-label": "Daily cap in US dollars", class: "num" });
    const per = h("input", { type: "number", min: "0", step: "0.05", value: s.budget.per_task_usd, "aria-label": "Per-task cap in US dollars", class: "num" });
    const dailyRuns = h("input", { type: "number", min: "1", step: "1", value: s.claude.max_daily_runs, "aria-label": "Claude Code daily run cap", class: "num" });
    const taskRuns = h("input", { type: "number", min: "1", step: "1", value: s.claude.max_runs_per_task, "aria-label": "Claude Code per-task run cap", class: "num" });
    const timeout = h("input", { type: "number", min: "1", max: "3600", step: "1", value: s.claude.timeout_s, "aria-label": "Claude timeout in seconds", class: "num" });
    const verify = async () => {
      if (cliBackend && !confirm("Send one real request through the Claude Code CLI? This uses your signed-in account and is subject to Anthropic's terms and limits.")) return;
      const r = await api("/api/claude/verify", {
        auth: s.claude.auth, gcp_project: s.claude.gcp_project, gcp_workspace_id: s.claude.gcp_workspace_id,
        gcp_region: s.claude.gcp_region, confirm_real_request: cliBackend,
      });
      ok.textContent = r.ok ? (cliBackend ? "Claude Code CLI responded." : `Claude is reachable (${r.models.slice(0, 2).join(", ")}).`) : "";
      err.textContent = r.ok ? "" : r.error;
    };
    const signin = async (kind) => {
      ok.textContent = "Finish signing in in your browser…"; err.textContent = "";
      try {
        await waitJob(await api("/api/claude/login", { kind }), (j) => {
          if (j.result?.url) fill(ok, "If no browser opened, ", h("a", { href: j.result.url, target: "_blank", rel: "noopener" }, "open the sign-in page"), ".");
        });
        ok.textContent = "Signed in. Checking…"; await verify();
      } catch (x) { err.textContent = x.message; ok.textContent = ""; }
    };
    const st = hooks.status();
    parts.unshift(
      st ? h("p", { class: "engine" }, h("span", { class: `dot ${st.killed ? "stop" : st.daemon ? "" : "off"}`, "aria-hidden": "true" }),
        `${s.local.model || "No model"} on ${s.local.managed ? "Tandem's llama.cpp" : s.local.provider}`,
        st.spent_today != null ? ` · $${st.spent_today.toFixed(2)} of $${st.daily_cap.toFixed(2)} Claude spend today` : "") : null);
    parts.push(
      srow("Agent harness", s.harnesses[s.harness.local]?.note || "Drives the local model.", harness),
      srow("Claude backend", "API calls use dollar caps. CLI use is limited by run counts, not dollars.", backend),
      srow("Use Claude", s.claude.enabled ? `Yes · ${s.claude.worker}` : "No, local only",
        btn(s.claude.enabled ? "Turn off" : "Turn on", "quiet", () => save({ claude_enabled: !s.claude.enabled }))),
      srow("Ask before using Claude", cliBackend ? "Claude Code always requires a separate human approval for each task."
        : s.claude.ask_first ? "Yes: Claude runs only on tasks you allow" : "No: Claude steps in when local attempts fail",
        cliBackend ? null : btn(s.claude.ask_first ? "Turn off" : "Turn on", "quiet", () => save({ claude_ask_first: !s.claude.ask_first }))),
      srow("Claude sign-in", h("span", {}, chip(cliBackend ? (signed ? "CLI found on PATH" : "CLI not found on PATH")
        : (signed ? "Signed in" : "Not signed in"), signed ? "go" : "warn")),
        h("div", { class: "inline" }, cliBackend ? null : method,
          cliBackend ? null : s.claude.auth === "account" ? btn("Sign in", "primary", () => signin("account")) :
          cliBackend || s.claude.auth === "api_key" ? null : btn("Sign in with Google", "primary", () => signin("google")),
          btn("Check", "quiet", verify))),
      cliBackend ? srow("Claude Code run caps", "Counts Claude Code task runs, not dollars. No automatic retries.",
        h("div", { class: "inline" }, dailyRuns, h("span", { class: "unit" }, "per day"),
          taskRuns, h("span", { class: "unit" }, "per task"),
          h("span", { class: "unit" }, "timeout (s)"), timeout,
          btn("Save", "quiet", () => save({ claude_max_daily_runs: Number(dailyRuns.value),
            claude_max_runs_per_task: Number(taskRuns.value), claude_timeout_s: Number(timeout.value) }))))
        : srow("Spending caps", "Checked before every Claude API call.", h("div", { class: "inline" },
        h("span", { class: "unit" }, "$"), daily, h("span", { class: "unit" }, "a day"), h("span", { class: "unit" }, "$"), per, h("span", { class: "unit" }, "a task"),
        btn("Save", "quiet", () => save({ daily_usd: Number(daily.value), per_task_usd: Number(per.value) })))),
      cliBackend ? note("Claude Code runs as your OS user without filesystem confinement. It may read or change files outside the task workspace; those changes are not prevented or included in Tandem's diff. File operations requested through Tandem still use its approval and audit flow. Usage is subject to Anthropic's terms and limits: ",
        h("a", { href: "https://code.claude.com/docs/en/legal-and-compliance", target: "_blank", rel: "noopener noreferrer" }, "Anthropic legal and compliance")) : null,
      srow("Keep awake", s.keep_awake ? "On: the computer won't sleep while a task runs" : "Off: the computer may sleep mid-task",
        btn(s.keep_awake ? "Turn off" : "Turn on", "quiet", () => save({ keep_awake: !s.keep_awake }))),
      srow("Desktop control", s.desktop ? "On: agents may ask to use the screen, mouse and keyboard; you approve each action" : "Off: agents can't see or touch your screen",
        btn(s.desktop ? "Turn off" : "Turn on", "quiet", () =>
          (s.desktop || confirm("Let agents ask to see your screen and use the mouse and keyboard? Each action still waits for your yes.")) && save({ desktop: !s.desktop }))),
      updatesRow(s, save, ok, err),
      srow("Config file", h("code", { class: "path" }, s.config_path), null));
  }
  fill(box, head(box, "General"), ...parts.filter(Boolean), ok, err);
}

function updatesRow(s, save, ok, err) {
  const u = hooks.status()?.update;
  const mode = h("select", { "aria-label": "Updates" }, [["auto", "Install when idle"], ["ask", "Ask me first"], ["off", "Don't check"]]
    .map(([v, t]) => h("option", { value: v, selected: s.updates === v }, t)));
  mode.addEventListener("change", () => save({ updates: mode.value }));
  const chan = h("select", { "aria-label": "Update channel" }, [["stable", "Stable"], ["beta", "Beta (pre-releases)"]]
    .map(([v, t]) => h("option", { value: v, selected: s.update_channel === v }, t)));
  chan.addEventListener("change", () => save({ update_channel: chan.value }));
  const check = async () => {
    ok.textContent = "Checking…"; err.textContent = "";
    try {
      const v = await api("/api/update/check", {});
      ok.textContent = v.error ? "" : v.available ? `Tandem ${v.available} is available; see the card in your newest chat.` : `Tandem ${v.version} is the newest version.`;
      err.textContent = v.error || "";
      hooks.refresh(true);
    } catch (x) { err.textContent = x.message; ok.textContent = ""; }
  };
  const desc = !u ? "" : [`Version ${u.version}`, u.available ? `${u.available} available` : null,
    u.checked_at ? `checked ${ago(new Date(u.checked_at * 1000).toISOString())}` : "not checked yet"].filter(Boolean).join(" · ");
  return srow("Updates", desc || "Signed releases from GitHub; your data is backed up before each update.",
    h("div", { class: "inline" }, mode, chan, btn("Check now", "quiet", check)));
}

// ---------- Health and backups ----------

const FIX = { models: ["Open Models", () => jumpTo("models", true)], release: ["Let agents run", () => api("/api/kill/release", {}).then(() => hooks.refresh(true))] };
const kb = (n) => n > 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.ceil(n / 1e3)} KB`;

async function fillCare(box, s, reload) {
  fill(box, head(box, titleOf("care")), note("Checking…"));
  const d = await api("/api/care");
  const err = errEl(), ok = okEl();
  const act = (label, fn) => btn(label, "quiet", async (e) => {
    const b = e.currentTarget;
    b.disabled = true; err.textContent = ""; ok.textContent = "Working…";
    try { await fn(); } catch (x) { err.textContent = x.message; ok.textContent = ""; }
    finally { b.disabled = false; }
  });
  const link = (href, text) => h("a", { href, download: "" }, text);
  const checks = d.checks.map((c) => srow(c.title, c.detail, h("div", { class: "inline" },
    chip(c.ok ? "OK" : "Needs a look", c.ok ? "go" : "warn"),
    c.fix && FIX[c.fix] ? btn(FIX[c.fix][0], "quiet", async () => { await FIX[c.fix][1](); reload(); }) : null)));
  const backup = act("Back up now", async () => {
    const b = await api("/api/care/backup", {});
    reload();
    say(`Backed up (${kb(b.size)})`);
  });
  const restore = (b) => act("Restore", async () => {
    if (!confirm(`Restore ${b.name}? Chats, spaces, memory and settings go back to ${new Date(b.at * 1000).toLocaleString()}. What you have now is kept aside in your Tandem folder. Tandem restarts.`)) { ok.textContent = ""; return; }
    const r = await api("/api/care/restore", { name: b.name });
    ok.textContent = r.restarting ? "Restoring; Tandem restarts in a moment." : "Restore is ready; it takes effect when Tandem next starts.";
  });
  const report = act("Make a report", async () => {
    const r = await api("/api/care/report", {});
    fill(ok, "Report ready: ", link(`/api/care/report/${r.name}`, `download ${r.name}`), " (no chats, keys or tokens), then attach it to a ",
      h("a", { href: "https://github.com/kaorii-ako/Tandem/issues/new", target: "_blank", rel: "noopener noreferrer" }, "new GitHub issue"), ".");
  });
  fill(box, head(box, titleOf("care")), ...checks,
    srow("Backups", "Chats, spaces, memory, settings and saved keys; not models. Keep backup files private.", backup),
    ...d.backups.slice(0, 5).map((b) => srow(new Date(b.at * 1000).toLocaleString(), kb(b.size),
      h("div", { class: "inline" }, link(`/api/care/backup/${b.name}`, "Download"), restore(b)))),
    srow("Report a problem", "A zip with the version, system details, these checks and recent logs, for a GitHub issue.", report),
    ok, err);
}

// ---------- Models ----------

const FIT = { fast: "Fast: all on GPU", moe: "Good: experts in RAM", offload: "Slow: split GPU and CPU", cpu: "CPU only", too_big: "Too big", unknown: "" };

async function fillModels(box, s, reload) {
  fill(box, head(box, "Models"), note("Reading your machine…"));
  const d = await api("/api/models");
  const L = d.local, rec = d.recommendations, p = d.probe;
  const err = errEl(), out = okEl();
  const usage = (hw) => {
    const m = hw.memory, parts = (hw.gpus || []).map((g) => g.used_gb != null
      ? `${g.name.replace(/\s*\[.*\]/, "")}: ${g.used_gb} of ${g.vram_gb} GB video memory in use` : `${g.name}: ${g.vram_gb} GB`);
    if (m.total_gb) parts.push(`RAM: ${(m.total_gb - m.available_gb).toFixed(1)} of ${m.total_gb} GB in use`);
    return parts.join(" · ");
  };
  const useModel = async (m, b) => {
    b.disabled = true; err.textContent = "";
    try {
      await waitJob(await api("/api/models/use", { name: m.name }), (j) => {
        out.textContent = j.total ? `${j.message || "Downloading"} · ${Math.round(j.done / j.total * 100)}% of ${(j.total / 1e9).toFixed(1)} GB` : (j.message || "Working…");
      });
      say(`${m.name} is now in use`); reload(); hooks.refresh(true);
    } catch (x) { err.textContent = x.message; b.disabled = false; out.textContent = ""; }
  };
  const lead = h("div", { class: "lead" },
    h("p", { class: "big" }, L.model || "No model"),
    h("p", { class: "muted small" }, `${L.managed ? "Tandem's llama.cpp" : L.provider} · ${L.base_url}` +
      (p && !p.error ? ` · last test ${p.tok_s} tok/s, ${p.ok ? "ready" : p.chat_only ? "chat only" : "partly ready"}` : "")),
    h("p", {}, chip(d.running ? "Running" : "Stopped", d.running ? "go" : "warn"), " ", h("span", { class: "muted small" }, usage(d.hardware))),
    L.managed ? h("div", { class: "actions" },
      d.running ? btn("Stop", "quiet", async () => { await api("/api/models/stop", {}); reload(); })
        : btn("Start", "primary", async (e) => {
          e.currentTarget.disabled = true; out.textContent = "Starting…";
          try { await waitJob(await api("/api/models/start", {}), (j) => { out.textContent = j.message || "Starting…"; }); reload(); }
          catch (x) { err.textContent = x.message; }
        }, "play")) : null);
  const rows = rec.chat.filter((m) => m.repo).map((m) => {
    const here = (d.llama.models || []).some((f) => f.file === m.file);
    const current = L.managed && L.gguf === m.name;
    return h("li", { class: `mrow ${m.fit}` },
      h("div", {}, h("p", { class: "mname" }, m.name, m.name === rec.pick ? chip("Recommended", "go") : null, here ? chip("Downloaded") : null),
        h("p", { class: "muted small" }, [m.params, m.quant, m.note, `${m.size_gb} GB`, FIT[m.fit]].filter(Boolean).join(" · "))),
      current ? chip("In use", "go") : m.fit === "too_big" ? h("span", {}) :
        btn(here ? "Use" : "Get and use", m.name === rec.pick ? "primary" : "quiet", (e) => useModel(m, e.currentTarget), here ? null : "down"));
  });
  fill(box, head(box, "Models"), lead, out, err,
    h("p", { class: "label" }, "Quantized models for this machine"),
    note(`Sized against ${rec.budget.where}. Mixture-of-experts models keep their experts in system RAM and still run quickly. Switching downloads the file (verified), restarts llama.cpp and tests the model before Tandem uses it.`),
    h("ul", { class: "mlist" }, rows));
}

// ---------- Memory and About you ----------

async function fillMemory(box, s, reload, q = "") {
  const err = errEl(), ok = okEl();
  const prof = await api("/api/profile");
  const pfields = Object.entries(prof.labels).map(([k, label]) => {
    const ta = h("textarea", { rows: "2", "aria-label": label, maxlength: "1200" }, prof.sections[k] || "");
    ta.value = prof.sections[k] || "";
    return [k, ta, field(label, ta)];
  });
  const about = h("div", { class: "about" },
    h("p", { class: "label" }, "About you"),
    note("Agents in every space read this, so they work toward your actual goals. Only you can change it: nothing an agent reads (a file, a web page, an email) can. Don't put passwords or keys here."),
    h("div", { class: "fields" }, pfields.map(([, , f]) => f)),
    h("div", { class: "actions" },
      btn("Save", "primary", guard(box, async () => {
        for (const [k, ta] of pfields) if (ta.value.trim() !== (prof.sections[k] || "")) await api("/api/profile", { section: k, text: ta.value });
        say("About you saved"); reload();
      })),
      btn("Fill it in by chat", "quiet", () => { hooks.closeSheet(); hooks.startInterview(); })),
    srow("Share with Claude", prof.shared_with_claude ? "On: Claude sees it when it works on your tasks (it still asks first)" : "Off: it stays on this machine",
      btn(prof.shared_with_claude ? "Turn off" : "Turn on", "quiet", guard(box, async () => {
        await api("/api/profile/share", { enabled: !prof.shared_with_claude }); reload();
      }))));
  const input = h("input", { type: "search", value: q, placeholder: "Search memory", "aria-label": "Search memory" });
  const go = () => fillMemory(box, s, reload, input.value);
  input.addEventListener("keydown", (e) => { if (e.key === "Enter") go(); });
  const teach = h("input", { type: "text", placeholder: "e.g. Always run the tests before finishing", "aria-label": "Standing instruction" });
  const priv = h("input", { type: "checkbox", id: "mem-priv" });
  const items = await api(`/api/memory?q=${encodeURIComponent(q)}`);
  const pbs = (await api("/api/playbooks").catch(() => ({ playbooks: [] }))).playbooks;
  const playbooks = h("div", { class: "about" },
    h("p", { class: "label" }, "Playbooks"),
    note("Saved prompts you run as /name. Save one from any message you sent (its … menu). Examples start off."),
    pbs.length ? h("ul", { class: "plainlist" }, pbs.map((p) => {
      const name = h("input", { type: "text", value: p.name, "aria-label": `Name of /${p.name}`, class: "short" });
      return h("li", { class: "pbrow" },
        h("p", {}, h("code", {}, `/${p.name}`), " ", p.example ? chip("Example") : null, p.space_id ? chip("One space") : null,
          p.enabled ? null : chip("Off", "warn")),
        h("p", { class: "muted small" }, p.text.slice(0, 160)),
        h("div", { class: "actions" },
          btn(p.enabled ? "Turn off" : "Turn on", "quiet", guard(box, async () => {
            await api(`/api/playbooks/${p.id}`, { enabled: !p.enabled }); await hooks.reloadPlaybooks?.(); reload();
          })),
          inline(name, btn("Rename", "quiet", guard(box, async () => {
            if (name.value.trim() && name.value.trim() !== p.name) {
              await api(`/api/playbooks/${p.id}`, { name: name.value }); await hooks.reloadPlaybooks?.(); reload();
            }
          }))),
          btn("Delete", "plain", guard(box, async () => {
            if (!confirm(`Delete /${p.name}?`)) return;
            await api(`/api/playbooks/${p.id}/delete`, {}); await hooks.reloadPlaybooks?.(); reload();
          }))));
    })) : note("No playbooks yet."));
  fill(box, head(box, "Memory"), about, playbooks,
    h("p", { class: "label" }, "Teach a standing instruction"),
    note("Agents follow these on every task. Only you can add them."),
    inline(teach, btn("Save", "quiet", guard(box, async () => {
      if (!teach.value.trim()) return;
      await api("/api/memory", { content: teach.value, procedural: true, private: priv.checked }); say("Saved"); reload();
    }))),
    h("label", { class: "check" }, priv, " Private (never sent to Claude)"),
    h("p", { class: "label" }, q ? `Results for “${q}”` : "Recent memories"),
    inline(input, btn("Search", "quiet", go)),
    items.length ? h("ul", { class: "mems" }, items.map((m) => h("li", {},
      h("p", {}, chip(m.kind), m.untrusted ? chip("From untrusted content", "warn") : null, m.private ? chip("Private") : null,
        m.space ? chip(m.space) : null),
      h("p", { class: "mtext" }, m.content),
      h("p", { class: "muted small" }, `from ${m.source_type}: ${m.source_ref.slice(0, 80)} · ${ago(m.created_at)}`))))
      : note("Nothing remembered yet. Finished tasks leave a short note here."),
    ok, err);
}

// ---------- Spaces and agents ----------

const PRESETS = [
  ["School", "school_brief", "life", "Classroom, Gmail and Calendar deadlines every weekday morning"],
  ["Dev", "dev_watcher", "dev", "Failing CI and pull requests waiting for you"],
  ["Life", "life_brief", "life", "A short brief of today's calendar, email and issues"],
  ["Stocks", "stocks_screener", "stocks", "A note on the paper desk's setups after the close"],
];
const KIND_LABEL = { life: "Life", dev: "Dev", stocks: "Stocks", general: "General" };

async function fillSpaces(box) {
  const d = await api("/api/spaces");
  const u = hooks.user();
  const err = errEl();
  const run = (fn) => guard(box, async () => { await fn(); await fillSpaces(box); hooks.reloadSpaces(); });
  const have = new Set(d.spaces.map((s) => s.name.toLowerCase()));
  const name = h("input", { type: "text", placeholder: "New space, e.g. Side project", "aria-label": "Space name" });
  const kind = h("select", { "aria-label": "Kind of space" }, d.kinds.map((k) => h("option", { value: k, selected: k === "general" }, KIND_LABEL[k])));
  const presets = PRESETS.filter(([n]) => !have.has(n.toLowerCase()));
  fill(box, head(box, "Spaces and agents"),
    note("A space is a mode: its own chats, agents, memory, accounts and alert rules, and a Today card that fits it. Agents run on the local model with only the tools you give them; anything that sends or changes something still asks you first."),
    presets.length ? h("div", { class: "presets" }, presets.map(([n, tpl, k, why]) => h("button", { type: "button", class: "preset",
      onclick: run(async () => {
        const { id } = await api("/api/spaces", { name: n, kind: k });
        await api(`/api/spaces/${id}/agents`, { template: tpl });
        say(`${n} space created`);
      }) }, h("b", {}, `Add ${n}`), h("span", {}, why)))) : null,
    inline(name, kind, btn("Create space", "quiet", run(async () => {
      if (!name.value.trim()) throw new Error("name the space first");
      await api("/api/spaces", { name: name.value, kind: kind.value });
    }))),
    err,
    ...(d.spaces.length ? d.spaces.map((s) => spaceBlock(s, d, run, u)) : [note("No spaces yet. Add one above.")]));
}

function spaceBlock(s, d, run, u) {
  const tpl = h("select", { "aria-label": `Agent template for ${s.name}` },
    h("option", { value: "" }, "From scratch…"), Object.entries(d.templates).map(([k, t]) => h("option", { value: k }, t.name)));
  const nm = h("input", { type: "text", placeholder: "Agent name", "aria-label": "Agent name" });
  const ins = h("textarea", { rows: "3", placeholder: "What should this agent do? Be specific.", "aria-label": "Agent instructions" });
  const sched = h("input", { type: "text", placeholder: "Cron, e.g. 0 7 * * * (optional)", "aria-label": "Agent schedule", class: "mono" });
  const custom = h("div", { class: "fields" }, nm, sched, ins);
  tpl.addEventListener("change", () => { custom.hidden = !!tpl.value; });
  const teach = h("input", { type: "text", placeholder: `A standing instruction for ${s.name} agents`, "aria-label": "Space instruction" });
  const counts = Object.entries(s.counts || {}).map(([k, v]) => `${v} ${(LIVE[k] || k).toLowerCase()}`).join(" · ");
  const toggles = (list, all, key) => h("div", { class: "chips" }, all.map((a) => {
    const on = list.includes(a);
    return h("button", { type: "button", class: `tchip ${on ? "on" : ""}`, "aria-pressed": on ? "true" : "false",
      onclick: run(() => api(`/api/spaces/${s.id}`, { [key]: on ? list.filter((x) => x !== a) : [...list, a] })) }, a);
  }));
  const kindSel = h("select", { "aria-label": `Kind of ${s.name}` }, d.kinds.map((k) => h("option", { value: k, selected: s.kind === k }, KIND_LABEL[k])));
  kindSel.addEventListener("change", run(() => api(`/api/spaces/${s.id}`, { kind: kindSel.value })));
  const tints = h("div", { class: "tints", role: "radiogroup", "aria-label": `Color for ${s.name}` },
    [null, ...d.tints].map((t) => h("button", { type: "button", role: "radio", class: `tint t-${t || "none"}`, "aria-checked": String((s.tint || null) === t),
      "aria-label": t ? `${t[0].toUpperCase()}${t.slice(1)}` : "Default", title: t || "Default",
      onclick: run(() => api(`/api/spaces/${s.id}`, { tint: t || "" })) })));
  return h("div", { class: "spaceblock" },
    h("div", { class: "space-head" }, h("p", { class: "big" }, h("span", { class: `sdot t-${s.tint || "none"}`, "aria-hidden": "true" }), s.name),
      btn("Archive", "plain", run(async () => { if (confirm(`Archive ${s.name}? Its agents stop; tasks and memory are kept.`)) await api(`/api/spaces/${s.id}/archive`, {}); }))),
    note([s.description, s.scope_dir ? `Folder: ${s.scope_dir}` : null, counts].filter(Boolean).join(" · ") || "No tasks yet."),
    srow("Kind", "Decides its Today card, suggestions and the commands shown first.", kindSel),
    srow("Color", "Only on the space pill and focus ring.", tints),
    u.admin ? srow("Accounts", "What this space's agents may use.", toggles(s.accounts, d.accounts, "accounts")) : null,
    srow(s.alert_events.length ? "Alerts (this space)" : "Alerts (the global rules)", null, toggles(s.alert_events, d.events, "alert_events")),
    h("p", { class: "label" }, "Agents"),
    s.agents.length ? h("ul", { class: "agents" }, s.agents.map((a) => h("li", {},
      h("div", {}, h("p", { class: "mname" }, a.name, a.pin_local ? chip("Private") : null, chip(a.enabled ? "On" : "Off", a.enabled ? "go" : "")),
        h("p", { class: "muted small" }, `${a.schedule ? `cron ${a.schedule}` : "manual"} · ${a.instructions.slice(0, 120)}${a.instructions.length > 120 ? "…" : ""}`)),
      h("div", { class: "inline" },
        btn("Run now", "quiet", run(async () => { await api(`/api/agents/${a.id}/run`, {}); say(`${a.name} queued; its report arrives in the ${s.name} chat`); hooks.refresh(true); })),
        btn(a.enabled ? "Pause" : "Resume", "plain", run(() => api(`/api/agents/${a.id}`, { enabled: !a.enabled }))),
        btn("Remove", "plain", run(async () => { if (confirm(`Remove ${a.name}?`)) await api(`/api/agents/${a.id}/delete`, {}); }))))))
      : note("No agents in this space yet."),
    h("details", { class: "more" }, h("summary", {}, "Add an agent"),
      tpl, custom, h("div", { class: "actions" }, btn("Add agent", "primary", run(() => api(`/api/spaces/${s.id}/agents`, tpl.value ? { template: tpl.value }
        : { name: nm.value, instructions: ins.value, schedule: sched.value, tools: null }))))),
    h("details", { class: "more" }, h("summary", {}, "Teach this space"),
      inline(teach, btn("Save", "quiet", run(async () => {
        if (!teach.value.trim()) return;
        await api("/api/memory", { content: teach.value, procedural: true, space: s.id }); say("Saved");
      })))));
}

// ---------- Stocks (admin: the shared paper desk) ----------

async function fillStocks(box) {
  const d = await api("/api/stocks");
  const err = errEl(), out = okEl();
  const run = (fn) => guard(box, async () => { await fn(); await fillStocks(box); });
  const sym = h("input", { type: "text", placeholder: "Ticker, e.g. NVDA", "aria-label": "Ticker to watch", autocomplete: "off", class: "short" });
  const aSym = h("input", { type: "text", placeholder: "Ticker", "aria-label": "Alert ticker", class: "short" });
  const aOp = h("select", { "aria-label": "Alert direction" }, h("option", { value: "above" }, "above"), h("option", { value: "below" }, "below"));
  const aPx = h("input", { type: "number", min: "0", step: "0.01", placeholder: "Price", "aria-label": "Alert price", class: "num" });
  fill(box, head(box, "Stocks"),
    note("Paper trading only: no brokerage, no real money, free delayed prices that can be wrong or late. Not investment advice. The rules are a fixed reading of third-party summaries of Martin Luk's and Ariel Hernandez's discretionary momentum styles; they only flag candidates and neither trader made or checked them."),
    srow("Stock desk", d.enabled ? `Running after each US close${d.last_day ? `; last bar ${d.last_day}` : ""}. Alerts and news every ${d.rules.alerts_every_min} min while the market is open.` : "Off",
      h("div", { class: "inline" }, btn(d.enabled ? "Turn off" : "Turn on", d.enabled ? "quiet" : "primary", run(() => api("/api/stocks/enable", { enabled: !d.enabled }))),
        btn("Run now", "quiet", run(async () => {
          out.textContent = "Fetching delayed prices…";
          const res = await api("/api/stocks/run", {});
          out.textContent = res.ok ? (res.new_day ? `Processed ${res.day}.` : `Already up to date with ${res.day}.`) : res.why;
        })))),
    out,
    h("p", { class: "label" }, "Watchlist"),
    inline(sym, btn("Watch", "primary", run(() => api("/api/stocks/watchlist", { symbol: sym.value })))),
    d.watchlist.length ? h("div", { class: "chips" }, d.watchlist.map((s) => h("span", { class: "tchip on" }, s,
      iconBtn("close", `Stop watching ${s}`, run(() => api("/api/stocks/watchlist", { symbol: s, remove: true })), { class: "tiny" }))))
      : note("Nothing watched yet. Add a few strong stocks to start."),
    h("p", { class: "label" }, "Price alerts"),
    inline(aSym, aOp, aPx, btn("Add alert", "quiet", run(() => api("/api/stocks/alerts", { symbol: aSym.value, op: aOp.value, price: Number(aPx.value) })))),
    d.alerts.length ? h("ul", { class: "plainlist" }, d.alerts.map((a) => h("li", { class: "lrow" },
      `${a.symbol} ${a.op} ${num(a.price)} `, chip(a.status === "fired" ? `Fired at ${num(a.fired_price)}` : "Active", a.status === "fired" ? "go" : ""),
      a.status === "active" ? btn("Delete", "plain", run(() => api(`/api/stocks/alerts/${a.id}/delete`, {}))) : null)))
      : note("No alerts. You get a message when a price crosses the level you set."),
    rulesForm(d, () => fillStocks(box), err),
    h("div", { class: "actions" }, btn("Reset paper account", "plain", run(async () => {
      if (confirm("Reset the paper account? Positions and trade history are cleared.")) await api("/api/stocks/reset", {});
    }))), err);
}

function rulesForm(d, reload, err) {
  const r = d.rules;
  const n = (k, step) => h("input", { type: "number", step: step || "0.1", value: r[k] });
  const f = { benchmark: h("input", { type: "text", value: r.benchmark, class: "mono" }), starting_cash: n("starting_cash", "1000"),
    risk_pct: n("risk_pct", "0.05"), stop_pct: n("stop_pct"), partial_r: n("partial_r", "0.5"), max_positions: n("max_positions", "1"),
    max_position_pct: n("max_position_pct", "1"), extended_pct: n("extended_pct", "1"), min_adr_pct: n("min_adr_pct"),
    daily_after: h("input", { type: "text", value: r.daily_after, class: "mono" }), alerts_every_min: n("alerts_every_min", "1"),
    allow_shorts: h("input", { type: "checkbox", checked: r.allow_shorts }), news: h("input", { type: "checkbox", checked: r.news }) };
  const L = { benchmark: "Market benchmark", starting_cash: "Starting cash (on reset)", risk_pct: "Risk per trade (%, max 2)",
    stop_pct: "Widest stop (%)", partial_r: "Take a third at (R)", max_positions: "Max open positions", max_position_pct: "Max position size (% of equity)",
    extended_pct: "Very extended (% over 50 SMA)", min_adr_pct: "Minimum daily range (ADR %)", daily_after: "Daily run after (New York time)",
    alerts_every_min: "Price and news checks (minutes)" };
  return h("details", { class: "more" }, h("summary", {}, "Rules"),
    h("div", { class: "fields two" }, Object.entries(L).map(([k, l]) => field(l, f[k]))),
    h("label", { class: "check" }, f.news, " Watchlist news alerts"),
    h("label", { class: "check" }, f.allow_shorts, " Paper-short very extended stocks that lose the 10 EMA"),
    h("div", { class: "actions" }, btn("Save rules", "primary", async (e) => {
      const b = e.currentTarget; b.disabled = true;
      const body = Object.fromEntries(Object.entries(f).map(([k, el]) => [k, el.type === "checkbox" ? el.checked : el.type === "number" ? Number(el.value) : el.value.trim()]));
      try { await api("/api/stocks/rules", body); say("Rules saved"); reload(); } catch (x) { err.textContent = x.message; b.disabled = false; }
    })));
}

// ---------- secrets, alerts, accounts, folders ----------

function secretField(label, envName, env, done) {
  // the env var name is config; the value goes to Tandem's encrypted store and is never shown again
  const st = env[envName] || { set: false, stored: false };
  const input = h("input", { type: "password", autocomplete: "off", placeholder: st.set ? "saved; paste to replace" : "paste it here" });
  const f = field(label, input, `kept as ${envName || "(name not set)"}`);
  f.querySelector("label").append(" ", chip(st.set ? (st.stored ? "Saved" : "From environment") : "Not set", st.set ? "go" : "warn"));
  f.insertBefore(inline(input, btn("Save", "quiet", async (e) => {
    if (!envName) return;
    const b = e.currentTarget; b.disabled = true;
    try { await api("/api/settings/secrets", { name: envName, value: input.value }); input.value = ""; done("Saved (encrypted)"); }
    catch (x) { done(null, x.message); }
    b.disabled = false;
  })), f.querySelector(".hint"));
  return f;
}

function doneFor(box, reload) {
  const err = box.querySelector(".err") || errEl(), ok = box.querySelector(".ok") || okEl();
  return [(msg, problem) => {
    if (problem) { err.textContent = problem; return; }
    err.textContent = ""; if (msg) { ok.textContent = msg; say(msg); }
    reload();
  }, ok, err];
}

async function fillAlerts(box, s, reload) {
  const [done, ok, err] = doneFor(box, reload);
  const n = s.notify;
  const t = (v, ph) => h("input", { type: "text", value: v ?? "", placeholder: ph || "", class: "mono" });
  const dUser = t(n.discord_user_id, "your Discord user id"), tChat = t(n.telegram_chat_id, "your Telegram chat id");
  const server = t(n.ntfy_server, "https://ntfy.sh");
  const events = ["failed", "held", "claude", "approval", "watchdog", "notify"];
  const label = { failed: "a task failed", held: "a task is held", claude: "Claude is needed", approval: "an approval waits",
    watchdog: "the watchdog finds a problem", notify: "reports and stock summaries" };
  const boxes = events.map((ev) => h("label", { class: "check" }, h("input", { type: "checkbox", value: ev, checked: n.events.includes(ev) }), ` ${label[ev]}`));
  const envs = { discord: n.discord_token_env || "TANDEM_DISCORD_BOT_TOKEN", telegram: n.telegram_token_env || "TANDEM_TELEGRAM_BOT_TOKEN",
    ntfy: n.ntfy_topic_env || "TANDEM_NTFY_TOPIC" };
  const save = async () => done(await api("/api/settings/notify", {
    discord_user_id: dUser.value.trim(), telegram_chat_id: tChat.value.trim(), ntfy_server: server.value.trim(),
    discord_token_env: envs.discord, telegram_token_env: envs.telegram, ntfy_topic_env: envs.ntfy,
    events: boxes.map((b) => b.firstChild).filter((c) => c.checked).map((c) => c.value) }) && "Alerts saved");
  fill(box, head(box, "Alerts"),
    note("Where Tandem messages you. Fill in one or more, save, then send a test. Telegram replies (/yes, /no, /claude, /kill, /status) work only from your own chat."),
    h("p", { class: "label" }, "Telegram"), h("div", { class: "fields two" }, secretField("Bot token (from @BotFather)", envs.telegram, s.env, done), field("Chat id", tChat)),
    h("p", { class: "label" }, "Discord"), h("div", { class: "fields two" }, secretField("Bot token", envs.discord, s.env, done), field("Your user id", dUser)),
    h("p", { class: "label" }, "Phone push (ntfy)"), h("div", { class: "fields two" }, secretField("Topic (long and random: anyone who knows it can read it)", envs.ntfy, s.env, done), field("Server", server)),
    h("p", { class: "label" }, "Send me a message when"), h("div", { class: "checks" }, boxes),
    h("div", { class: "actions" }, btn("Save alerts", "primary", async (e) => { const b = e.currentTarget; b.disabled = true; await save().catch((x) => done(null, x.message)); b.disabled = false; }),
      s.notify.channels.length ? btn("Send test", "quiet", async () => {
        try { const r = await api("/api/notify/test", {}); done(Object.entries(r).map(([k, v]) => `${k}: ${v}`).join(" · ")); }
        catch (x) { done(null, x.message); }
      }) : null), ok, err);
}

async function fillAccounts(box, s, reload) {
  const [done, ok, err] = doneFor(box, reload);
  const c = s.connectors_cfg;
  const t = (v, ph) => h("input", { type: "text", value: v ?? "", placeholder: ph || "", class: "mono" });
  const repos = t((c.github_repos || []).join(", "), "owner/name, owner/other (empty: PRs involving you)");
  const gid = t(c.google_client_id, "….apps.googleusercontent.com"), team = t(c.linear_team, "KAO"), cuser = t(c.composio_user_id, "default");
  const save = async () => done(await api("/api/settings/connectors", {
    github_repos: repos.value.split(",").map((x) => x.trim()).filter(Boolean), google_client_id: gid.value.trim(),
    linear_team: team.value.trim().toUpperCase(), composio_user_id: cuser.value.trim() || "default",
    google_client_secret_env: c.google_client_secret_env || "TANDEM_GOOGLE_CLIENT_SECRET" }) && "Accounts saved");
  const conn = (k) => chip(s.connectors[k].connected ? "Connected" : "Not connected", s.connectors[k].connected ? "go" : "");
  const google = async () => {
    ok.textContent = "Finish signing in in your browser…"; err.textContent = "";
    try {
      await waitJob(await api("/api/connectors/google/login", {}), (j) => {
        if (j.result?.url) fill(ok, "If no browser opened, ", h("a", { href: j.result.url, target: "_blank", rel: "noopener" }, "open the Google sign-in page"), ".");
      });
      ok.textContent = "Google connected."; reload();
    } catch (x) { err.textContent = x.message; ok.textContent = ""; }
  };
  fill(box, head(box, "Connected accounts"),
    note("Agents read these on their own; anything that sends or changes something waits for your approval. Tokens are stored encrypted on this machine."),
    h("p", { class: "label" }, "GitHub ", conn("github")), h("div", { class: "fields two" }, secretField("Token (fine-grained: Actions, PRs, issues)", c.github_token_env, s.env, done), field("Repositories to watch", repos)),
    h("p", { class: "label" }, "Google ", conn("google")), note("Create an OAuth client of type Desktop app in Google Cloud, paste its id and secret, save, then Connect Google."),
    h("div", { class: "fields two" }, field("Client id", gid), secretField("Client secret", c.google_client_secret_env || "TANDEM_GOOGLE_CLIENT_SECRET", s.env, done)),
    !s.connectors.google.connected ? h("div", { class: "actions" }, btn("Connect Google", "quiet", google)) : null,
    h("p", { class: "label" }, "Linear ", conn("linear")), h("div", { class: "fields two" }, secretField("API key", c.linear_api_key_env, s.env, done), field("Team key", team)),
    h("p", { class: "label" }, "Notion ", conn("notion")), h("div", { class: "fields two" }, secretField("Integration token", c.notion_token_env, s.env, done)),
    h("p", { class: "label" }, "Composio ", conn("composio")), h("div", { class: "fields two" }, secretField("API key", c.composio_api_key_env, s.env, done), field("User id", cuser)),
    h("div", { class: "actions" }, btn("Save accounts", "primary", async (e) => { const b = e.currentTarget; b.disabled = true; await save().catch((x) => done(null, x.message)); b.disabled = false; })),
    ok, err);
}

const ACCESS = { L0: "Read only", L1: "Read and write (in a copy)" };

async function fillFolders(box, s, reload) {
  const [done, ok, err] = doneFor(box, reload);
  const set = async (body) => { try { await api("/api/settings/folders", body); done(body.remove ? "Folder no longer shared" : "Folder access saved"); hooks.reloadFolders(); } catch (x) { done(null, x.message); } };
  const level = (a) => {
    const sel = h("select", { "aria-label": `Access to ${a.path}` }, Object.entries(ACCESS).map(([v, t]) => h("option", { value: v, selected: a.level === v }, t)));
    sel.addEventListener("change", () => set({ path: a.path, level: sel.value }));
    return sel;
  };
  const path = h("input", { type: "text", class: "mono", placeholder: "/home/you/projects/app", "aria-label": "Folder to share" });
  const add = h("select", { "aria-label": "Access for the new folder" }, Object.entries(ACCESS).map(([v, t]) => h("option", { value: v }, t)));
  fill(box, head(box, "Folders"),
    note("Agents can only see folders you share here. They always work on a copy; with read and write, you review the changes and apply them yourself."),
    s.autonomy.length ? h("ul", { class: "plainlist" }, s.autonomy.map((a) => h("li", { class: "lrow" }, h("code", { class: "path" }, a.path), level(a),
      btn("Stop sharing", "plain", () => set({ path: a.path, remove: true }))))) : note("No folders shared yet."),
    inline(path, add, btn("Share folder", "primary", () => path.value.trim() && set({ path: path.value.trim(), level: add.value }))), ok, err);
}

// ---------- Account and People (public mode) ----------

async function fillAccount(box, s, reload) {
  const d = await api("/api/account");
  const err = errEl(), out = okEl();
  const run = (fn, msg) => async (e) => {
    const b = e.currentTarget; b.disabled = true; err.textContent = ""; out.textContent = "";
    try { await fn(); if (msg) say(msg); await fillAccount(box, s, reload); } catch (x) { err.textContent = x.message; b.disabled = false; }
  };
  const pw = (ac, ph) => h("input", { type: "password", autocomplete: ac, placeholder: ph || "" });
  const oldPw = pw("current-password"), newPw = pw("new-password", "at least 10 characters");
  const parts = [h("p", {}, `Signed in as ${d.name}${d.admin ? " (admin)" : ""}.`)];
  parts.push(h("p", { class: "label" }, "Password"), h("div", { class: "fields two" }, field("Current password", oldPw), field("New password", newPw)),
    h("div", { class: "actions" }, btn("Change password", "quiet", run(async () => {
      const r = await api("/api/account/password", { old: oldPw.value, new: newPw.value });
      document.querySelector('meta[name="tandem-token"]').content = r.csrf;
    }, "Password changed; other devices are signed out"))));
  parts.push(h("p", { class: "label" }, "Two-factor sign-in"));
  if (d.two_factor) {
    const p = pw("current-password", "your password");
    parts.push(h("p", {}, chip("On", "go"), " Signing in asks for a code from your authenticator app."),
      inline(p, btn("Turn off", "quiet", run(() => api("/api/account/2fa/off", { password: p.value }), "Two-factor sign-in is off"))));
  } else {
    const setup = h("div", {});
    parts.push(note("Off. Add a code from an authenticator app to every sign-in."),
      h("div", { class: "actions" }, btn("Set up", "quiet", async (e) => {
        e.currentTarget.disabled = true;
        try {
          const st = await api("/api/account/2fa/begin", {});
          const code = h("input", { type: "text", inputmode: "numeric", autocomplete: "one-time-code", maxlength: "6", placeholder: "6-digit code", "aria-label": "Code from the app", class: "short" });
          fill(setup, note("In your authenticator app, add an account with this setup key (or open the link on your phone):"),
            h("p", { class: "mono key" }, st.secret.match(/.{1,4}/g).join(" ")), h("p", {}, h("a", { href: st.uri }, "Open in authenticator app")),
            inline(code, btn("Confirm", "primary", run(() => api("/api/account/2fa/confirm", { code: code.value }), "Two-factor sign-in is on"))));
          code.focus();
        } catch (x) { err.textContent = x.message; }
      })), setup);
  }
  if (!d.admin) {
    const m = d.model || {};
    const prov = h("select", {}, h("option", { value: "anthropic", selected: m.provider !== "openai" }, "Claude (Anthropic API key)"),
      h("option", { value: "openai", selected: m.provider === "openai" }, "OpenAI-compatible (OpenAI, Codex models, OpenRouter…)"));
    const model = h("input", { type: "text", value: m.model || "", placeholder: "e.g. claude-sonnet-5-5", list: "claude-models", class: "mono" });
    const list = h("datalist", { id: "claude-models" }, Object.keys(d.claude_prices).map((n) => h("option", { value: n })));
    const base = h("input", { type: "url", value: m.base_url || "https://api.openai.com/v1", class: "mono" });
    const key = pw("off", m.key_hint ? `kept (${m.key_hint})` : "paste your API key");
    const pin = h("input", { type: "number", min: "0", step: "0.01", value: m.in_per_mtok ?? "" });
    const pout = h("input", { type: "number", min: "0", step: "0.01", value: m.out_per_mtok ?? "" });
    const cap = h("input", { type: "number", min: "0", step: "0.5", value: m.daily_usd ?? 1 });
    const baseField = field("API address", base);
    const sync = () => {
      baseField.hidden = prov.value !== "openai";
      const p = prov.value === "anthropic" && d.claude_prices[model.value];
      if (p) { pin.value = p.in_per_mtok; pout.value = p.out_per_mtok; }
    };
    prov.addEventListener("change", sync); model.addEventListener("change", sync); sync();
    parts.push(h("p", { class: "label" }, "Your model account"),
      note("When the local model can't finish one of your tasks, Tandem asks you, then uses this account. Your key is encrypted on this machine and never shown again. Spending stops at your daily cap."),
      d.model ? h("p", {}, chip("Saved", "go"), ` ${m.model} · $${d.spent_today.toFixed(4)} of $${m.daily_usd.toFixed(2)} today`) : null,
      h("div", { class: "fields two" }, field("Provider", prov), field("Model", model), baseField, field("API key", key),
        field("Input price (USD per million tokens)", pin), field("Output price (USD per million tokens)", pout), field("Daily cap (USD)", cap)), list,
      h("div", { class: "actions" },
        btn(d.model ? "Save changes" : "Save", "primary", run(() => api("/api/account/model", {
          provider: prov.value, model: model.value.trim(), api_key: key.value, base_url: prov.value === "openai" ? base.value.trim() : "",
          in_per_mtok: Number(pin.value), out_per_mtok: Number(pout.value), daily_usd: Number(cap.value) }), "Model account saved")),
        d.model ? btn("Test", "quiet", async (e) => {
          const b = e.currentTarget; b.disabled = true; out.textContent = "Checking…"; err.textContent = "";
          const r = await api("/api/account/model/verify", {}).catch((x) => ({ ok: false, error: x.message }));
          out.textContent = r.ok ? `It works: ${m.model} is available on your account.` : ""; err.textContent = r.ok ? "" : r.error;
          b.disabled = false;
        }) : null,
        d.model ? btn("Remove", "plain", run(async () => { if (confirm("Remove your model account? The key is deleted.")) await api("/api/account/model/delete", {}); }, "Removed")) : null));
  } else {
    parts.push(note("As an admin, your tasks use this machine's local model and Claude (General). Other people add their own Claude or OpenAI-compatible account here, so their tasks never use yours."));
  }
  parts.push(h("div", { class: "actions" }, btn("Sign out", "quiet", async () => { await api("/api/auth/logout", {}).catch(() => {}); location.href = "/login"; })));
  fill(box, head(box, "Account"), ...parts, out, err);
}

async function fillPeople(box) {
  const users = await api("/api/users");
  const err = errEl();
  const run = (fn, msg) => guard(box, async () => { await fn(); if (msg) say(msg); await fillPeople(box); });
  const name = h("input", { type: "text", placeholder: "username", autocomplete: "off", "aria-label": "New username" });
  const pass = h("input", { type: "password", placeholder: "first password (10+ characters)", autocomplete: "new-password", "aria-label": "First password" });
  const admin = h("input", { type: "checkbox" });
  fill(box, head(box, "People"),
    note("Everyone gets their own chats, tasks, spaces and memory. Only admins can use this machine's folders, accounts and Claude."),
    h("ul", { class: "agents" }, users.map((u) => h("li", {},
      h("div", {}, h("p", { class: "mname" }, u.username, u.is_admin ? chip("Admin") : null, u.two_factor ? chip("2FA", "go") : null,
        u.own_model ? chip("Own model") : null, u.disabled ? chip("Disabled", "stop") : null),
        h("p", { class: "muted small" }, `since ${new Date(u.created_at).toLocaleDateString()}`)),
      h("div", { class: "inline" },
        btn(u.disabled ? "Enable" : "Disable", "plain", run(() => api(`/api/users/${encodeURIComponent(u.username)}/${u.disabled ? "enable" : "disable"}`, {}))),
        btn("Reset password", "plain", run(async () => {
          const p = prompt(`New password for ${u.username} (10+ characters):`);
          if (p) await api(`/api/users/${encodeURIComponent(u.username)}/password`, { password: p });
        }, "Password reset; they are signed out")),
        u.two_factor ? btn("Turn off 2FA", "plain", run(() => api(`/api/users/${encodeURIComponent(u.username)}/2fa-off`, {}), "Two-factor sign-in turned off")) : null)))),
    h("p", { class: "label" }, "Add someone"), h("div", { class: "fields two" }, field("Username", name), field("First password", pass)),
    h("label", { class: "check" }, admin, " Admin (can run this machine's models, accounts and Claude)"),
    h("div", { class: "actions" }, btn("Add", "primary", run(() => api("/api/users", { username: name.value.trim(), password: pass.value, admin: admin.checked }), "Added"))), err);
}

// ---------- Advanced ----------

async function fillAdvanced(box, s, reload) {
  const err = errEl();
  const [a, declined] = await Promise.all([api("/api/audit?n=40"), api("/api/proposals/declined").catch(() => [])]);
  const save = async (patch) => { try { await api("/api/settings", patch); say("Saved"); reload(); } catch (x) { err.textContent = x.message; } };
  const quiet = h("input", { type: "text", value: s.quiet_hours || "", placeholder: "22:00-08:00", "aria-label": "Quiet hours", class: "mono short" });
  const result = h("span", { class: "muted small", role: "status" });
  fill(box, head(box, "Advanced"),
    srow("Proactive ideas", s.proactive ? "On: suggests tasks when idle (never runs them)" : "Off", btn(s.proactive ? "Turn off" : "Turn on", "quiet", () => save({ proactive: !s.proactive }))),
    srow("Quiet hours", "Ideas and agent reports wait in the chat instead of alerting you. Problems still alert. Leave empty for none.",
      inline(quiet, btn("Save", "quiet", () => save({ quiet_hours: quiet.value.trim() })))),
    h("p", { class: "label" }, "What the idea loop is learning from"),
    declined.length ? h("ul", { class: "plainlist" }, declined.map((p) => h("li", {}, h("b", {}, p.title), ` · “${p.feedback}” · ${ago(p.decided_at)}`)))
      : note("No declined ideas with feedback yet. When you decline an idea, say why; the loop reads the last few."),
    h("p", { class: "label" }, "Audit log"),
    inline(btn("Verify chain", "quiet", async () => {
      const v = await api("/api/audit?n=1&verify=true");
      result.textContent = v.verified ? "The chain is intact." : `Broken at entry ${v.broken_at}.`;
    }), result),
    h("div", { class: "audit", tabindex: "0", "aria-label": "Latest audit entries" }, a.entries.map((e) => h("div", { class: "arow" },
      h("span", {}, new Date(e.ts).toLocaleTimeString()), h("span", {}, e.actor), h("span", {}, e.event), h("span", { class: "adata", title: e.data }, e.data)))),
    err);
}

// ---------- Keyboard shortcuts ----------

export const SHORTCUTS = [
  ["Ctrl K", "Command palette"], ["Ctrl Shift O", "New chat"], ["Ctrl ,", "Settings"], ["Ctrl Shift .", "Stop all agents"],
  ["Ctrl 1 – 9", "Switch to a space"], ["/", "Focus the message box"], ["Enter", "Send"], ["Shift Enter", "New line"], ["Esc", "Close the top overlay"]];

function fillShortcuts(box) {
  const mac = /Mac|iPhone|iPad/.test(navigator.platform);
  fill(box, head(box, "Keyboard shortcuts"),
    h("dl", { class: "keys" }, SHORTCUTS.map(([k, what]) => h("div", {}, h("dt", {}, k.split(" ").map((x) => h("kbd", {}, mac && x === "Ctrl" ? "⌘" : x))), h("dd", {}, what)))));
}
