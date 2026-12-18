window.addEventListener("load", () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
  ChromeUtils.importESModule("resource://gre/modules/NymUpdateUI.sys.mjs");
  const el = id => document.getElementById(`nym-${id}`);
  const panel = el("panel");
  const icon = el("route");
  const regions = new Intl.DisplayNames(["en"], { type: "region" });
  const modes = ["mixnet", "fast"];

  function toggle() {
    if (panel.state !== "closed") {
      panel.hidePopup();
      return;
    }
    panel.openPopup(icon, "bottomleft topleft");
  }

  function showGateway(role, gateway) {
    const { city, country, id } = gateway;
    const region = /^[A-Z]{2}$/.test(country) ? regions.of(country) : "";
    el(role).textContent = [city, region].filter(Boolean).join(", ") || "Location unknown";
    el(`${role}-key`).textContent = id;
  }

  icon.addEventListener("command", toggle);
  el("settings").addEventListener("command", () => {
    panel.hidePopup();
    window.openPreferences("paneNym");
  });
  el("fallback").addEventListener("command", () => {
    panel.hidePopup();
    Nym.connect("mixnet", window);
  });
  panel.addEventListener("popuphidden", () => { el("details").open = false; });
  el("disconnect").addEventListener("command", () => {
    panel.hidePopup();
    Nym.disconnect();
  });
  for (const mode of modes) {
    el(mode).addEventListener("click", () => {
      if (el(mode).getAttribute("aria-pressed") === "true") {
        return;
      }
      panel.hidePopup();
      Nym.connect(mode, window);
    });
  }

  function locationChanged() {
    stopWarp();
    const uri = gBrowser.currentURI;
    const web = ["http", "https"].includes(uri.scheme);
    el("site").hidden = el("destination").hidden = !web;
    el("destination").textContent = web ? uri.displayHost : "";
  }
  const viewport = document.getElementById("tabbrowser-tabbox");
  let stopWarp = () => {};
  const progress = { onLocationChange: locationChanged };
  gBrowser.addProgressListener(progress);
  locationChanged();

  async function warp() {
    if (!document.hasFocus() || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      return;
    }
    const browser = gBrowser.selectedBrowser;
    const global = browser.browsingContext.currentWindowGlobal;
    const canvas = document.createElementNS("http://www.w3.org/1999/xhtml", "canvas");
    canvas.setAttribute("aria-hidden", "true");
    const events = new AbortController();
    let frame, image;
    const stop = () => {
      if (stopWarp === stop) {
        stopWarp = () => {};
      }
      events.abort();
      cancelAnimationFrame(frame);
      image?.close();
      canvas.remove();
      canvas.width = 0;
    };
    stopWarp = stop;
    for (const type of ["TabSelect", "pointerdown", "keydown", "wheel", "deactivate", "unload"]) {
      window.addEventListener(type, stop, { capture: true, signal: events.signal });
    }
    try {
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)));
      if (events.signal.aborted) {
        return;
      }
      const screenWidth = window.innerWidth;
      const screenHeight = window.innerHeight;
      const zoom = Math.min(window.devicePixelRatio, 1800 / browser.clientWidth);
      const width = Math.round(browser.clientWidth * zoom);
      const height = Math.round(browser.clientHeight * zoom);
      image = await global.drawSnapshot(null, zoom * browser.fullZoom, "#161819");
      if (events.signal.aborted || gBrowser.selectedBrowser !== browser ||
          browser.browsingContext.currentWindowGlobal !== global || !document.hasFocus() ||
          image.width < width || image.height < height) {
        stop();
        return;
      }
      canvas.id = "nym-warp";
      canvas.width = width;
      canvas.height = height;
      const ctx = canvas.getContext("2d", { alpha: false });
      const pass = new OffscreenCanvas(width, height);
      const rows = pass.getContext("2d", { alpha: false });
      const start = performance.now();
      function draw(now) {
        const t = Math.max(0, (now - start) / 1250);
        if (t >= 1 || !document.hasFocus() || screenWidth !== window.innerWidth ||
            screenHeight !== window.innerHeight) {
          stop();
          return;
        }
        const pulse = Math.sin(Math.PI * t ** .75) ** 3;
        for (let y = 0; y < height; y++) {
          const pad = width * pulse * (.038 + .165 * (2 * y / height - 1) ** 2);
          rows.drawImage(image, 0, y, width, 1, -pad, y, width + 2 * pad, 1);
        }
        for (let x = 0; x < width; x++) {
          const pad = height * pulse * (.035 + .15 * (2 * x / width - 1) ** 2);
          ctx.drawImage(pass, x, 0, 1, height, x, -pad, 1, height + 2 * pad);
        }
        frame = requestAnimationFrame(now => {
          try {
            draw(now);
          } catch {
            stop();
          }
        });
      }
      draw(start);
      viewport.appendChild(canvas);
    } catch {
      stop();
    }
  }

  let connecting;
  const unsubscribe = Nym.subscribe(({ phase, mode, error, endpoints, authenticated, mixnet }) => {
    const online = phase === "connected";
    const busy = phase === "connecting";
    const name = mode === "mixnet" ? "Mixnet" : "Fast";
    const status = online ? "Connected" : busy ? "Connecting…" : "Offline";
    el("controls").setAttribute("phase", phase);
    el("modes").hidden = !authenticated;
    const next = busy && authenticated ? mode : null;
    if (next !== connecting) {
      stopWarp();
      viewport.removeAttribute("nym-connecting");
      if (next) {
        viewport.getBoundingClientRect();
        viewport.setAttribute("nym-connecting", next);
        warp();
      }
      connecting = next;
    }
    for (const value of modes) {
      const active = value === mode && (busy || online);
      el(value).setAttribute("aria-pressed", String(active));
    }
    icon.setAttribute("phase", phase);
    icon.setAttribute("tooltiptext", `Nym route · ${status}`);
    const mixed = mode === "mixnet" && !mixnet?.direct;
    el("status").textContent = online ? `${name} · ${mixed ? 5 : 2} hops` :
      busy ? `Connecting to ${name}…` : "Nym is offline";
    el("path").hidden = !online;
    el("layers").hidden = el("selection").hidden = !mixed;
    el("selection").textContent = mixnet?.deterministic ? "Deterministic selection" : "Selected per packet";
    if (online) {
      showGateway("entry", endpoints.entry);
      showGateway("exit", endpoints.exit);
    }
    const warnings = [];
    if (online && mixnet) {
      if (mixnet.direct) warnings.push("Mix nodes bypassed.");
      if (!mixnet.poisson) warnings.push("Randomized sending off.");
      if (!mixnet.loop) warnings.push("Loop cover off.");
      if (!mixnet.anonymous) warnings.push("Anonymous replies off.");
    }
    el("notice").textContent = online ? warnings.join(" ") :
      busy ? "Browsing is blocked until the route is ready." :
      error ? "" : authenticated ? "Choose a mode to reconnect." : "Log in to NymVPN to start browsing.";
    el("fallback").hidden = !(error && authenticated && mode === "fast");
    el("details").hidden = !online;
    el("error").hidden = !error;
    el("error").textContent = error || "";
    el("disconnect").hidden = !busy && !online;
    el("disconnect").label = busy ? "Cancel" : "Disconnect";
    if (error && document.hasFocus() && panel.state === "closed" &&
        !["about:home", "about:newtab", "about:privatebrowsing", "about:mullvad-browser",
          "about:preferences#nym"].includes(gBrowser.currentURI.spec)) {
      toggle();
    }
  });
  window.addEventListener("unload", () => {
    unsubscribe();
    gBrowser.removeProgressListener(progress);
  }, { once: true });
}, { once: true });
