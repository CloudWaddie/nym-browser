const el = id => document.getElementById(id);
const showElapsed = window.NymElapsed(document.querySelector(".nym-elapsed"));
let lastMode;

window.addEventListener("NymState", ({ detail: { phase, mode, error, authenticated, awaitingCode, remembered, status, elapsed } }) => {
  const online = phase === "connected";
  const busy = phase === "connecting" && !awaitingCode;
  const name = mode === "mixnet" ? "Mixnet" : "Fast";
  el("start").hidden = !online;
  el("route").textContent = online ? `Connected via ${name}` : "";
  el("home").hidden = online;
  el("home").classList.toggle("nym-scene", !authenticated && !online);
  el("home").classList.toggle("nym-busy", busy);
  el("home").classList.toggle("nym-switching", busy && authenticated && mode === "mixnet" && lastMode === "fast");
  if (!busy) lastMode = mode;
  document.title = online ? "New Tab" : busy ? "Connecting" : authenticated ? "Offline" : "Log in";
  showElapsed(elapsed);
  el("message").textContent = busy ? status :
    authenticated ? "Browsing is blocked until you reconnect." :
    remembered ? "Connect to unlock your saved login." : "Use your 24-word NymVPN access code.";
  el("login").textContent = authenticated || remembered ? `Connect to ${name}` : "Log in with NymVPN";
  el("login").hidden = busy;
  el("login").disabled = !!awaitingCode;
  el("fallback").hidden = !(authenticated && error && mode === "fast");
  el("disconnect").hidden = !busy;
  el("log").hidden = !busy && !error;
  el("error").textContent = error || "";
  el("error").hidden = !error;
});

function pauseMotion() {
  document.documentElement.toggleAttribute("nym-paused", document.hidden);
}
document.addEventListener("visibilitychange", pauseMotion);
pauseMotion();
