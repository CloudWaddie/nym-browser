const el = id => document.getElementById(id);

window.addEventListener("NymState", ({ detail: { phase, mode, error } }) => {
  const online = phase === "connected";
  const busy = phase === "connecting";
  const name = mode === "mixnet" ? "Mixnet" : "Fast";
  document.body.dataset.phase = phase;
  document.body.dataset.mode = mode;
  el("status").hidden = !online;
  el("status").textContent = `Connected · ${name}`;
  el("intro").textContent = online ? "Use the route icon beside the address to see your path." :
    busy ? `Connecting to ${name}…` : "Use your 24-word NymVPN access code.";
  for (const id of ["login", "guest"]) {
    el(id).disabled = false;
    el(id).hidden = busy || online;
  }
  el("browse").hidden = !online;
  el("disconnect").hidden = !busy;
  el("error").textContent = error || "";
  el("error").hidden = !error;
});
