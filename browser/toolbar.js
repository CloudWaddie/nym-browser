window.addEventListener("load", () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
  ChromeUtils.importESModule("resource://gre/modules/NymUpdateUI.sys.mjs");
  const el = id => document.getElementById(`nym-${id}`);
  const panel = el("panel");
  const icon = el("route");
  const regions = new Intl.DisplayNames(["en"], { type: "region" });
  const modes = ["mixnet", "fast"];
  const picker = el("picker");
  const search = el("search");
  const list = el("countries");
  let picking, route;

  function toggle() {
    if (panel.state !== "closed") {
      panel.hidePopup();
      return;
    }
    panel.openPopup(icon, "bottomleft topleft");
  }

  function flag(image, code) {
    image.hidden = !code;
    if (code) {
      image.onerror = () => { image.hidden = true; };
      image.src = `chrome://browser/content/nym/flags/${code.toLowerCase()}.svg`;
    } else {
      image.removeAttribute("src");
    }
  }

  function showGateway(role, gateway, options) {
    const selected = options[`route.${role}_country`];
    const country = gateway ? gateway.country : selected;
    const code = /^[A-Z]{2}$/.test(country) ? country : "";
    const name = code ? regions.of(code) : gateway ? "Location unknown" : "Automatic";
    flag(el(`${role}-flag`), code);
    el(`${role}-country`).textContent = name;
    el(`${role}-city`).textContent = gateway?.city !== name ? gateway?.city || "" : "";
    el(role).disabled = !route.countries?.[role]?.length && !selected;
    el(role).title = `Choose ${role} country` + (gateway?.id ? " · Right-click to copy gateway key" : "");
  }

  function back() {
    if (!picking) return;
    picker.hidden = true;
    el("route-info").hidden = false;
    list.replaceChildren();
    search.value = "";
    if (panel.state === "open") el(picking).focus();
    picking = null;
  }

  function filter() {
    const query = search.value.trim().toLowerCase();
    let matches = 0;
    for (const button of list.children) {
      button.hidden = !button.textContent.toLowerCase().includes(query) &&
        button.value.toLowerCase() !== query;
      if (!button.hidden) matches++;
    }
    list.classList.toggle("nym-empty", !matches);
    list.classList.toggle("nym-filtered", !!query);
    list.scrollTop = 0;
  }

  function choose(role) {
    picking = role;
    const options = Nym.routeOptions();
    const selected = options[`route.${role}_country`] || "";
    const countries = (route.countries?.[role] || []).filter(code => /^[A-Z]{2}$/.test(code))
      .map(code => [code, regions.of(code)]).sort((a, b) => a[1].localeCompare(b[1]));
    if (/^[A-Z]{2}$/.test(selected)) {
      const index = countries.findIndex(([code]) => code === selected);
      countries.unshift(index < 0 ? [selected, `${regions.of(selected)} (unavailable)`] :
        countries.splice(index, 1)[0]);
    }
    el("picker-title").textContent = role === "entry" ? "Entry country" : "Exit country";
    el("hint").textContent = options[`route.${role}_id`]
      ? "An identity is pinned in Advanced Mixnet settings."
      : `Changing country reconnects ${route.mode === "fast" ? "Fast" : "Mixnet"} for all tabs.`;
    for (const [code, name] of [["", "Automatic"], ...countries]) {
      const button = document.createElementNS("http://www.w3.org/1999/xhtml", "button");
      button.value = code;
      button.textContent = name;
      button.setAttribute("aria-pressed", String(selected === code));
      const image = new Image();
      image.alt = "";
      if (code) {
        flag(image, code);
      } else {
        image.src = "chrome://browser/content/nym/route.svg";
      }
      button.prepend(image);
      button.addEventListener("click", () => {
        back();
        if (selected !== code) {
          panel.hidePopup();
          Nym.chooseCountry(role, code, window);
        }
      });
      list.append(button);
    }
    el("route-info").hidden = true;
    picker.hidden = false;
    filter();
    search.focus();
  }

  for (const role of ["entry", "exit"]) {
    el(role).addEventListener("click", () => choose(role));
    el(role).addEventListener("contextmenu", event => {
      const key = route.endpoints?.[role]?.id;
      if (!key) return;
      event.preventDefault();
      event.stopPropagation();
      el("copy-key").label = `Copy ${role} gateway key`;
      el("copy-key").value = role;
      el("key-menu").openPopupAtScreen(event.screenX, event.screenY, true, event);
    });
  }
  el("copy-key").addEventListener("command", () => {
    const key = route.endpoints?.[el("copy-key").value]?.id;
    if (key) {
      Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(key);
    }
  });
  el("back").addEventListener("click", back);
  search.addEventListener("input", filter);
  picker.addEventListener("keydown", event => {
    const buttons = [...list.querySelectorAll("button:not([hidden])")];
    const index = buttons.indexOf(event.target);
    if (event.key === "Escape") {
      back();
    } else if (event.key === "Enter" && event.target === search) {
      const code = search.value.trim().toUpperCase();
      if (code) (buttons.find(button => button.value === code) || buttons[0])?.click();
    } else if (event.key === "ArrowDown") {
      buttons[index + 1]?.focus();
    } else if (event.key === "ArrowUp") {
      (buttons[index - 1] || search).focus();
    } else {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
  });

  icon.addEventListener("command", toggle);
  el("rotate").addEventListener("click", () => {
    panel.hidePopup();
    Nym.rotateExit(window);
  });
  el("settings").addEventListener("click", () => {
    panel.hidePopup();
    window.openPreferences("paneNym");
  });
  el("fallback").addEventListener("click", () => {
    panel.hidePopup();
    Nym.connect("mixnet", window);
  });
  panel.addEventListener("popuphidden", back);
  el("disconnect").addEventListener("click", () => {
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
    el("site").hidden = !web || route?.phase !== "connected";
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
  const unsubscribe = Nym.subscribe(state => {
    const { phase, mode, error, endpoints, authenticated, mixnet, countries } = state;
    if (phase !== route?.phase || mode !== route?.mode || countries !== route?.countries) back();
    route = state;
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
    el("status").textContent = online ? `${name} route` :
      busy ? `Connecting to ${name}…` : authenticated ? `${name} is offline` : "Nym is offline";
    el("rotate").hidden = !online;
    el("rotate").disabled = !endpoints?.canRotate;
    el("rotate").title = endpoints?.canRotate
      ? "Reconnect all tabs through a different exit. Your public IP may change."
      : "No other exit available with these route settings";
    let options = {};
    if (authenticated && !busy) {
      try {
        options = Nym.routeOptions();
      } catch {}
    }
    const saved = options["route.entry_country"] || options["route.exit_country"];
    el("path").hidden = !online && !(authenticated && !busy && (countries || saved));
    el("path").toggleAttribute("data-connected", online);
    el("start").hidden = !online;
    el("site").hidden = !online || !el("destination").textContent;
    el("layers").hidden = !online || !mixed;
    el("selection").textContent = mixnet?.deterministic ? "Deterministic" : "Selected per packet";
    if (!el("path").hidden) {
      showGateway("entry", endpoints?.entry, options);
      showGateway("exit", endpoints?.exit, options);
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
    el("error").hidden = !error;
    el("error").textContent = error || "";
    el("disconnect").hidden = !busy && !online;
    el("disconnect").textContent = busy ? "Cancel" : "Disconnect";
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
