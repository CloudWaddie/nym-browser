const el = id => document.getElementById(id);
const modes = document.querySelector("fieldset");
const errors = {
  tun: "Fast needs access to /dev/net/tun. This device doesn’t allow it. You can still use Mixnet.",
  namespace: "Fast couldn’t create a private network on this device. Check Linux user namespaces and TUN access.",
  invalid: "NymVPN couldn’t sign in. Check your recovery phrase and try again.",
  tunnel: "The two-hop tunnel couldn’t start. Check your subscription and try again.",
  gateway: "No entry gateway responded. Try again to choose another one.",
  unavailable: "The route couldn’t be verified. Browsing is blocked. Try connecting again.",
};

function describe() {
  const mix = modes.querySelector(":checked").value === "mixnet";
  el("hops").textContent = mix ? "5 hops" : "2 hops";
  el("path").textContent = mix ? "Entry · 3 mix nodes · Exit" : "Entry · Exit";
  el("error").hidden = true;
  el("hint").textContent = mix ? "Browsing stays blocked until you connect." : "Requires a NymVPN subscription.";
}

el("help").onclick = () => document.querySelector("dialog").showModal();
modes.onchange = describe;
window.addEventListener("NymState", ({ detail: { phase, mode, error, country } }) => {
  const online = phase === "connected";
  const busy = phase === "connecting";
  document.body.dataset.phase = phase;
  modes.querySelector(`[value="${mode}"]`).checked = true;
  describe();
  el("status").textContent = online ? "Connected" : busy ? "Connecting" : "Not connected";
  el("title").textContent = online ? "You’re connected" : busy ? "Finding a route" : "Welcome to Nym";
  el("intro").textContent = online ? "Use the address bar to search or visit a website." :
    busy ? "Nym will check the route before allowing traffic." : "Choose how your browser connects to the internet.";
  el("connect").disabled = false;
  el("connect").hidden = online || busy;
  el("browse").hidden = !online;
  el("disconnect").hidden = !busy && !online;
  el("disconnect").textContent = busy ? "Cancel" : "Disconnect";
  modes.hidden = online;
  modes.disabled = busy;
  el("details").hidden = !online;
  el("mode").textContent = mode === "mixnet" ? "Mixnet · 5 hops" : "Fast · 2 hops";
  el("location").hidden = !country;
  if (/^[A-Z]{2}$/.test(country)) {
    el("country").textContent = new Intl.DisplayNames("en", { type: "region" }).of(country);
  }
  if (online) {
    el("hint").textContent = "Disconnecting blocks browser traffic.";
  }
  if (error) {
    el("error").textContent = errors[error] || errors.unavailable;
    el("error").hidden = false;
  }
});
