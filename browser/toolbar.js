window.addEventListener("load", () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
  const el = id => document.getElementById(`nym-${id}`);
  const panel = el("panel");
  const icon = el("route");
  const info = el("info");
  const regions = new Intl.DisplayNames(["en"], { type: "region" });
  const modes = ["mixnet", "fast"];

  function toggle(anchor) {
    if (panel.state !== "closed") {
      panel.hidePopup();
      return;
    }
    const uri = gBrowser.currentURI;
    el("destination").textContent = ["http", "https"].includes(uri.scheme)
      ? uri.displayHost : "Internet";
    panel.openPopup(anchor, anchor === icon ? "bottomleft topleft" : "bottomright topright");
  }

  function showGateway(role, gateway) {
    const { city, country, id } = gateway;
    const region = /^[A-Z]{2}$/.test(country) ? regions.of(country) : "";
    el(role).textContent = [city, region].filter(Boolean).join(", ") || "Location unknown";
    el(`${role}-key`).textContent = id;
  }

  icon.addEventListener("mousedown", event => event.preventDefault());
  for (const type of ["click", "keydown"]) {
    icon.addEventListener(type, event => {
      if (type === "click" ? event.button !== 0 : !["Enter", " "].includes(event.key)) {
        return;
      }
      event.stopPropagation();
      event.preventDefault();
      toggle(icon);
    });
  }
  info.addEventListener("command", () => toggle(info));
  el("settings").addEventListener("click", () => {
    panel.hidePopup();
    window.openPreferences("paneNym");
  });
  el("fallback").addEventListener("click", () => {
    panel.hidePopup();
    Nym.connect("mixnet", window);
  });
  panel.addEventListener("popuphidden", () => { el("details").open = false; });
  el("disconnect").addEventListener("click", () => {
    panel.hidePopup();
    Nym.disconnect();
  });
  for (const mode of modes) {
    el(mode).addEventListener("click", () => {
      panel.hidePopup();
      Nym.connect(mode, window);
    });
  }

  function locationChanged() {
    const web = ["http", "https"].includes(gBrowser.currentURI.scheme);
    icon.hidden = !web;
    info.hidden = web;
  }
  const progress = { onLocationChange: locationChanged };
  gBrowser.addProgressListener(progress);
  locationChanged();

  const viewport = document.getElementById("tabbrowser-tabbox");
  let connecting;
  const unsubscribe = Nym.subscribe(({ phase, mode, error, endpoints, authenticated }) => {
    const online = phase === "connected";
    const busy = phase === "connecting";
    const name = mode === "mixnet" ? "Mixnet" : "Fast";
    const status = online ? "Connected" : busy ? "Connecting…" : "Offline";
    el("controls").setAttribute("phase", phase);
    el("modes").hidden = !authenticated;
    const next = busy && authenticated ? mode : null;
    if (next !== connecting) {
      viewport.removeAttribute("nym-connecting");
      if (next) {
        viewport.getBoundingClientRect();
        viewport.setAttribute("nym-connecting", next);
      }
      connecting = next;
    }
    for (const value of modes) {
      const active = value === mode && (busy || online);
      el(value).setAttribute("aria-pressed", String(active));
      el(value).disabled = active;
    }
    icon.setAttribute("phase", phase);
    info.setAttribute("tooltiptext", `Nym route · ${status}`);
    el("card").dataset.phase = phase;
    el("status").textContent = status;
    el("summary").textContent = online ?
      (mode === "mixnet" ? "Mixnet · 5 hops · All tabs" : "Fast · 2 hops · All tabs") :
      busy ? `Checking your ${name} route` : "Browsing is blocked";
    el("path").hidden = !online;
    el("layers").hidden = mode !== "mixnet";
    if (online) {
      showGateway("entry", endpoints.entry);
      showGateway("exit", endpoints.exit);
    }
    el("notice").textContent = online ? "Switching modes keeps your tabs and cookies." :
      busy ? "Traffic stays blocked until the new route is ready." :
      error ? `${name} couldn’t connect.` : authenticated ? "Choose a mode to reconnect." : "Log in from a new tab or Nym Settings.";
    el("fallback").hidden = !(error && authenticated && mode === "fast");
    el("details").hidden = !online && !error;
    el("keys").hidden = !online;
    el("error").hidden = !error;
    el("error").textContent = error || "";
    el("disconnect").hidden = !busy && !online;
    el("disconnect").textContent = busy ? "Cancel" : "Disconnect";
    if (error && document.hasFocus() && panel.state === "closed" &&
        gBrowser.currentURI.spec !== "about:mullvad-browser") {
      toggle(info.hidden ? icon : info);
    }
  });
  window.addEventListener("unload", () => {
    unsubscribe();
    gBrowser.removeProgressListener(progress);
  }, { once: true });
}, { once: true });
