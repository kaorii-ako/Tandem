// Shared helpers for Tandem's app: API calls, DOM building, Markdown, diffs. Vanilla JS, no build step.

export const TOKEN = () => document.querySelector('meta[name="tandem-token"]').content;
export const reduceMotion = matchMedia("(prefers-reduced-motion: reduce)");
export const $ = (s, el = document) => el.querySelector(s);
export const $$ = (s, el = document) => [...el.querySelectorAll(s)];

export async function api(path, body) {
  const r = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "X-Tandem-Token": TOKEN() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const data = await r.json().catch(() => ({}));
  if (r.status === 401) { location.href = "/login"; throw new Error("signed out"); }
  if (!r.ok) {
    const d = data.detail;
    const err = new Error(typeof d === "string" ? d : Array.isArray(d) ? d.map((x) => x.msg).join("; ") : data.error || r.statusText || `error ${r.status}`);
    err.status = r.status;
    throw err;
  }
  return data;
}

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k.startsWith("on") && typeof v === "function") el.addEventListener(k.slice(2), v);
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid);
  return el;
}

// replaceChildren that skips null/false (h() already does; plain replaceChildren would print "null")
export function fill(el, ...kids) {
  el.replaceChildren(...kids.flat().filter((k) => k != null && k !== false));
  return el;
}

export function icon(id, cls = "") {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("aria-hidden", "true");
  s.setAttribute("focusable", "false");
  if (cls) s.setAttribute("class", cls);
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", `#i-${id}`);
  s.append(u);
  return s;
}

export const say = (m) => { const l = $("#live"); if (l) { l.textContent = ""; setTimeout(() => { l.textContent = m; }, 30); } };
export const shout = (m) => { const l = $("#alertlive"); if (l) { l.textContent = ""; setTimeout(() => { l.textContent = m; }, 30); } };
export const short = (id) => (id ? id.slice(-8) : "");

// A button. `kind`: "primary" (accent), "quiet" (hairline), "plain" (text), "danger".
export function btn(label, kind, onclick, ic, extra = {}) {
  return h("button", { class: `btn ${kind || "quiet"}`, type: "button", onclick, ...extra }, ic ? icon(ic) : null, label);
}
// An icon-only button: always a name, and the same words as a tooltip.
export function iconBtn(ic, label, onclick, extra = {}) {
  return h("button", { class: `ibtn ${extra.class || ""}`, type: "button", "aria-label": label, title: label, onclick,
    ...Object.fromEntries(Object.entries(extra).filter(([k]) => k !== "class")) }, icon(ic));
}

export function ago(iso) {
  if (!iso) return "";
  const s = (Date.now() - new Date(iso).getTime()) / 1000;
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.floor(s / 60)} min ago`;
  if (s < 86400) return `${Math.floor(s / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
export function elapsed(iso) {
  const s = Math.max(0, Math.round((Date.now() - new Date(iso).getTime()) / 1000));
  return s < 60 ? `${s}s` : s < 3600 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

export function chip(text, kind = "") { return h("span", { class: `chip-s ${kind}` }, text); }

export async function waitJob(job, onTick) {
  for (;;) {
    const j = await api(`/api/jobs/${job.id}`);
    onTick?.(j);
    if (j.status === "done") return j.result;
    if (j.status === "error") throw new Error(j.error || j.message || "failed");
    await new Promise((r) => setTimeout(r, 600));
  }
}

export const store = {
  get(k, d = null) { try { const v = localStorage.getItem(`tandem.${k}`); return v == null ? d : v; } catch { return d; } },
  set(k, v) { try { if (v == null) localStorage.removeItem(`tandem.${k}`); else localStorage.setItem(`tandem.${k}`, v); } catch {} },
};

export const money = (x) => `$${Number(x).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
export const num = (x, d = 2) => (x == null ? "–" : Number(x).toFixed(d));
export const signed = (x, d = 2, unit = "") => (x == null ? "–" : `${x >= 0 ? "+" : "−"}${Math.abs(Number(x)).toFixed(d)}${unit}`);

// Model output is untrusted: build DOM nodes, never innerHTML. Handles **bold**, `code`, # headings,
// - and 1. lists, and ``` fenced blocks (shown verbatim: a "# comment" inside one is not a heading).
export function md(text) {
  const out = h("div", { class: "md" });
  let fence = null;
  for (const line of String(text).split("\n")) {
    if (/^\s*```/.test(line)) {
      if (fence) { out.append(fence); fence = null; }
      else fence = h("pre", { class: "mdpre", tabindex: "0" }, h("code", {}));
      continue;
    }
    if (fence) { fence.firstChild.append(line + "\n"); continue; }
    const m = line.match(/^\s*(#{1,4})\s+(.*)$/);
    const li = line.match(/^\s*[-*]\s+(.*)$/);
    const ol = line.match(/^\s*(\d{1,3})[.)]\s+(.*)$/);
    const el = m ? h("p", { class: "mdh" }) : li ? h("p", { class: "mdli" })
      : ol ? h("p", { class: "mdol", "data-n": `${ol[1]}.` }) : h("p", {});
    const body = m ? m[2] : li ? li[1] : ol ? ol[2] : line;
    for (const part of body.split(/(\*\*[^*]+\*\*|`[^`]+`)/)) {
      if (!part) continue;
      if (part.startsWith("**") && part.endsWith("**")) el.append(h("strong", {}, part.slice(2, -2)));
      else if (part.startsWith("`") && part.endsWith("`")) el.append(h("code", {}, part.slice(1, -1)));
      else el.append(part);
    }
    if (!body.trim()) { el.className = "mdgap"; }
    out.append(el);
  }
  if (fence) out.append(fence);  // an unclosed fence still shows its code
  return out;
}

// ---------- diffs: one collapsible box per file, colored with plain CSS classes ----------

const KW = /\b(def|class|return|if|elif|else|for|while|import|from|as|with|try|except|finally|raise|async|await|function|const|let|var|new|export|default|switch|case|break|continue|true|false|null|None|True|False|self|this|in|of|is|not|and|or|lambda|yield|pass|struct|fn|pub|impl|use|mod|match|type|interface)\b/g;

function highlight(code) {
  // tokens: strings, comments, numbers, keywords; everything else is plain text
  const parts = [];
  const re = /("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|`(?:[^`\\]|\\.)*`)|(#.*$|\/\/.*$)|(\b\d+(?:\.\d+)?\b)/g;
  let last = 0, mm;
  while ((mm = re.exec(code))) {
    if (mm.index > last) parts.push(...kw(code.slice(last, mm.index)));
    parts.push(h("span", { class: mm[1] ? "tk-s" : mm[2] ? "tk-c" : "tk-n" }, mm[0]));
    last = re.lastIndex;
  }
  if (last < code.length) parts.push(...kw(code.slice(last)));
  return parts;
}
function kw(text) {
  const out = [];
  let last = 0, m;
  KW.lastIndex = 0;
  while ((m = KW.exec(text))) {
    if (m.index > last) out.push(text.slice(last, m.index));
    out.push(h("span", { class: "tk-k" }, m[0]));
    last = KW.lastIndex;
  }
  if (last < text.length) out.push(text.slice(last));
  return out;
}

export function splitDiff(diff) {
  const files = [];
  let cur = null;
  for (const line of String(diff || "").split("\n").slice(0, 4000)) {
    if (line.startsWith("diff --git")) { cur = { name: line.split(" b/").pop(), lines: [], add: 0, del: 0 }; files.push(cur); continue; }
    if (!cur) { cur = { name: "changes", lines: [], add: 0, del: 0 }; files.push(cur); }
    if (line.startsWith("+++ b/")) { cur.name = line.slice(6); continue; }
    if (line.startsWith("--- ") || line.startsWith("index ") || line.startsWith("new file") || line.startsWith("deleted file")) continue;
    if (line.startsWith("+")) cur.add++;
    else if (line.startsWith("-")) cur.del++;
    cur.lines.push(line);
  }
  return files.filter((f) => f.lines.length);
}

export function diffView(diff) {
  const wrap = h("div", { class: "diffs" });
  const files = splitDiff(diff);
  if (!files.length) return h("p", { class: "muted" }, "No file changes.");
  for (const [i, f] of files.entries()) {
    const pre = h("pre", { class: "diff", tabindex: "0", "aria-label": `Changes in ${f.name}` });
    for (const line of f.lines) {
      const cls = line.startsWith("@@") ? "hunk" : line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : "ctx";
      const body = cls === "hunk" ? [line] : [line.slice(0, 1) || " ", ...highlight(line.slice(1))];
      pre.append(h("span", { class: `ln ${cls}` }, ...body), "\n");
    }
    wrap.append(h("details", { class: "dfile", open: i < 3 },
      h("summary", {}, h("span", { class: "fname" }, f.name), h("span", { class: "fstat" },
        h("span", { class: "plus" }, `+${f.add}`), " ", h("span", { class: "minus" }, `−${f.del}`))), pre));
  }
  return wrap;
}

// Brand mark (drawn inline; the icon file matches)
export function mark(cls = "mark") {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); s.setAttribute("class", cls);
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", "#i-mark"); s.append(u);
  return s;
}
