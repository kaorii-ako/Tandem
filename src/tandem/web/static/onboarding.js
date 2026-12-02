// Tandem onboarding. Vanilla JS, no build step. One decision per sign band.

const TOKEN = document.querySelector('meta[name="tandem-token"]').content;
const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
const $ = (s, el = document) => el.querySelector(s);

const STEPS = [
  { n: 1, title: "Your machine", next: "Choose a local model" },
  { n: 2, title: "Local model", next: "Set up Claude" },
  { n: 3, title: "Claude", next: "Choose folders" },
  { n: 4, title: "Folders and agent", next: "Connect services" },
  { n: 5, title: "Integrations", next: "Review the config" },
  { n: 6, title: "Review", next: "Write tandem.yaml" },
];

const state = {
  step: 1, reached: 1,
  info: null,                 // detection + recommendations
  baseUrl: "http://127.0.0.1:11434/v1",
  model: null, embedModel: "", embedDim: null,
  probe: null, probing: false, busy: false, source: null, embedBase: "",
  claude: "off", daily: 2, perTask: 0.5, cauth: "account", cverified: null,
  gcp: { project: "", workspace: "", region: "global" }, harness: "builtin",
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

// Step titles and status words change in place (no animation): calm, and the same under reduced motion.
function flap(el, text) {
  el.dataset.target = String(text);
  el.textContent = String(text);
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
    const done = s.n < state.reached || (state.saved && s.n <= 6);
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
  $("#gate").textContent = `Step ${n} of 6`;
  flap($("#band-title"), s.title);
  $("#back").hidden = n === 1 || state.saved;
  renderRoute();
  ({ 1: enterMachine, 2: enterModel, 3: enterClaude, 4: enterScopes, 5: enterIntegrations, 6: enterReview })[n]();
  updateNext();
  if (prev !== n) {
    window.scrollTo({ top: 0, behavior: reduceMotion.matches ? "auto" : "smooth" });
    say(`Step ${n} of 6: ${s.title}`);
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
  if (state.step === 6) {
    sub = state.saved ? `Written to ${state.configPath}` : "Read it, then write it";
    if (state.saved) { label = "Open Tandem"; }
  }
  btn.disabled = !ok;
  $("#next-label").textContent = label;
  $("#band-sub").textContent = sub;
}

$("#next").addEventListener("click", async () => {
  if (state.step < 6) return go(state.step + 1);
  if (state.saved) { location.href = "/app"; return; }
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
  if (running.length) {
    const n = running.reduce((a, r) => a + r.models.length, 0);
    setRow("r-rt", [running.map((r) => r.label).join(", ") + " running", h("span", { class: "meta" },
      `${n} model${n === 1 ? "" : "s"} available`)], "Running", "go");
  } else if (installed.length) {
    setRow("r-rt", [`${installed.map((r) => r.label).join(", ")} installed`, h("span", { class: "meta" }, "not running yet; Tandem can also run llama.cpp for you")], "Stopped", "warn");
  } else {
    setRow("r-rt", ["No model server running", h("span", { class: "meta" }, "Tandem can install and run llama.cpp for you")], "Next step", "warn");
  }
}

function showCapacity(rec) {
  const b = rec.budget, p = $("#capacity");
  const fast = Math.max(0, Math.floor(b.fast - 1)), max = Math.max(0, Math.floor(b.max - 1));
  p.hidden = false;
  p.replaceChildren(
    h("dl", { class: "check" },
      h("div", {}, h("dt", {}, b.fast ? "Fully on the GPU" : "On the CPU"),
        h("dd", {}, b.fast ? `models up to ~${fast} GB` : `up to ~${max} GB, slowly`)),
      h("div", {}, h("dt", {}, "MoE models, experts in RAM"), h("dd", {}, b.fast ? `up to ~${max} GB` : "n/a")),
      h("div", {}, h("dt", {}, "Recommended model"), h("dd", {}, rec.pick || "none fits"))));
}

// ---------- jobs ----------

async function waitJob(job, onTick) {
  for (;;) {
    const j = await json(`/api/jobs/${job.id}`);
    onTick?.(j);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new Error(j.error || j.message || "failed");
    await new Promise((r) => setTimeout(r, 500));
  }
}
function tickInto(bar, label, verb) {
  return (j) => {
    if (j.total) {
      bar.hidden = false;
      $("i", bar).style.transform = `scaleX(${Math.min(1, j.done / j.total)})`;
      label.textContent = `${verb} ${Math.round(j.done / j.total * 100)}% of ${(j.total / 1e9).toFixed(1)} GB`;
    } else if (j.message) label.textContent = j.message.slice(0, 80);
  };
}

// ---------- 2. local model ----------

const lastProbe = {};
let llama = null;  // /api/llama/status

function runtime(name) { return state.info?.runtimes.find((r) => r.name === name); }

async function enterModel() {
  if (!state.info) return;
  llama = await json("/api/llama/status").catch(() => null);
  if (!state.source) {
    const running = state.info.runtimes.find((r) => r.running && r.models.length);
    state.source = running ? running.name : "managed";
  }
  renderSources();
  pickDefaultModel();
  renderModels();
  renderSelected();
}

function renderSources() {
  const opts = [];
  const managedNote = llama?.installed ? "Installed. Tandem starts and stops it with the daemon."
    : `Tandem downloads it for you: ${llama?.build?.why || "prebuilt for your hardware"}.`;
  opts.push({ v: "managed", t: "Tandem's llama.cpp", d: managedNote, rec: !state.info.runtimes.some((r) => r.running && r.models.length) });
  for (const r of state.info.runtimes.filter((x) => x.running))
    opts.push({ v: r.name, t: `${r.label}`, d: `Running at ${r.base_url} · ${r.models.length} model${r.models.length === 1 ? "" : "s"}` });
  const o = runtime("ollama");
  if (o && o.installed && !o.running) opts.push({ v: "ollama-start", t: "Ollama", d: "Installed but not running. Selecting it starts it." });
  opts.push({ v: "custom", t: "Another server", d: "Any OpenAI-compatible URL (vLLM, SGLang, LocalAI, Jan, KoboldCpp…)" });
  const wrap = $("#sources");
  wrap.replaceChildren(...opts.map((o) => {
    const r = h("input", { type: "radio", name: "source", value: o.v, checked: state.source === o.v });
    r.addEventListener("change", () => chooseSource(o.v));
    return h("label", {}, r, h("b", {}, o.t, o.rec ? h("span", { class: "tag" }, "Recommended") : null), h("span", {}, o.d));
  }));
  $("#custom-fields").hidden = state.source !== "custom";
}

async function chooseSource(v) {
  if (v === "ollama-start") {
    try {
      say("Starting Ollama");
      await json("/api/onboarding/ollama/start", {});
      const r = await json("/api/onboarding/detect?part=runtimes", {});
      state.info = await json("/api/onboarding/recommend", { ...state.info, runtimes: r.runtimes });
      showRuntimes(r.runtimes);
      v = "ollama";
    } catch (e) { say(`Ollama did not start: ${e.message}`); v = "managed"; }
  }
  state.source = v; state.probe = null; state.model = null;
  renderSources(); pickDefaultModel(); renderModels(); renderSelected(); updateNext();
}

function modelRows() {
  const chat = state.info.recommendations.chat;
  if (state.source === "managed" || state.source === "ollama") return chat.filter((m) => m.repo || (m.server === state.source));
  if (state.source === "custom") return chat.filter((m) => m.custom);
  const rt = runtime(state.source);
  const names = new Set((rt?.models || []).map((m) => m.name));
  return chat.filter((m) => names.has(m.name) || names.has(m.ollama_name));
}

function pickDefaultModel() {
  const rows = modelRows(), rec = state.info.recommendations;
  if (state.model && rows.some((m) => m.name === state.model)) return;
  const inst = rows.filter((m) => installedHere(m));
  state.model = rows.some((m) => m.name === rec.pick) ? rec.pick : (inst[0] || rows[0])?.name ?? null;
}

function installedHere(m) {
  if (state.source === "managed") return (llama?.models || []).some((f) => f.file === m.file);
  if (state.source === "ollama") return (runtime("ollama")?.models || []).some((x) => x.name === m.ollama_name || x.name === m.name);
  return true;
}

function serveName(m) { return state.source === "ollama" && m.ollama_name ? m.ollama_name : m.name; }
function baseFor() {
  if (state.source === "managed") return "http://127.0.0.1:8080/v1";
  if (state.source === "custom") return state.baseUrl;
  return runtime(state.source)?.base_url || state.baseUrl;
}

const FIT = { fast: "Fast: all on GPU", moe: "Good: experts in RAM", offload: "Slow: split GPU/CPU", cpu: "CPU only, slow",
              too_big: "Too big for this machine", unknown: "Size unknown" };

function renderModels() {
  const rows = modelRows(), rec = state.info.recommendations;
  $("#models-lede").textContent = state.source === "managed" || state.source === "ollama"
    ? `Quantized open models, sized against ${rec.budget.where}. Mixture-of-experts models keep their experts in system RAM and still run quickly. The test runs real prompts and checks the answers.`
    : "Models this server already has. The test runs real prompts and checks the answers.";
  const board = $("#model-board");
  if (!rows.length) { board.replaceChildren(h("p", { class: "empty" }, "This server reports no models. Load one in it, then reload this page.")); return; }
  board.replaceChildren(...rows.map((m) => {
    const id = `m-${m.name.replace(/[^\w]/g, "-")}`;
    const input = h("input", { type: "radio", name: "model", id, value: m.name, checked: m.name === state.model,
      disabled: m.fit === "too_big" && !installedHere(m) });
    input.addEventListener("change", () => { state.model = m.name; state.probe = lastProbe[m.name] || null; renderSelected(); updateNext(); });
    return h("label", { class: `row ${m.fit}`, for: id },
      input,
      h("span", {}, h("span", { class: "name" }, m.name),
        m.name === rec.pick ? h("span", { class: "tag" }, "Recommended") : null,
        installedHere(m) && m.repo ? h("span", { class: "tag inst" }, "Downloaded") : null,
        h("span", { class: "why" }, [m.params, m.quant, m.note].filter(Boolean).join(" · "))),
      h("span", { class: "fit size" }, m.size_gb ? `${m.size_gb} GB` : ""),
      h("span", { class: `fit ${m.fit}` }, FIT[m.fit] || ""));
  }));
}

function selectedRow() { return state.info.recommendations.chat.find((m) => m.name === state.model); }

function renderSelected() {
  const p = $("#selected-panel");
  const m = selectedRow();
  if (!m) { p.hidden = true; return; }
  p.hidden = false;
  const err = h("p", { class: "error", role: "alert" });
  const bar = h("div", { class: "progress", hidden: true }, h("i"));
  const label = h("span", {});
  const actions = [];
  const busy = state.busy;
  const installed = installedHere(m);
  if (state.source === "managed" && !llama?.installed) {
    actions.push(h("button", { class: "btn small on-ground", type: "button", disabled: busy, onclick: () => installLlama(bar, label, err) },
      icon("down"), "Install llama.cpp"));
  } else if (!installed && (state.source === "managed" || state.source === "ollama")) {
    actions.push(h("button", { class: "btn small on-ground", type: "button", disabled: busy, onclick: () => downloadModel(m, bar, label, err) },
      icon("down"), `Download ${m.size_gb} GB`));
  } else {
    actions.push(h("button", { class: "btn small on-ground", type: "button", disabled: busy, onclick: () => startAndTest(m, bar, label, err) },
      icon("play"), state.probe ? "Test again" : state.source === "managed" ? "Start and test" : "Test this model"));
  }
  p.replaceChildren(...[
    h("b", {}, m.name),
    h("span", { class: "fit", style: "margin-left:10px" }, state.source === "managed" ? "runs in Tandem's llama.cpp" : baseFor()),
    m.fit === "moe" ? h("p", { class: "note" }, "Attention layers go on the GPU, expert weights stay in system RAM. llama.cpp places them automatically.") : null,
    h("div", { class: "actions" }, ...actions, label), bar, err,
    state.probe ? probeGrid(state.probe) : null,
  ].filter(Boolean));
}

async function installLlama(bar, label, err) {
  state.busy = true; renderSelected();
  try {
    const job = await json("/api/llama/install", {});
    const r = await waitJob(job, tickInto(bar, label, "Downloading llama.cpp"));
    say(r.gpu_visible ? "llama.cpp installed; GPU detected" : "llama.cpp installed; running on CPU");
  } catch (e) { err.textContent = `Install failed: ${e.message}`; }
  llama = await json("/api/llama/status").catch(() => llama);
  state.busy = false; renderSources(); renderModels(); renderSelected();
}

async function downloadModel(m, bar, label, err) {
  state.busy = true; renderSelected();
  const p = $("#selected-panel");
  try {
    if (state.source === "ollama") {
      await pullOllama(m.ollama_name, $(".progress", p), $(".actions span:last-child", p));
    } else {
      const job = await json("/api/llama/download", { name: m.name });
      await waitJob(job, tickInto($(".progress", p), $(".actions span:last-child", p), "Downloading"));
    }
    say(`${m.name} downloaded and verified`);
  } catch (e) { state.busy = false; renderSelected(); $("#selected-panel .error").textContent = `Download failed: ${e.message}`; return; }
  await refreshInstalled();
  state.busy = false; renderModels(); renderSelected();
}

async function pullOllama(name, bar, label) {
  const r = await api("/api/onboarding/ollama/pull", { model: name });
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
      if (ev.total) tickInto(bar, label, "Downloading")({ done: ev.completed || 0, total: ev.total });
    }
  }
}

async function refreshInstalled() {
  llama = await json("/api/llama/status").catch(() => llama);
  const rt = await json("/api/onboarding/detect?part=runtimes", {});
  state.info = await json("/api/onboarding/recommend", { ...state.info, runtimes: rt.runtimes });
}

async function startAndTest(m, bar, label, err) {
  state.busy = true; state.probing = true; renderSelected(); updateNext();
  const p = $("#selected-panel");
  bar = $(".progress", p); label = $(".actions span:last-child", p);
  try {
    let base = baseFor(), embedBase = "", embedModel = "", embedDim = null;
    if (state.source === "managed") {
      const emb = state.info.recommendations.embed_entry;
      if (!(llama?.models || []).some((f) => f.file === emb.file)) {
        const dj = await json("/api/llama/download", { name: emb.name });
        await waitJob(dj, tickInto(bar, label, "Downloading the memory model"));
      }
      const job = await json("/api/llama/start", { name: m.name, embed: emb.name });
      const r = await waitJob(job, (j) => { label.textContent = j.message || "Starting llama.cpp"; });
      base = r.base_url; embedBase = r.embed_base_url; embedModel = r.embed_model; embedDim = r.embed_dim;
    } else if (state.info.recommendations.embed_served) {
      embedModel = state.info.recommendations.embed_served;
    }
    label.textContent = "Testing with real prompts…";
    const res = await json("/api/onboarding/probe", { base_url: base, model: serveName(m), embed_model: embedBase ? "" : embedModel });
    Object.assign(state, { baseUrl: base, embedBase, embedModel, embedDim: embedDim || res.embed_dim || null });
    state.probe = res; lastProbe[m.name] = res;
    say(probeSummary(res));
  } catch (e) { state.probe = null; err = $("#selected-panel .error"); state.busy = false; state.probing = false; renderSelected(); $("#selected-panel .error").textContent = e.message; updateNext(); return; }
  state.busy = false; state.probing = false; renderSelected(); updateNext();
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
  const chat = state.info.recommendations.chat;
  if (!chat.some((m) => m.name === model)) chat.unshift({ name: model, custom: true, fit: "unknown", size_gb: null, note: url });
  renderModels(); renderSelected(); updateNext();
});

// ---------- 3. claude ----------

const METHODS = [
  { v: "account", t: "Sign in with your Anthropic account", d: "Opens your browser. Continue with Google works there. Tandem never sees your password." },
  { v: "google_cloud", t: "Google Cloud", d: "Claude on Google Cloud (Anthropic managed). Sign in with Google; billed to your Cloud project." },
  { v: "vertex", t: "Vertex AI", d: "Claude on Google's Vertex AI. Sign in with Google; billed to your Cloud project." },
  { v: "api_key", t: "API key", d: "A key in an environment variable. Never written to disk by Tandem." },
];

let claudeInit = false, claudeStatus = null;
async function enterClaude() {
  if (!claudeInit) {
    claudeInit = true;
    $(`input[name="claude"][value="${state.claude}"]`).checked = true;
    $("#daily").value = state.daily; $("#pertask").value = state.perTask;
    document.querySelectorAll('input[name="claude"]').forEach((r) => r.addEventListener("change", () => {
      state.claude = r.value; $("#claude-setup").hidden = state.claude !== "on"; updateNext();
    }));
    $("#daily").addEventListener("input", (e) => { state.daily = Number(e.target.value); });
    $("#pertask").addEventListener("input", (e) => { state.perTask = Number(e.target.value); });
  }
  $("#claude-setup").hidden = state.claude !== "on";
  claudeStatus = await json("/api/claude/status").catch(() => null);
  renderMethods();
}

function renderMethods() {
  $("#claude-methods").replaceChildren(...METHODS.map((m) => {
    const r = h("input", { type: "radio", name: "cmethod", value: m.v, checked: state.cauth === m.v });
    r.addEventListener("change", () => { state.cauth = m.v; state.cverified = null; renderMethods(); updateNext(); });
    return h("label", {}, r, h("b", {}, m.t, m.v === "account" ? h("span", { class: "tag" }, "Easiest") : null), h("span", {}, m.d));
  }));
  renderClaudeDetail();
}

function renderClaudeDetail() {
  const d = $("#claude-detail"), s = claudeStatus || {};
  const err = h("p", { class: "error", role: "alert" });
  const out = h("p", { class: "note" });
  const verify = h("button", { class: "btn small quiet", type: "button", onclick: () => verifyClaude(out, err) }, "Check it works");
  const kids = [];
  if (state.cauth === "account") {
    const signed = s.account?.signed_in;
    kids.push(h("p", { class: "note", style: "margin-top:0" }, signed ? `Signed in (profile ${s.account.profile}).`
      : "Uses Anthropic's official CLI (ant). Tandem installs it if needed, then your browser opens."));
    kids.push(h("div", { class: "actions" },
      h("button", { class: "btn small on-ground", type: "button", onclick: () => signIn("account", out, err) }, signed ? "Sign in again" : "Sign in with browser"), verify));
  } else if (state.cauth === "google_cloud" || state.cauth === "vertex") {
    const proj = h("input", { type: "text", value: state.gcp.project, placeholder: "my-gcp-project", spellcheck: "false", "aria-label": "Google Cloud project" });
    proj.addEventListener("input", () => { state.gcp.project = proj.value.trim(); });
    const second = state.cauth === "google_cloud"
      ? h("input", { type: "text", value: state.gcp.workspace, placeholder: "wrkspc_…", spellcheck: "false", "aria-label": "Claude workspace id" })
      : h("input", { type: "text", value: state.gcp.region, placeholder: "global", spellcheck: "false", "aria-label": "Vertex region" });
    second.addEventListener("input", () => { if (state.cauth === "google_cloud") state.gcp.workspace = second.value.trim(); else state.gcp.region = second.value.trim(); });
    kids.push(h("div", { class: "fields" },
      h("div", { class: "field" }, h("label", {}, "Google Cloud project"), proj),
      h("div", { class: "field" }, h("label", {}, state.cauth === "google_cloud" ? "Claude workspace id" : "Region"), second)));
    kids.push(h("p", { class: "note" }, s.google?.gcloud ? (s.google.signed_in ? "Google sign-in found." : "Sign in with Google through the Google Cloud CLI.")
      : "Needs the Google Cloud CLI (gcloud): cloud.google.com/sdk. Install it, then sign in here."));
    kids.push(h("div", { class: "actions" },
      h("button", { class: "btn small on-ground", type: "button", disabled: !s.google?.gcloud, onclick: () => signIn("google", out, err) }, "Sign in with Google"), verify));
  } else {
    const env = s.api_key?.env || "ANTHROPIC_API_KEY";
    kids.push(h("p", { class: "note", style: "margin-top:0" }, s.api_key?.present ? `$${env} is set.` : `$${env} is not set. Add it to your shell profile and restart tandem up:`));
    if (!s.api_key?.present) kids.push(h("div", { class: "codeline" }, h("span", { id: "export-line" }, `export ${env}=sk-ant-…`),
      h("button", { class: "btn small quiet", type: "button", "data-copy": "export-line" }, "Copy")));
    kids.push(h("div", { class: "actions" }, verify));
  }
  if (state.cverified) kids.push(h("p", { class: "note" }, statusEl(state.cverified.ok ? "Connected" : "Not working", state.cverified.ok ? "go" : "stop")));
  d.replaceChildren(...kids, out, err);
}

function claudePayload() {
  return { enabled: state.claude === "on", auth: state.cauth, gcp_project: state.gcp.project,
           gcp_workspace_id: state.gcp.workspace, gcp_region: state.gcp.region || "global" };
}

async function signIn(kind, out, err) {
  err.textContent = ""; out.textContent = "Waiting for you to finish signing in in your browser…";
  try {
    const job = await json("/api/claude/login", { kind });
    const r = await waitJob(job, (j) => { if (j.result?.url) { out.replaceChildren("If no browser opened, ", h("a", { href: j.result.url, target: "_blank", rel: "noopener" }, "open the sign-in page"), "."); } });
    out.textContent = "Signed in.";
    claudeStatus = await json("/api/claude/status").catch(() => claudeStatus);
    await verifyClaude(out, err);
  } catch (e) { err.textContent = e.message; out.textContent = ""; }
}

async function verifyClaude(out, err) {
  err.textContent = ""; out.textContent = "Checking…";
  const r = await json("/api/claude/verify", claudePayload()).catch((e) => ({ ok: false, error: e.message }));
  state.cverified = r;
  say(r.ok ? "Claude is reachable" : "Claude is not reachable yet");
  renderClaudeDetail();
  if (!r.ok) $("#claude-detail .error").textContent = r.error;
}

// ---------- 4. folders and agent ----------

let harnessInfo = null;
async function enterScopes() {
  if (!state.scopes.length) state.scopes.push({ path: "", level: "L1" });
  renderScopes();
  harnessInfo = await json("/api/harness").catch(() => null);
  renderHarnesses();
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

const HARNESS = { builtin: "Tandem's built-in agent", pi: "pi", opencode: "OpenCode" };
function renderHarnesses() {
  const hi = harnessInfo || { builtin: { installed: true, note: "" } };
  $("#harnesses").replaceChildren(...Object.keys(HARNESS).map((k) => {
    const v = hi[k] || { installed: false, note: "not installed" };
    const r = h("input", { type: "radio", name: "harness", value: k, checked: state.harness === k, disabled: !v.installed });
    r.addEventListener("change", () => { state.harness = k; renderHarnesses(); });
    return h("label", {}, r, h("b", {}, HARNESS[k], v.isolated && k !== "builtin" ? h("span", { class: "tag inst" }, "Isolated") : null),
      h("span", {}, v.installed ? v.note : `${v.note || "not installed"}`));
  }));
  const d = $("#harness-detail");
  const pi = hi.pi || {};
  if (state.harness === "pi" && pi.podman && !pi.image) {
    const out = h("p", { class: "note" }), err = h("p", { class: "error", role: "alert" });
    const btn = h("button", { class: "btn small on-ground", type: "button" }, "Build the isolated container");
    btn.addEventListener("click", async () => {
      btn.disabled = true; out.textContent = "Building (about a minute)…";
      try {
        const job = await json("/api/harness/build-pi", {});
        await waitJob(job, (j) => { out.textContent = (j.message || "").slice(0, 100); });
        harnessInfo = await json("/api/harness"); say("pi container ready"); renderHarnesses();
      } catch (e) { err.textContent = e.message; btn.disabled = false; }
    });
    d.replaceChildren(h("div", { class: "panel" }, h("p", { class: "note", style: "margin-top:0" },
      "Without the container, pi runs on your machine and every launch waits for your approval. With it, pi only sees the sandbox copy, so it can work unattended."),
      h("div", { class: "actions" }, btn), out, err));
  } else d.replaceChildren();
}

// ---------- 5. Composio integrations ----------

let integrationsEntered = false;
let catalogTimer = null;
let providerCatalog = null;
async function enterIntegrations() {
  if (!integrationsEntered) {
    integrationsEntered = true;
    $("#provider-search").addEventListener("input", () => {
      clearTimeout(catalogTimer);
      catalogTimer = setTimeout(() => loadProviderCatalog($("#provider-search").value), 250);
    });
  }
  await Promise.all([loadProviderCatalog($("#provider-search").value), loadConnectedAccounts()]);
}

async function loadProviderCatalog(query = "") {
  const board = $("#provider-catalog");
  if (!providerCatalog) board.replaceChildren(h("p", { class: "note" }, "Loading Composio providers…"));
  $("#integration-error").textContent = "";
  try {
    if (!providerCatalog) providerCatalog = (await json("/api/connectors/composio/catalog")).providers;
    const q = query.trim().toLowerCase();
    const providers = providerCatalog.filter((p) => !q || `${p.slug} ${p.name} ${p.description}`.toLowerCase().includes(q));
    board.replaceChildren(...providers.map((provider) => {
      const description = h("div", { class: "value" }, provider.description || "Available through Composio");
      const connect = h("button", { class: "btn small quiet", type: "button" }, "Connect");
      connect.addEventListener("click", () => connectProvider(provider, connect));
      return h("div", { class: "row" },
        h("div", { class: "picto" }, icon("box")),
        h("div", { class: "label" }, provider.name),
        description,
        h("div", { class: "actions" }, connect));
    }));
    if (!providers.length) board.replaceChildren(h("p", { class: "note" }, "No matching providers in this Composio project."));
  } catch (e) {
    board.replaceChildren();
    $("#integration-error").textContent = e.message;
    if (/COMPOSIO_API_KEY|Composio is not connected/i.test(e.message))
      $("#integration-error").textContent = `${e.message}. Set the configured Composio API-key environment variable, restart Tandem, and return here.`;
  }
}

async function connectProvider(provider, button) {
  button.disabled = true;
  $("#integration-error").textContent = "";
  try {
    const result = await json("/api/connectors/composio/connect", { toolkit: provider.slug });
    if (!result.url) throw new Error("Composio did not return an authorization link.");
    const opened = window.open(result.url, "_blank", "noopener");
    if (!opened) $("#integration-error").replaceChildren(
      "Finish connecting ", provider.name, " in your browser: ",
      h("a", { href: result.url, target: "_blank", rel: "noopener" }, "open Composio authorization"));
    say(`Connecting ${provider.name}`);
    for (let i = 0; i < 30; i++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      await loadConnectedAccounts();
      if ($("#integration-accounts").textContent.toLowerCase().includes(provider.name.toLowerCase())) break;
    }
  } catch (e) { $("#integration-error").textContent = e.message; }
  finally { button.disabled = false; }
}

async function loadConnectedAccounts() {
  const board = $("#integration-accounts");
  try {
    const { accounts } = await json("/api/connectors/composio/accounts");
    if (!accounts.length) {
      board.replaceChildren(h("p", { class: "note" }, "No Composio accounts connected yet."));
      return;
    }
    board.replaceChildren(...accounts.map((account) => {
      const enabled = account.enabled;
      const toggle = h("button", { class: "btn small quiet", type: "button" }, enabled ? "Pause" : "Resume");
      toggle.addEventListener("click", async () => {
        toggle.disabled = true;
        try {
          await json(`/api/connectors/composio/accounts/${encodeURIComponent(account.id)}/${enabled ? "pause" : "resume"}`, {});
          await loadConnectedAccounts();
        } catch (e) { $("#integration-error").textContent = e.message; toggle.disabled = false; }
      });
      const disconnect = h("button", { class: "btn small quiet", type: "button" }, "Disconnect");
      disconnect.addEventListener("click", async () => {
        if (!confirm(`Disconnect ${account.name}? Composio will revoke the connected credentials.`)) return;
        disconnect.disabled = true;
        try {
          const r = await fetch(`/api/connectors/composio/accounts/${encodeURIComponent(account.id)}`, {
            method: "DELETE", headers: { "X-Tandem-Token": TOKEN },
          });
          if (!r.ok) {
            const data = await r.json().catch(() => ({}));
            throw new Error(data.detail || r.statusText);
          }
          await loadConnectedAccounts();
        } catch (e) { $("#integration-error").textContent = e.message; disconnect.disabled = false; }
      });
      return h("div", { class: "row" },
        h("div", { class: "picto" }, icon("check")),
        h("div", { class: "label" }, account.name),
        h("div", { class: "value" }, `${account.toolkit} · ${enabled ? "Connected" : "Paused"} (${account.status})`),
        h("div", { class: "actions" }, toggle, disconnect));
    }));
  } catch (e) { board.replaceChildren(); $("#integration-error").textContent = e.message; }
}

// ---------- 6. review ----------

function payload() {
  const m = selectedRow();
  const managed = state.source === "managed";
  const rec = state.info.recommendations;
  return {
    local: {
      provider: managed ? "llamacpp" : state.source === "custom" ? "custom" : state.source,
      base_url: managed ? "http://127.0.0.1:8080/v1" : baseFor(),
      model: m ? serveName(m) : state.model,
      embed_model: state.embedModel || "", embed_base_url: state.embedBase || "",
      embed_dim: state.embedDim || rec.embed_dim,
      managed, gguf: managed && m ? m.name : "", embed_gguf: managed && state.embedModel ? state.embedModel : "",
    },
    claude: claudePayload(),
    daily_usd: Number(state.daily) || 0, per_task_usd: Number(state.perTask) || 0,
    scopes: state.scopes.filter((s) => s.path.trim()).map((s) => ({ path: s.path.trim(), level: s.level })),
    harness: state.harness,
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
      state.model = s.local.managed ? s.local.gguf : s.local.model; state.baseUrl = s.local.base_url;
      state.source = s.local.managed ? "managed" : s.local.provider;
      state.claude = s.claude_enabled ? "on" : "off";
      state.cauth = s.claude.auth;
      state.gcp = { project: s.claude.gcp_project, workspace: s.claude.gcp_workspace_id, region: s.claude.gcp_region };
      state.harness = s.harness;
      state.embedBase = s.local.embed_base_url;
      state.daily = s.budget.daily_usd; state.perTask = s.budget.per_task_usd;
      state.scopes = s.scopes.map((x) => ({ path: x.path, level: x.level }));
      if (s.local.embed_model) state.embedModel = s.local.embed_model;
      state.probe = s.probes[s.local.model] || null;
    }
  } catch {}
  go(1);
})();
