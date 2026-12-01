// Applies the saved theme before the first paint (no flash). Default: dark.
try {
  const t = localStorage.getItem("tandem.theme");
  if (t === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = t === "light" ? "light" : "dark";
} catch {}
