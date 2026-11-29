// Tandem's agent avatars: a small critter per agent, drawn from a hash of its id so it never changes.
// Our own drawing (no outside art): a tile, a round face, one of five ear styles, eyes, cheeks, a mouth.

const TILES = ["#ffb8c6", "#a9d1ff", "#bdf0b5", "#ffe08a", "#d3c2ff", "#ffc79e", "#9fe6e3", "#f7c5f0"];
const FACES = [
  { fill: "#fff6ea", ink: "#2a2420" },  // cream
  { fill: "#ffcf96", ink: "#3a2412" },  // ginger
  { fill: "#e9e6e1", ink: "#2b2b2b" },  // grey
  { fill: "#9b7656", ink: "#1e140c" },  // cocoa
  { fill: "#2d2a2e", ink: "#fffaf2" },  // midnight
  { fill: "#c8f0a8", ink: "#1f3312" },  // sprout
];
const EARS = ["cat", "bear", "bunny", "sprout", "frog"];
const EYES = ["dot", "happy", "sparkle", "sleepy"];
const MOUTHS = ["w", "smile", "o", "cat"];

function hash(s) {
  let h = 2166136261;
  for (const c of String(s)) h = Math.imul(h ^ c.codePointAt(0), 16777619);
  return h >>> 0;
}

export function critter(seed) {
  let h = hash(seed);
  const pick = (list) => { const v = list[h % list.length]; h = (Math.floor(h / list.length) ^ hash(h)) >>> 0; return v; };
  return { tile: pick(TILES), face: pick(FACES), ears: pick(EARS), eyes: pick(EYES), mouth: pick(MOUTHS) };
}

function ears(kind, f) {
  const p = `fill="${f.fill}"`;
  switch (kind) {
    case "cat": return `<path ${p} d="M14 30 L17 10 L30 22Z M50 30 L47 10 L34 22Z"/><path fill="#ff9fb3" opacity=".7" d="M18 25 L19 15 L26 21Z M46 25 L45 15 L38 21Z"/>`;
    case "bear": return `<circle ${p} cx="17" cy="21" r="7.5"/><circle ${p} cx="47" cy="21" r="7.5"/><circle fill="#ff9fb3" opacity=".55" cx="17" cy="21" r="3.6"/><circle fill="#ff9fb3" opacity=".55" cx="47" cy="21" r="3.6"/>`;
    case "bunny": return `<ellipse ${p} cx="23" cy="13" rx="5.5" ry="13" transform="rotate(-10 23 13)"/><ellipse ${p} cx="41" cy="13" rx="5.5" ry="13" transform="rotate(10 41 13)"/><ellipse fill="#ff9fb3" opacity=".6" cx="23" cy="14" rx="2.4" ry="8" transform="rotate(-10 23 14)"/><ellipse fill="#ff9fb3" opacity=".6" cx="41" cy="14" rx="2.4" ry="8" transform="rotate(10 41 14)"/>`;
    case "sprout": return `<path fill="none" stroke="#3f8a3a" stroke-width="2.4" stroke-linecap="round" d="M32 19 C32 14 32 12 33 9"/><path fill="#5cc25a" d="M33 10 C37 4 45 5 46 8 C42 12 37 12 33 10Z"/><path fill="#5cc25a" d="M32 12 C28 7 21 8 20 11 C24 14 29 14 32 12Z"/>`;
    case "frog": return `<circle ${p} cx="21" cy="21" r="8"/><circle ${p} cx="43" cy="21" r="8"/>`;
    default: return "";
  }
}

function eyes(kind, f, frog) {
  const y = frog ? 21 : 36, xs = frog ? [21, 43] : [24.5, 39.5], k = f.ink;
  switch (kind) {
    case "happy": return xs.map((x) => `<path fill="none" stroke="${k}" stroke-width="2.4" stroke-linecap="round" d="M${x - 3.4} ${y + 1} Q${x} ${y - 3.6} ${x + 3.4} ${y + 1}"/>`).join("");
    case "sparkle": return xs.map((x) => `<circle fill="${k}" cx="${x}" cy="${y}" r="3.6"/><circle fill="#fff" cx="${x + 1.2}" cy="${y - 1.3}" r="1.3"/>`).join("");
    case "sleepy": return xs.map((x) => `<path fill="none" stroke="${k}" stroke-width="2.4" stroke-linecap="round" d="M${x - 3.4} ${y} Q${x} ${y + 3.2} ${x + 3.4} ${y}"/>`).join("");
    default: return xs.map((x) => `<circle fill="${k}" cx="${x}" cy="${y}" r="2.8"/>`).join("");
  }
}

function mouth(kind, f) {
  const k = `fill="none" stroke="${f.ink}" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"`;
  switch (kind) {
    case "smile": return `<path ${k} d="M28 44 Q32 48 36 44"/>`;
    case "o": return `<ellipse fill="${f.ink}" cx="32" cy="45" rx="2.2" ry="2.6"/>`;
    case "cat": return `<path ${k} d="M28 43 Q30 46 32 43 Q34 46 36 43"/><path fill="#ff8fa6" d="M30.6 40.6 h2.8 l-1.4 1.6z"/>`;
    default: return `<path ${k} d="M27.5 43 Q29.8 46.4 32 43.6 Q34.2 46.4 36.5 43"/>`;
  }
}

export function avatarSvg(seed, { fixed } = {}) {
  const c = fixed || critter(seed), f = c.face, frog = c.ears === "frog";
  return `<svg viewBox="0 0 64 64" xmlns="http://www.w3.org/2000/svg" aria-hidden="true">`
    + `<rect width="64" height="64" rx="18" fill="${c.tile}"/>`
    + ears(c.ears, f)
    + `<ellipse fill="${f.fill}" cx="32" cy="${frog ? 38 : 39}" rx="${frog ? 22 : 20}" ry="${frog ? 17 : 18.5}"/>`
    + `<ellipse fill="#ff8fa6" opacity=".55" cx="${frog ? 17 : 19.5}" cy="${frog ? 40 : 42}" rx="3.6" ry="2.4"/>`
    + `<ellipse fill="#ff8fa6" opacity=".55" cx="${frog ? 47 : 44.5}" cy="${frog ? 40 : 42}" rx="3.6" ry="2.4"/>`
    + eyes(c.eyes, f, frog) + mouth(c.mouth, f) + `</svg>`;
}

// Tandem itself: always the same ginger cat on the brand yellow.
export const TANDEM = { tile: "#ffcf00", face: FACES[0], ears: "cat", eyes: "sparkle", mouth: "cat" };

export function avatar(seed, cls = "av", fixed) {
  const el = document.createElement("span");
  el.className = cls;
  el.innerHTML = avatarSvg(seed, { fixed });  // our own markup only; no user text goes in
  return el;
}
