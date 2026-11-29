// A thinking orb (vendor/thinking-orbs.js, MIT) on a plain canvas. Stops itself once removed from the page.
import { MODE_DRAWS, resolvePreset } from "./vendor/thinking-orbs.js";

const still = matchMedia("(prefers-reduced-motion: reduce)");

export function orb(state = "working", size = 20, label = "Thinking") {
  const c = document.createElement("canvas");
  const dpr = Math.min(2, devicePixelRatio || 1);
  c.width = c.height = Math.round(size * dpr);
  c.style.width = c.style.height = `${size}px`;
  c.className = "orb";
  c.setAttribute("role", "img");
  c.setAttribute("aria-label", label);
  const ctx = c.getContext("2d");
  const { mode, speed, opts } = resolvePreset(state, size);
  const frame = (t) => { ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, size, size); MODE_DRAWS[mode](ctx, size, t, true, opts); };
  frame(0.6);
  if (still.matches) return c;
  let seen = false; const born = performance.now();
  const loop = () => {
    if (c.isConnected) seen = true; else if (seen || performance.now() - born > 5000) return;  // removed or never shown: stop
    if (!document.hidden) frame((performance.now() / 1000) * speed);
    requestAnimationFrame(loop);
  };
  requestAnimationFrame(loop);
  return c;
}
