const el = id => document.getElementById(id);

window.addEventListener("NymState", ({ detail: { phase, mode, error } }) => {
  const online = phase === "connected";
  const busy = phase === "connecting";
  const name = mode === "mixnet" ? "Mixnet" : "Fast";
  document.body.dataset.phase = phase;
  document.body.dataset.mode = mode;
  el("status").hidden = !online && !busy;
  el("status").textContent = online ? `Connected · ${name}` : "Connecting";
  el("title").textContent = online ? "Nym Browser" : busy ? "Finding a route" : "Log in to Nym";
  el("intro").textContent = online ? "Use the route icon beside the address to see your path." :
    busy ? "Browsing stays blocked until the route is verified." :
      "Use your NymVPN account to start browsing.";
  for (const id of ["login", "guest"]) {
    el(id).disabled = false;
    el(id).hidden = busy || online;
  }
  el("browse").hidden = !online;
  el("disconnect").hidden = !busy;
  el("error").textContent = error || "";
  el("error").hidden = !error;
});
