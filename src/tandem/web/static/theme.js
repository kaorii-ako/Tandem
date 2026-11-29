// Applies a saved light/dark override before the first paint (no flash). Default: follow the system.
try {
  const t = localStorage.getItem("tandem.theme");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
} catch {}
