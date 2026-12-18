const el = id => document.getElementById(id);

window.addEventListener("NymState", ({ detail: { phase, mode, error, authenticated } }) => {
  const online = phase === "connected";
  const busy = phase === "connecting";
  const name = mode === "mixnet" ? "Mixnet" : "Fast";
  el("home").hidden = online;
  document.title = online ? "New Tab" : busy ? "Connecting" : authenticated ? "Offline" : "Log in";
  el("intro").textContent = busy ? (authenticated ? `Connecting to ${name}…` : "Logging in…") :
    authenticated ? "Browsing is blocked until you reconnect." : "Use your 24-word NymVPN access code.";
  el("login").textContent = authenticated ? `Connect to ${name}` : "Log in with NymVPN";
  el("login").hidden = busy;
  el("fallback").hidden = !(authenticated && error && mode === "fast");
  el("disconnect").hidden = !busy;
  el("error").textContent = error || "";
  el("error").hidden = !error;
});
