// Sign in (or sign up, when the admin allows it). JSON only: the server refuses form posts.
const $ = (s) => document.querySelector(s);
const canSignUp = document.querySelector('meta[name="tandem-signup"]').content === "1";
let signingUp = false;

$("#switch").hidden = !canSignUp;
$("#toggle").addEventListener("click", () => {
  signingUp = !signingUp;
  $("#heading").textContent = signingUp ? "Create an account" : "Sign in";
  $("#submit").textContent = signingUp ? "Create account" : "Sign in";
  $("#toggle").textContent = signingUp ? "Have an account? Sign in" : "New here? Create an account";
  $("#password").autocomplete = signingUp ? "new-password" : "current-password";
  $("#error").textContent = "";
});

$("#form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const b = $("#submit");
  b.disabled = true;
  $("#error").textContent = "";
  try {
    const r = await fetch(signingUp ? "/api/auth/signup" : "/api/auth/login", {
      method: "POST", headers: { "Content-Type": "application/json" }, credentials: "same-origin",
      body: JSON.stringify({ username: $("#username").value.trim(), password: $("#password").value }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(typeof d.detail === "string" ? d.detail : d.error || r.statusText);
    location.href = "/app";
  } catch (x) {
    $("#error").textContent = x.message;
    b.disabled = false;
    $("#password").select();
  }
});
$("#username").focus();
