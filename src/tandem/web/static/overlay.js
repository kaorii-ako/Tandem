// The two overlay patterns: a sheet (native <dialog>, one at a time) and a small popover anchored to a control.
// Both trap focus while open and give it back to where it was when they close.

import { $, h, icon, iconBtn } from "./core.js";

const FOCUSABLE = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"]), summary';

export function trap(root, e) {
  if (e.key !== "Tab") return;
  const els = [...root.querySelectorAll(FOCUSABLE)].filter((x) => x.offsetParent !== null || x === document.activeElement);
  if (!els.length) return;
  const first = els[0], last = els[els.length - 1];
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

// ---------- popover ----------

let pop = null;  // {el, anchor, restore, onClose}

export function closePopover(restore = true) {
  if (!pop) return false;
  const p = pop;
  pop = null;
  p.el.remove();
  p.anchor?.setAttribute("aria-expanded", "false");
  p.onClose?.();
  if (restore && p.restore?.isConnected) p.restore.focus();
  return true;
}

// build(el, close) fills the popover. place: "below" | "above". Returns the element.
export function popover(anchor, build, { label = "", place = "below", cls = "", onClose = null, focus = true } = {}) {
  const same = pop && pop.anchor === anchor;
  closePopover(false);
  if (same) { anchor.focus(); return null; }
  const el = h("div", { class: `popover ${cls}`, role: "dialog", "aria-modal": "true", "aria-label": label });
  const close = () => closePopover(true);
  build(el, close);
  document.body.append(el);
  const r = anchor.getBoundingClientRect();
  const w = Math.min(el.offsetWidth || 280, innerWidth - 16);
  let left = Math.min(Math.max(8, r.left + r.width / 2 - w / 2), innerWidth - w - 8);
  if (anchor.dataset.align === "end") left = Math.max(8, Math.min(r.right - w, innerWidth - w - 8));
  if (anchor.dataset.align === "start") left = Math.max(8, Math.min(r.left, innerWidth - w - 8));
  el.style.left = `${left}px`;
  el.style.maxWidth = `${innerWidth - 16}px`;
  if (place === "above") el.style.bottom = `${innerHeight - r.top + 8}px`;
  else el.style.top = `${r.bottom + 8}px`;
  const maxH = place === "above" ? r.top - 16 : innerHeight - r.bottom - 16;
  el.style.maxHeight = `${Math.max(160, maxH)}px`;
  anchor.setAttribute("aria-expanded", "true");
  pop = { el, anchor, restore: document.activeElement, onClose };
  el.addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
    trap(el, e);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      const items = [...el.querySelectorAll('[role="menuitem"], [role="menuitemcheckbox"], [role="option"]')];
      if (!items.length) return;
      const i = items.indexOf(document.activeElement);
      const n = e.key === "ArrowDown" ? (i + 1) % items.length : (i - 1 + items.length) % items.length;
      e.preventDefault(); items[n].focus();
    }
  });
  if (focus) requestAnimationFrame(() => (el.querySelector("[autofocus]") || el.querySelector(FOCUSABLE))?.focus());
  return el;
}

document.addEventListener("pointerdown", (e) => {
  if (pop && !pop.el.contains(e.target) && !pop.anchor.contains(e.target)) closePopover(false);
}, true);
addEventListener("resize", () => closePopover(false));

// A menu built from [{label, icon, run, checked?, hint?}] or "sep".
export function menuItems(el, items, close) {
  const list = h("div", { class: "menu", role: "menu" });
  for (const it of items) {
    if (it === "sep") { list.append(h("div", { class: "sep", role: "separator" })); continue; }
    if (it.heading) { list.append(h("div", { class: "mhead" }, it.heading)); continue; }
    const role = it.checked == null ? "menuitem" : "menuitemcheckbox";
    list.append(h("button", { type: "button", role, class: "mitem", "aria-checked": it.checked == null ? null : String(!!it.checked),
      onclick: () => { close(); it.run(); } }, it.icon ? icon(it.icon) : h("span", { class: "noi" }),
      h("span", { class: "mlabel" }, it.label), it.hint ? h("span", { class: "mhint" }, it.hint) : null,
      it.checked != null ? h("span", { class: "mcheck" }, it.checked ? icon("check") : null) : null));
  }
  el.append(list);
}

// ---------- sheet ----------

const sheet = () => $("#sheet");
let sheetRestore = null, sheetClose = null;

export function sheetOpen() { return sheet().open; }

export function openSheet(title, fill, { onClose, wide = false } = {}) {
  const d = sheet();
  if (!d.open) sheetRestore = document.activeElement;
  sheetClose = onClose || null;
  closePopover(false);
  const body = h("div", { class: "sheet-body" });
  d.className = `sheet${wide ? " wide" : ""}`;
  d.replaceChildren(
    h("div", { class: "handle", "aria-hidden": "true" }),
    h("header", { class: "sheet-head" }, h("h2", { id: "sheet-title" }, title),
      iconBtn("close", "Close", () => closeSheet())),
    body);
  d.setAttribute("aria-labelledby", "sheet-title");
  if (!d.open) d.showModal();
  fill(body);
  return body;
}

export function closeSheet({ fromRoute = false } = {}) {
  const d = sheet();
  if (!d.open) return false;
  d.close();
  const fn = sheetClose;
  sheetClose = null;
  fn?.({ fromRoute });
  if (sheetRestore?.isConnected) sheetRestore.focus();
  sheetRestore = null;
  return true;
}

export function wireSheet() {
  const d = sheet();
  d.addEventListener("cancel", (e) => { e.preventDefault(); closeSheet(); });  // Esc
  d.addEventListener("click", (e) => { if (e.target === d) closeSheet(); });  // the scrim
  d.addEventListener("keydown", (e) => trap(d, e));
  // phones: drag the handle down to close
  let y0 = null;
  d.addEventListener("pointerdown", (e) => { if (e.target.closest(".handle")) { y0 = e.clientY; d.setPointerCapture(e.pointerId); } });
  d.addEventListener("pointermove", (e) => { if (y0 != null) d.style.transform = `translateY(${Math.max(0, e.clientY - y0)}px)`; });
  d.addEventListener("pointerup", (e) => {
    if (y0 == null) return;
    const dy = e.clientY - y0; y0 = null; d.style.transform = "";
    if (dy > 90) closeSheet();
  });
}
