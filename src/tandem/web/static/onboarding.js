// Tandem onboarding. Vanilla JS, no build step. One decision per sign band.

const TOKEN = document.querySelector('meta[name="tandem-token"]').content;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const $ = (s, el = document) => el.querySelector(s);

const STEPS = [
  { n: 1, title: "Your machine", next: "Choose a local model" },
  { n: 2, title: "Local model", next: "Set up Claude" },
  { n: 3, title: "Claude", next: "Choose folders" },
  { n: 4, title: "Folders", next: "Review the config" },
  { n: 5, title: "Review", next: "Write tandem.yaml" },
];

const state = {
  step: 1, reached: 1,
  info: null,                 // detection + recommendations
  baseUrl: "http://127.0.0.1:11434/v1",
  model: null, embedModel: "", embedDim: null,
  probe: null, probing: false, pulling: null,
  claude: "off", daily: 2, perTask: 0.5,
  scopes: [], home: "", configPath: "", saved: false,
};

// ---------- helpers ----------

async function api(path, body) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Tandem-Token": TOKEN },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!r.ok) {
    let msg = r.statusText;
    try { const j = await r.json(); msg = j.detail || j.error || msg; } catch {}
    throw new Error(typeof msg === "string" ? msg : JSON.stringify(msg));
  }
  return r;
}
const json = async (path, body) => (await api(path, body)).json();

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
const say = (msg) => { $("#live").textContent = msg; };
const gb = (x) => (x == null ? "unknown" : `${x} GB`);

// The split-flap: the one motion this world owns. Old text falls away, new text drops in.
function flap(el, text) {
  text = String(text);
  el.dataset.target = text;
  if (el.textContent === text || el.dataset.flipping) return;
  if (reduceMotion.matches) { el.textContent = text; return; }
  el.dataset.flipping = "1";
  const out = el.animate(
    [{ transform: "rotateX(0deg)", opacity: 1 }, { transform: "rotateX(-88deg)", opacity: 0.3 }],
    { duration: 90, easing: "cubic-bezier(0.55, 0, 1, 0.45)" });
  out.onfinish = () => {
    el.textContent = el.dataset.target;
    el.animate(
      [{ transform: "rotateX(88deg)", opacity: 0.3 }, { transform: "rotateX(0deg)", opacity: 1 }],
      { duration: 150, easing: "cubic-bezier(0.23, 1, 0.32, 1)" }).onfinish = () => {
        delete el.dataset.flipping;
        if (el.textContent !== el.dataset.target) flap(el, el.dataset.target);
      };
  };
}
const flapEl = (text, cls = "") => h("span", { class: "flapwrap" }, h("span", { class: `flap ${cls}` }, text));

function statusEl(text, kind = "") {
  const s = h("span", { class: `status ${kind}` });
  s.append(flapEl(text));
  return s;
}
function setStatus(row, text, kind) {
  const s = $(".status", row);
  s.className = `status ${kind || ""}`;
  flap($(".flap", s), text);
}
function boardRow(id, pict, label, value = "Checking…") {
  return h("div", { class: "row", id },
    h("div", { class: "picto" }, icon(pict)),
    h("div", { class: "label" }, label),
    h("div", { class: "value" }, value),
    statusEl("Checking"));
}
function setRow(id, value, status, kind) {
  const row = document.getElementById(id);
  const v = $(".value", row);
  v.replaceChildren(...(Array.isArray(value) ? value : [value]));
  setStatus(row, status, kind);
}

// ---------- navigation ----------

function renderRoute() {
  const ol = $("#route");
  ol.replaceChildren();
  STEPS.forEach((s, i) => {
    const cur = s.n === state.step;
    const done = s.n < state.reached || (state.saved && s.n <= 5);
    const b = h("button", {
      type: "button", class: done && !cur ? "done" : "", "aria-current": cur ? "step" : null,
      disabled: s.n > state.reached || state.saved, onclick: () => go(s.n),
    }, h("span", { class: "n" }, done && !cur ? icon("check") : String(s.n)), s.title);
    ol.append(h("li", {}, b));
    if (i < STEPS.length - 1) ol.append(h("li", { class: "sep", "aria-hidden": "true" }, icon("next")));
  });
}

function go(n) {
  const prev = state.step;
  state.step = n;
  state.reached = Math.max(state.reached, n);
  for (const sec of document.querySelectorAll(".step")) {
    const on = Number(sec.dataset.step) === n;
    sec.hidden = !on;
    sec.classList.remove("enter-fwd", "enter-back");
    if (on && prev !== n) { void sec.offsetWidth; sec.classList.add(n > prev ? "enter-fwd" : "enter-back"); }
  }
  const s = STEPS[n - 1];
  flap($("#gate"), n);
  flap($("#band-title"), s.title);
  $("#back").hidden = n === 1 || state.saved;
  renderRoute();
  ({ 1: enterMachine, 2: enterModel, 3: enterClaude, 4: enterScopes, 5: enterReview })[n]();
  updateNext();
  if (prev !== n) {
    window.scrollTo({ top: 0, behavior: reduceMotion.matches ? "auto" : "smooth" });
    say(`Step ${n} of 5: ${s.title}`);
  }
}

function updateNext() {
  const s = STEPS[state.step - 1];
  const btn = $("#next");
  let label = s.next, ok = true, sub = "";
  if (state.step === 1) { ok = !!state.info; sub = state.info ? "Here is what Tandem found" : "Reading your hardware"; }
  if (state.step === 2) {
    ok = !!(state.probe && !state.probe.error);
    sub = !state.model ? "Pick the model agents will use" : state.probe ? probeSummary(state.probe) : "Test it before you rely on it";
  }
  if (state.step === 3) sub = state.claude === "on" ? "Escalate only on objective failure" : "Local-only: nothing goes to the cloud";
  if (state.step === 4) sub = state.scopes.filter((x) => x.path.trim()).length
    ? `${state.scopes.filter((x) => x.path.trim()).length} folder(s) granted` : "Optional: grant folders now or later";
  if (state.step === 5) {
    sub = state.saved ? `Written to ${state.configPath}` : "Read it, then write it";
    if (state.saved) { label = "Open the dashboard"; }
  }
  btn.disabled = !ok;
  $("#next-label").textContent = label;
  $("#band-sub").textContent = sub;
}

$("#next").addEventListener("click", async () => {
  if (state.step < 5) return go(state.step + 1);
  if (state.saved) { location.href = "/dashboard"; return; }
  await save();
});
$("#back").addEventListener("click", () => go(Math.max(1, state.step - 1)));

// ---------- 1. machine ----------

let detected = false;
async function enterMachine() {
  if (detected) return;
  detected = true;
  const board = $("#machine-board");
  board.replaceChildren(
    boardRow("r-os", "os", "System"), boardRow("r-cpu", "cpu", "Processor"),
    boardRow("r-mem", "mem", "Memory"), boardRow("r-gpu", "gpu", "Graphics"),
    boardRow("r-disk", "disk", "Disk"), boardRow("r-rt", "server", "Model servers"),
    boardRow("r-sbx", "box", "Sandbox"), boardRow("r-key", "key", "Claude key"));

  const hwP = json("/api/onboarding/detect?part=hardware", {}).then((hw) => { showHardware(hw); return hw; });
  const rtP = json("/api/onboarding/detect?part=runtimes", {}).then((r) => { showRuntimes(r.runtimes); return r.runtimes; });
  try {
    const [hw, runtimes] = await Promise.all([hwP, rtP]);
    state.info = await json("/api/onboarding/recommend", { ...hw, runtimes });
    showCapacity(state.info.recommendations);
    const running = runtimes.find((r) => r.running);
    if (running) state.baseUrl = running.base_url;
    updateNext();
  } catch (e) {
    for (const row of board.querySelectorAll(".row"))
      if ($(".flap", row).dataset.target === undefined || $(".flap", row).textContent === "Checking") setStatus(row, "Unknown", "stop");
    detected = false;
    $("#capacity").hidden = false;
    $("#capacity").replaceChildren(h("p", { class: "error", role: "alert" }, `Detection failed: ${e.message}`),
      h("div", { class: "actions" }, h("button", { class: "btn small quiet", type: "button", onclick: enterMachine }, "Try again")));
  }
}

function showHardware(hw) {
  setRow("r-os", [hw.os.name, h("span", { class: "meta" }, `${hw.os.arch}${hw.os.immutable ? " · image-based" : ""}`)], "Found", "go");
  setRow("r-cpu", [hw.cpu.model || "Unknown CPU", h("span", { class: "meta" },
    `${hw.cpu.threads} threads${hw.cpu.avx512 ? " · AVX-512" : hw.cpu.avx2 ? " · AVX2" : ""}`)], "Found", "go");
  setRow("r-mem", [gb(hw.memory.total_gb), h("span", { class: "meta" },
    hw.memory.available_gb != null ? `${hw.memory.available_gb} GB free now` : "")], "Found", "go");
  if (hw.gpus.length) {
    const g = hw.gpus[0];
    setRow("r-gpu", [g.name, h("span", { class: "meta" }, g.unified ? `unified memory · ${gb(g.vram_gb)}`
      : `${gb(g.vram_gb)} VRAM${g.used_gb != null ? ` · ${g.used_gb} GB in use` : ""}`)], "Found", "go");
  } else setRow("r-gpu", ["No supported GPU found", h("span", { class: "meta" }, "models run on the CPU, slower")], "CPU only", "warn");
  setRow("r-disk", [`${gb(hw.disk.free_gb)} free`, h("span", { class: "meta" }, hw.disk.path)],
    hw.disk.free_gb > 20 ? "Enough" : "Low", hw.disk.free_gb > 20 ? "go" : "warn");
  const sbx = hw.tools.podman ? "podman" : hw.tools.docker ? "docker" : null;
  setRow("r-sbx", [hw.tools.git ? "git worktrees" : "git not found", h("span", { class: "meta" },
    sbx ? `shell commands run in ${sbx} with no network` : "no container runtime: shell commands will need approval")],
    hw.tools.git ? "Ready" : "Missing", hw.tools.git ? (sbx ? "go" : "warn") : "stop");
  setRow("r-key", hw.claude.key_present ? [`$${hw.claude.key_env} is set`, h("span", { class: "meta" }, "value never read by the page")]
    : [`$${hw.claude.key_env} not set`, h("span", { class: "meta" }, "optional")],
    hw.claude.key_present ? "Found" : "Optional", hw.claude.key_present ? "go" : "");
}

function showRuntimes(rts) {
  const running = rts.filter((r) => r.running);
  const installed = rts.filter((r) => r.installed && !r.running);
  const names = { ollama: "Ollama", lmstudio: "LM Studio", llamacpp: "llama.cpp", vllm: "vLLM" };
  if (running.length) {
    const r = running[0];
    setRow("r-rt", [`${names[r.name]} running`, h("span", { class: "meta" },
      `${r.models.length} model${r.models.length === 1 ? "" : "s"} installed`)], "Running", "go");
  } else if (installed.length) {
    setRow("r-rt", [`${names[installed[0].name]} installed`, h("span", { class: "meta" }, "not running yet")], "Stopped", "warn");
  } else {
    setRow("r-rt", ["No model server found", h("span", { class: "meta" }, "install Ollama or use any OpenAI-compatible server")], "None", "stop");
  }
}

function showCapacity(rec) {
  const b = rec.budget, p = $("#capacity");
  const fast = Math.max(0, Math.floor(b.fast - 1)), max = Math.max(0, Math.floor(b.max - 1));
  p.hidden = false;
  p.replaceChildren(
    h("dl", { class: "check" },
      h("div", {}, h("dt", {}, b.fast ? "Runs fast, fully on the GPU" : "Runs on the CPU"),
        h("dd", {}, b.fast ? `models up to ~${fast} GB` : `up to ~${max} GB, slowly`)),
      h("div", {}, h("dt", {}, "With CPU offload"), h("dd", {}, `up to ~${max} GB`)),
      h("div", {}, h("dt", {}, "Recommended model"), h("dd", {}, rec.pick || "none fits"))));
}

// ---------- 2. local model ----------

function enterModel() {
  const info = state.info;
  if (!info) return;
  renderRuntimePanel();
  const rec = info.recommendations;
  const rows = modelRows();
  if (!state.model || !rows.some((m) => m.name === state.model))
    state.model = rows.some((m) => m.name === rec.pick) ? rec.pick : rows[0]?.name ?? null;
  if (!state.embedModel) state.embedModel = rec.embed;
  $("#models-lede").textContent = `Sized against ${rec.budget.where}. Models already on this machine are marked Installed. The test runs real prompts and checks the answers, not the model's own opinion of itself.`;
  renderModels();
  renderSelected();
}

function ollama() { return state.info?.runtimes.find((r) => r.name === "ollama"); }

function renderRuntimePanel() {
  const p = $("#runtime-panel"), o = ollama();
  const running = state.info.runtimes.find((r) => r.running);
  p.replaceChildren();
  if (running) return;
  if (o && o.installed) {
    const btn = h("button", { class: "btn small on-ground", type: "button" }, icon("play"), "Start Ollama");
    const err = h("p", { class: "error", role: "alert" });
    btn.addEventListener("click", async () => {
      btn.disabled = true; btn.lastChild.textContent = "Starting…";
      try {
        await json("/api/onboarding/ollama/start", {});
        const r = await json("/api/onboarding/detect?part=runtimes", {});
        state.info = await json("/api/onboarding/recommend", { ...state.info, runtimes: r.runtimes });
        showRuntimes(r.runtimes);
        enterModel();
      } catch (e) { err.textContent = e.message; btn.disabled = false; btn.lastChild.textContent = "Start Ollama"; }
    });
    p.append(h("div", { class: "panel" }, h("b", {}, "Ollama is installed but not running."),
      h("p", { class: "lede", style: "margin:6px 0 0" }, "Start it here, or run ollama serve in a terminal."),
      h("div", { class: "actions" }, btn), err));
  } else {
    p.append(h("div", { class: "panel" }, h("b", {}, "No local model server is running."),
      h("p", { class: "lede", style: "margin:6px 0 0" }, "Install Ollama from ollama.com and reload this page, or point Tandem at another OpenAI-compatible server below.")));
  }
}

function modelRows() {
  // A non-Ollama server can only serve what it already has; the catalog is for Ollama downloads.
  const running = state.info.runtimes.find((r) => r.running);
  const chat = state.info.recommendations.chat;
  if (running && running.name !== "ollama" && state.baseUrl === running.base_url) return chat.filter((m) => m.installed);
  return chat;
}

function renderModels() {
  const rows = modelRows();
  const board = $("#model-board");
  const fitText = { fast: "Runs fast on GPU", offload: "Fits with offload, slower", cpu: "CPU only, slow", too_big: "Too big for this machine", unknown: "Size unknown" };
  board.replaceChildren(...rows.map((m) => {
    const id = `m-${m.name.replace(/[^\w]/g, "-")}`;
    const input = h("input", { type: "radio", name: "model", id, value: m.name, checked: m.name === state.model,
      disabled: m.fit === "too_big" && !m.installed });
    input.addEventListener("change", () => { state.model = m.name; state.probe = state.info ? (lastProbe[m.name] || null) : null; renderSelected(); updateNext(); });
    return h("label", { class: `row ${m.fit}`, for: id },
      input,
      h("span", {}, h("span", { class: "name" }, m.name),
        m.name === state.info.recommendations.pick ? h("span", { class: "tag" }, "Recommended") : null,
        m.installed ? h("span", { class: "tag inst" }, "Installed") : null,
        h("span", { class: "why" }, [m.params, m.note].filter(Boolean).join(" · "))),
      h("span", { class: "fit size" }, m.size_gb ? `${m.size_gb} GB` : ""),
      h("span", { class: `fit ${m.fit}` }, fitText[m.fit]));
  }));
}

const lastProbe = {};

function selectedRow() { return state.info.recommendations.chat.find((m) => m.name === state.model); }

function renderSelected() {
  const p = $("#selected-panel");
  const m = selectedRow() || { name: state.model, installed: true, size_gb: null };
  if (!state.model) { p.hidden = true; return; }
  p.hidden = false;
  const o = ollama();
  const usingOllama = state.baseUrl.includes(":11434");
  const canPull = usingOllama && o && o.running && !m.installed;
  const err = h("p", { class: "error", role: "alert" });
  const bar = h("div", { class: "progress", hidden: !state.pulling }, h("i"));
  const pullBtn = canPull ? h("button", { class: "btn small on-ground", type: "button", disabled: !!state.pulling },
    icon("down"), m.size_gb ? `Download ${m.size_gb} GB` : "Download") : null;
  const testBtn = h("button", { class: "btn small" + (canPull ? " quiet" : " on-ground"), type: "button",
    disabled: state.probing || canPull }, icon("play"), state.probing ? "Testing…" : state.probe ? "Test again" : "Test this model");
  pullBtn?.addEventListener("click", () => pull(m, pullBtn, bar, err));
  testBtn.addEventListener("click", () => runProbe(err));

  const embedInstalled = state.info.recommendations.embed_installed;
  const embedBtn = usingOllama && o?.running && !embedInstalled
    ? h("button", { class: "btn small quiet", type: "button" }, icon("down"), `Add ${state.embedModel}`) : null;
  embedBtn?.addEventListener("click", () => pull({ name: state.embedModel, size_gb: 0.3, embed: true }, embedBtn, bar, err));

  p.replaceChildren(...[
    h("b", {}, state.model),
    h("span", { class: "fit", style: "margin-left:10px" }, state.baseUrl),
    h("div", { class: "actions" }, pullBtn, testBtn, embedBtn), bar, err,
    state.probe ? probeGrid(state.probe) : null,
    h("p", { class: "lede", style: "margin:16px 0 0" }, embedInstalled
      ? `Memory search will use ${state.embedModel} for meaning-based recall.`
      : `Optional: ${state.embedModel} adds meaning-based memory search. Without it, search is keyword-only.`),
  ].filter(Boolean));
}

async function pull(m, btn, bar, err) {
  state.pulling = m.name; btn.disabled = true; bar.hidden = false; err.textContent = "";
  const fill = $("i", bar);
  try {
    const r = await api("/api/onboarding/ollama/pull", { model: m.name });
    const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, i); buf = buf.slice(i + 1);
        if (!line.trim()) continue;
        const ev = JSON.parse(line);
        if (ev.error) throw new Error(ev.error);
        if (ev.total) {
          const pct = Math.round((ev.completed || 0) / ev.total * 100);
          fill.style.transform = `scaleX(${pct / 100})`;
          btn.lastChild.textContent = `${pct}% of ${(ev.total / 1e9).toFixed(1)} GB`;
        } else if (ev.status) btn.lastChild.textContent = ev.status.replace(/^pulling [0-9a-f]+$/, "Downloading");
      }
    }
    const rt = await json("/api/onboarding/detect?part=runtimes", {});
    state.info = await json("/api/onboarding/recommend", { ...state.info, runtimes: rt.runtimes });
    say(`${m.name} downloaded`);
  } catch (e) { err.textContent = `Download failed: ${e.message}`; }
  state.pulling = null;
  renderModels(); renderSelected();
}

async function runProbe(err) {
  state.probing = true; renderSelected(); updateNext();
  try {
    const embed = state.info.recommendations.embed_installed ? state.embedModel : "";
    const res = await json("/api/onboarding/probe", { base_url: state.baseUrl, model: state.model, embed_model: embed });
    state.probe = res; lastProbe[state.model] = res;
    if (res.embed_dim) state.embedDim = res.embed_dim;
    say(probeSummary(res));
  } catch (e) { state.probe = null; state.probing = false; renderSelected(); $("#selected-panel .error").textContent = e.message; updateNext(); return; }
  state.probing = false; renderSelected(); updateNext();
}

function probeSummary(p) {
  if (p.error) return `Test failed: ${p.error}`;
  if (p.ok) return `Ready: ${p.tok_s ?? "?"} tokens/s, valid JSON and tool calls`;
  if (p.chat_only) return "Chat only: tool calls failed, so Claude takes tool tasks";
  return "Partly ready: some JSON answers were invalid";
}

function probeGrid(p) {
  if (p.error) return h("p", { class: "error" }, `The model did not answer: ${p.error}`);
  const verdict = p.ok ? ["Ready", "go"] : p.chat_only ? ["Chat only", "stop"] : ["Partly ready", "warn"];
  return h("dl", { class: "check" },
    h("div", {}, h("dt", {}, "Speed"), h("dd", {}, p.tok_s != null ? `${p.tok_s} tok/s` : "n/a")),
    h("div", {}, h("dt", {}, "First answer"), h("dd", {}, p.latency_ms != null ? `${(p.latency_ms / 1000).toFixed(1)} s` : "n/a")),
    h("div", {}, h("dt", {}, "Valid JSON"), h("dd", {}, `${p.json_ok} of ${p.json_total}`)),
    h("div", {}, h("dt", {}, "Tool call"), h("dd", {}, p.tools_ok ? "Passed" : "Failed")),
    h("div", {}, h("dt", {}, "Verdict"), h("dd", {}, statusEl(verdict[0], verdict[1]))));
}

$("#c-use").addEventListener("click", () => {
  const url = $("#c-url").value.trim(), model = $("#c-model").value.trim();
  if (!url || !model) return;
  state.baseUrl = url; state.model = model; state.probe = null;
  if (!state.info.recommendations.chat.some((m) => m.name === model))
    state.info.recommendations.chat.unshift({ name: model, installed: true, fit: "unknown", size_gb: null, note: url });
  renderModels(); renderSelected(); updateNext();
});

// ---------- 3. claude ----------

let claudeInit = false;
function enterClaude() {
  const c = state.info.claude;
  if (!claudeInit) {
    claudeInit = true;
    if (c.key_present) state.claude = "on";
    $(`input[name="claude"][value="${state.claude}"]`).checked = true;
    $("#daily").value = state.daily; $("#pertask").value = state.perTask;
    document.querySelectorAll('input[name="claude"]').forEach((r) => r.addEventListener("change", () => {
      state.claude = r.value; $("#caps").hidden = state.claude !== "on"; updateNext();
    }));
    $("#daily").addEventListener("input", (e) => { state.daily = Number(e.target.value); });
    $("#pertask").addEventListener("input", (e) => { state.perTask = Number(e.target.value); });
  }
  $("#caps").hidden = state.claude !== "on";
  $("#claude-board").replaceChildren(h("div", { class: "row" },
    h("div", { class: "picto" }, icon("stairs")),
    h("div", { class: "label" }, "API key"),
    h("div", { class: "value" }, c.key_present ? `Found in $${c.key_env}` : `$${c.key_env} is not set`),
    statusEl(c.key_present ? "Found" : "Not set", c.key_present ? "go" : "")));
  const help = $("#key-help");
  help.hidden = c.key_present;
  if (!c.key_present) {
    const line = h("span", { id: "export-line" }, `export ${c.key_env}=sk-ant-…`);
    help.replaceChildren(
      h("p", { class: "lede", style: "margin:0 0 12px" }, "Tandem reads the key from the environment and never writes it to disk. Add it to your shell profile, restart tandem up, then check again."),
      h("div", { class: "codeline" }, line, h("button", { class: "btn small quiet", type: "button", "data-copy": "export-line" }, "Copy")),
      h("div", { class: "actions" }, h("button", { class: "btn small quiet", type: "button", onclick: async () => {
        const hw = await json("/api/onboarding/detect?part=hardware", {});
        state.info.claude = hw.claude; enterClaude(); say(hw.claude.key_present ? "Key found" : "Key still not set");
      } }, "Check again")));
  }
}

// ---------- 4. folders ----------

function enterScopes() {
  if (!state.scopes.length) state.scopes.push({ path: "", level: "L1" });
  renderScopes();
}
function renderScopes() {
  const wrap = $("#scopes");
  wrap.replaceChildren(...state.scopes.map((s, i) => {
    const input = h("input", { type: "text", value: s.path, placeholder: `${state.home || "~"}/projects/my-repo`,
      "aria-label": `Folder ${i + 1}`, spellcheck: "false", autocomplete: "off" });
    input.addEventListener("input", () => { s.path = input.value; updateNext(); });
    const seg = h("div", { class: "segmented", role: "radiogroup", "aria-label": `Autonomy for folder ${i + 1}` },
      ...[["L0", "L0 · Suggest"], ["L1", "L1 · Sandbox"]].map(([v, t]) => {
        const r = h("input", { type: "radio", name: `lvl-${i}`, value: v, checked: s.level === v });
        r.addEventListener("change", () => { s.level = v; });
        return h("label", {}, r, h("span", {}, t));
      }));
    const rm = h("button", { class: "btn small quiet", type: "button", "aria-label": `Remove folder ${i + 1}` }, "Remove");
    rm.addEventListener("click", () => { state.scopes.splice(i, 1); renderScopes(); updateNext(); });
    return h("div", { class: "scope-row" }, input, seg, rm);
  }));
}
$("#add-scope").addEventListener("click", () => {
  state.scopes.push({ path: "", level: "L1" }); renderScopes();
  $("#scopes .scope-row:last-child input").focus();
});

// ---------- 5. review ----------

function payload() {
  return {
    local: { base_url: state.baseUrl, model: state.model,
             embed_model: state.info.recommendations.embed_installed ? state.embedModel : "",
             embed_dim: state.embedDim || state.info.recommendations.embed_dim },
    claude_enabled: state.claude === "on",
    daily_usd: Number(state.daily) || 0, per_task_usd: Number(state.perTask) || 0,
    scopes: state.scopes.filter((s) => s.path.trim()).map((s) => ({ path: s.path.trim(), level: s.level })),
  };
}

async function enterReview() {
  $("#save-error").textContent = "";
  $("#yaml").textContent = "";
  try {
    const r = await json("/api/onboarding/preview", payload());
    $("#yaml").textContent = r.yaml;
    state.configPath = r.path;
    $("#next").disabled = false;
  } catch (e) {
    $("#save-error").textContent = e.message;
    $("#next").disabled = true;
  }
}

async function save() {
  const btn = $("#next");
  btn.disabled = true;
  try {
    const r = await json("/api/onboarding/save", payload());
    state.saved = true; state.configPath = r.saved;
    flap($("#band-title"), "You're set");
    $("#done").hidden = false;
    const scope = payload().scopes[0];
    $("#try-cmd").textContent = `tandem run "Summarize the README" --scope ${scope ? scope.path : "."}`;
    $("#review-lede").textContent = "Written. Agents use these settings from now on; edit the file any time.";
    say("Configuration written");
  } catch (e) { $("#save-error").textContent = e.message; }
  renderRoute(); updateNext(); $("#back").hidden = true;
}

// copy buttons
document.addEventListener("click", async (e) => {
  const b = e.target.closest("[data-copy]");
  if (!b) return;
  try {
    await navigator.clipboard.writeText(document.getElementById(b.dataset.copy).textContent);
    b.textContent = "Copied";
    setTimeout(() => { b.textContent = "Copy"; }, 1400);
  } catch { b.textContent = "Select and copy"; }
});

// ---------- boot ----------

(async () => {
  try {
    const s = await json("/api/onboarding/state");
    state.home = s.home; state.configPath = s.config_path;
    if (s.configured) {
      state.model = s.local.model; state.baseUrl = s.local.base_url;
      state.claude = s.claude_enabled ? "on" : "off";
      state.daily = s.budget.daily_usd; state.perTask = s.budget.per_task_usd;
      state.scopes = s.scopes.map((x) => ({ path: x.path, level: x.level }));
      if (s.local.embed_model) state.embedModel = s.local.embed_model;
      state.probe = s.probes[s.local.model] || null;
    }
  } catch {}
  go(1);
})();
