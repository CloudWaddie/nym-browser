const enabledPref = "nym.animations.enabled";
const connectedPref = "nym.animations.hasConnected";
let connectedThisLaunch = false;
let slow = false;
let sky;
const arrivals = new WeakSet();

function accelerated(win) {
  try {
    const type = win.windowUtils.layerManagerType;
    return type === "WebRender" || type === "WebRender Layer Compositor";
  } catch {
    return false;
  }
}

function capable(win) {
  try {
    return win.navigator.hardwareConcurrency >= 4 &&
      Services.sysinfo.getProperty("memsize") > 4 * 1024 ** 3;
  } catch {
    return false;
  }
}

function fallback() {
  slow = true;
  Services.obs.notifyObservers(null, "nym-motion-fallback");
}

function sceneX(rect, x) {
  return .5 + (x - rect.left - rect.width / 2) / Math.max(rect.width, 2 * rect.height);
}

export class Motion {
  #win;
  #origin;
  #cancel;
  #switch;
  #preview;
  #reduced;
  #sampling;
  #monitor;
  #resizingUntil = 0;
  #active = false;

  constructor(win) {
    this.#win = win;
    this.#reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
    const refresh = () => {
      this.enabled = !this.#staticReason();
      win.document.documentElement.toggleAttribute("nym-motion", this.enabled);
      win.dispatchEvent(new win.Event("NymMotionChange"));
      if (!this.enabled || !this.#visible()) this.stop();
      this.watchHome();
    };
    Services.prefs.addObserver(enabledPref, refresh);
    Services.obs.addObserver(refresh, "nym-motion-fallback");
    this.#reduced.addEventListener("change", refresh);
    win.document.addEventListener("visibilitychange", refresh);
    win.addEventListener("activate", refresh);
    win.addEventListener("resize", () => {
      this.#resizingUntil = win.performance.now() + 1000;
    });
    for (const event of ["deactivate", "TabSelect"]) {
      win.addEventListener(event, () => {
        this.stop();
        this.watchHome();
      });
    }
    win.addEventListener("unload", () => {
      this.stop();
      this.#active = false;
      this.watchHome();
      Services.prefs.removeObserver(enabledPref, refresh);
      Services.obs.removeObserver(refresh, "nym-motion-fallback");
    }, { once: true });
    refresh();
  }

  #staticReason() {
    if (!Services.prefs.getBoolPref(enabledPref, true)) return "Animations are off in Nym Settings.";
    if (this.#reduced.matches) return "Your system has reduced motion enabled.";
    if (!accelerated(this.#win)) return "Hardware acceleration is unavailable.";
    if (!capable(this.#win)) return "Using a still image to conserve system resources.";
    if (slow) return "Animation paused to keep the browser responsive.";
    return "";
  }

  #visible() {
    return !this.#win.document.hidden && this.#win.document.hasFocus();
  }

  #now() {
    const clock = this.#win.performance;
    return clock.timeOrigin + clock.now();
  }

  get scene() {
    if (!this.enabled || !sky) return null;
    const now = this.#now();
    return {
      id: sky.id, mode: sky.mode, age: now - sky.start,
      switched: now - sky.switched, east: now - sky.east,
      strike: sky.strike, elapsed: now - sky.peak,
    };
  }

  watchHome() {
    const win = this.#win;
    if (this.#sampling) win.cancelAnimationFrame(this.#sampling);
    if (this.#monitor) win.clearTimeout(this.#monitor);
    if (!this.#active || !this.enabled || !this.#visible() ||
        win.gBrowser.currentURI.spec !== "about:mullvad-browser") return;
    let previous, misses = 0, frames = 0;
    const sample = now => {
      if (!this.#visible()) return;
      if (now < this.#resizingUntil) misses = 0;
      else if (now - previous > 42) misses++;
      previous = now;
      if (misses >= 8) return fallback();
      if (++frames < 18) this.#sampling = win.requestAnimationFrame(sample);
      else this.#monitor = win.setTimeout(() => this.watchHome(), 5000);
    };
    this.#sampling = win.requestAnimationFrame(sample);
  }

  rememberOrigin(field) {
    const rect = field?.getBoundingClientRect();
    this.#origin = null;
    if (!rect?.width || !this.enabled || connectedThisLaunch) return;
    const body = field.closest(".nym-login-body");
    this.#origin = {
      x: rect.right - 44, y: rect.top + rect.height / 2,
      field: rect,
      brand: body.querySelector(".nym-brand").getBoundingClientRect(),
      submit: body.querySelector("#nym-submit").getBoundingClientRect(),
    };
  }

  stop() {
    this.#switch?.();
    this.#cancel?.();
    this.#cancel = null;
  }

  update(state, previous) {
    const { phase, mode, authenticated } = state;
    const connecting = phase === "connecting" && !state.awaitingCode;
    this.#win.document.documentElement.toggleAttribute("nym-connecting", connecting);
    this.#active = phase === "connected" || connecting;
    if (!authenticated && sky) {
      sky = null;
      this.#win.dispatchEvent(new this.#win.Event("NymMotionChange"));
    }
    if (phase === "connected") {
      this.#switch?.();
      if (state.change && previous?.phase !== phase && !arrivals.has(state)) {
        arrivals.add(state);
        const now = this.#now();
        const first = !connectedThisLaunch;
        const exit = state.change === "exit";
        const switched = state.change === "mode";
        const short = Services.prefs.getBoolPref(connectedPref, false);
        const peak = now + (exit ? 1350 : first ? short ? 2580 : 4020 : 1800);
        const strike = !switched && this.enabled && (!sky || peak - sky.peak > 3500);
        sky = {
          id: (sky?.id ?? 0) + 1, mode, start: sky?.start ?? now,
          switched: switched ? now : sky?.switched ?? -Infinity,
          east: exit ? now : sky?.east ?? -Infinity,
          strike: strike ? exit ? "exit" : "entry" : null,
          peak: strike ? peak : sky?.peak ?? -Infinity,
        };
      }
      if (previous?.phase !== phase) {
        this.#win.dispatchEvent(new this.#win.Event("NymMotionChange"));
        this.watchHome();
      }
      if (!connectedThisLaunch) {
        connectedThisLaunch = true;
        if (!Services.prefs.getBoolPref(connectedPref, false)) {
          Services.prefs.setBoolPref(connectedPref, true);
        }
      }
      return;
    }
    if (phase === previous?.phase && mode === previous.mode) {
      if (previous.awaitingCode && connecting) this.watchHome();
      return;
    }
    this.watchHome();
    this.#preview?.();
    this.stop();
    if (phase === "connecting" && previous && authenticated && this.enabled && this.#visible()) {
      if (mode !== previous.mode) {
        this.#switchMode(mode);
        return;
      }
      const icon = this.#win.document.getElementById("nym-route");
      const ripple = icon.animate([
        { boxShadow: "0 0 0 0 #67efad82" },
        { boxShadow: "0 0 0 10px #67efad00" },
      ], { duration: 390, easing: "ease-out" });
      this.#cancel = () => ripple.cancel();
    }
  }

  #switchMode(mode) {
    const win = this.#win;
    const viewport = win.document.getElementById("tabbrowser-tabbox");
    const canvas = win.document.createElementNS("http://www.w3.org/1999/xhtml", "canvas");
    canvas.id = "nym-mode-warp";
    canvas.setAttribute("aria-hidden", "true");
    canvas.setAttribute("data-mode", mode);
    if (win.gBrowser.currentURI.spec === "about:mullvad-browser" && mode === "mixnet") {
      canvas.setAttribute("data-home", "");
    }
    let worker;
    const events = new win.AbortController();
    const stop = () => {
      if (this.#switch === stop) this.#switch = null;
      events.abort();
      worker?.postMessage("stop");
      canvas.remove();
    };
    this.#switch = stop;
    for (const type of ["pointerdown", "keydown", "wheel"]) {
      win.addEventListener(type, stop, { capture: true, signal: events.signal });
    }
    viewport.append(canvas);
    try {
      worker = this.#render(canvas, { mode }, data => {
        if (data === "done") stop();
      });
      win.addEventListener("resize", () => this.#resize(worker), { signal: events.signal });
    } catch {
      fallback();
    }
  }

  #resize(worker) {
    worker?.postMessage({ width: this.#win.innerWidth * this.#win.devicePixelRatio });
  }

  #render(canvas, options, receive) {
    const win = this.#win;
    const width = win.innerWidth * win.devicePixelRatio;
    const surface = canvas.transferControlToOffscreen();
    const worker = new win.Worker("chrome://browser/content/nym/connection-worker.js");
    worker.onerror = fallback;
    worker.onmessage = ({ data }) => {
      if (data === "static") fallback();
      else receive(data);
    };
    worker.postMessage({ surface, width, ...options }, [surface]);
    return worker;
  }

  #ignite(dialog, point, origin, rect) {
    dialog.style.setProperty("--point-x", `${point[0]*100}%`);
    dialog.style.setProperty("--point-y", `${point[1]*100}%`);
    if (!origin) return;
    const doc = this.#win.document;
    const veil = dialog.querySelector(".nym-dissolve");
    const template = doc.getElementById("nym-login-template").content;
    veil.hidden = false;
    veil.addEventListener("animationend", event => {
      if (event.target === veil) veil.remove();
    });
    for (const key of ["brand", "field", "submit"]) {
      const box = origin[key];
      if (!box.width || !box.height) continue;
      const item = key === "brand"
        ? template.querySelector(".nym-brand").cloneNode(true)
        : doc.createElementNS("http://www.w3.org/1999/xhtml", "div");
      if (key === "submit") item.textContent = template.querySelector("#nym-submit").textContent;
      if (key !== "brand") item.className = `nym-fade-${key}`;
      Object.assign(item.style, {
        left: `${box.left - rect.left}px`, top: `${box.top - rect.top}px`,
        width: `${box.width}px`, height: `${box.height}px`,
      });
      veil.append(item);
    }
  }

  replay() {
    if (this.#preview) return;
    const view = this.#win.NymLogin.open("nym-progress-template", null, false);
    const { dialog, signal, close } = view;
    this.#preview = close;
    signal.addEventListener("abort", () => { this.#preview = null; });
    dialog.dataset.step = "preview";
    dialog.querySelector("#nym-step").textContent = "Animation preview";
    dialog.querySelector("#nym-detail").textContent = this.#staticReason() || "Your route won’t change.";
    const back = dialog.querySelector("#nym-cancel");
    back.textContent = "Close";
    back.addEventListener("click", close);
    back.focus();
    this.play(view, true);
  }

  play({ dialog, signal, close }, preview = false) {
    const win = this.#win;
    this.stop();
    const origin = this.#origin;
    this.#origin = null;
    const events = { capture: true, signal };
    const inLog = () => win.document.querySelector("#nym-log-frame");
    win.addEventListener("pointerdown", event => {
      if (!dialog.contains(event.target) && !inLog()) close();
    }, events);
    win.addEventListener("keydown", event => {
      if (inLog()) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        if (preview || !dialog.hasAttribute("data-playing")) close();
        else this.stop();
      } else if (event.ctrlKey || event.metaKey || event.altKey ||
                 (!dialog.contains(event.target) && event.key.length === 1)) {
        close();
      }
    }, events);
    win.addEventListener("focusin", event => {
      if (!dialog.contains(event.target) && !inLog()) close();
    }, events);
    const canvas = dialog.querySelector("canvas");
    let worker, playing = false;
    const finish = () => {
      const landing = playing && this.#visible() ? worker : null;
      const rect = landing && dialog.getBoundingClientRect();
      if (landing) worker = null;
      this.stop();
      close();
      if (!preview && !inLog() && this.#visible() && !win.gURLBar.focused &&
          win.gBrowser.currentURI.spec === "about:mullvad-browser") {
        win.gURLBar.focus();
      }
      if (landing) this.#fold(canvas, rect, landing, short);
    };
    if ((!preview && connectedThisLaunch) || !this.enabled || !this.#visible()) {
      return finish;
    }

    const short = !preview && Services.prefs.getBoolPref(connectedPref, false);
    const controls = dialog.querySelector(".nym-skip");
    const cancel = () => {
      playing = false;
      if (this.#cancel === cancel) this.#cancel = null;
      worker?.postMessage("stop");
      worker = null;
      canvas.hidden = controls.hidden = true;
      delete dialog.dataset.playing;
      delete dialog.dataset.waiting;
      if (preview) dialog.querySelector("#nym-detail").textContent = this.#staticReason() || "Preview paused.";
      signal.removeEventListener("abort", cancel);
    };
    this.#cancel = cancel;
    signal.addEventListener("abort", cancel);
    controls.hidden = false;
    dialog.dataset.playing = "";
    const skip = dialog.querySelector("#nym-skip");
    skip.focus({ focusVisible: false });
    skip.addEventListener("click", () => {
      if (preview) close();
      else this.stop();
    });
    dialog.querySelector("#nym-disable").addEventListener("click", () => {
      Services.prefs.setBoolPref(enabledPref, false);
      if (preview) close();
    });
    try {
      const rect = dialog.getBoundingClientRect();
      const point = short ? [.5, (587-132)/948] : origin && !preview
        ? [(origin.x - rect.left) / rect.width, (origin.y - rect.top) / rect.height]
        : [1184/1920, (533-132)/948];
      this.#ignite(dialog, point, !short && !preview && origin, rect);
      const start = [
        sceneX(rect, rect.left + point[0] * rect.width),
        .5 + (point[1] - .5) * Math.min(1, 2 * rect.height / rect.width),
      ];
      worker = this.#render(canvas, { point: start, short, sustain: !preview }, data => {
        if (this.#cancel !== cancel) return;
        if (data === "done") {
          if (preview) finish();
          else dialog.dataset.waiting = "";
        } else {
          playing = true;
          canvas.hidden = false;
        }
      });
      win.addEventListener("resize", () => this.#resize(worker), { signal });
    } catch {
      fallback();
    }
    return finish;
  }

  #fold(canvas, rect, worker, short) {
    const win = this.#win;
    const doc = win.document;
    const bar = doc.querySelector("#urlbar > .urlbar-background");
    const target = bar?.getBoundingClientRect();
    if (!(target?.width && rect.width && rect.height)) return worker.postMessage("stop");
    function fit(element, box) {
      Object.assign(element.style, {
        left: `${box.left}px`, top: `${box.top}px`,
        width: `${box.width}px`, height: `${box.height}px`,
      });
    }
    function layer(id, box) {
      const element = doc.createElementNS("http://www.w3.org/1999/xhtml", "div");
      element.id = id;
      element.setAttribute("aria-hidden", "true");
      fit(element, box);
      doc.body.append(element);
      return element;
    }
    const light = layer("nym-fold", rect);
    const rim = layer("nym-arrival", target);
    rim.style.borderRadius = win.getComputedStyle(bar).borderRadius;
    canvas.hidden = false;
    light.append(canvas);
    worker.postMessage({ target: sceneX(rect, target.left + target.width / 2) });
    const viewport = doc.getElementById("tabbrowser-tabbox");
    const observer = new win.ResizeObserver(() => {
      const view = viewport.getBoundingClientRect();
      const box = bar.getBoundingClientRect();
      if (!view.width || !view.height || !box.width) return;
      fit(light, view);
      fit(rim, box);
      worker.postMessage({
        target: sceneX(view, box.left + box.width / 2),
        width: view.width * win.devicePixelRatio,
      });
    });
    observer.observe(viewport);
    observer.observe(bar);
    const delay = short ? 330 : 1590;
    const duration = short ? 450 : 1100;
    const glow = rim.animate([
      { opacity: 0 }, { opacity: 1, offset: .4 },
      { opacity: .94, offset: .46 }, { opacity: 0 },
    ], { delay, duration, fill: "both" });
    rim.style.setProperty("--flare-start", `${short ? 460 : 1950}ms`);
    rim.style.setProperty("--flare-time", `${short ? 320 : 740}ms`);
    const events = new win.AbortController();
    const stop = () => {
      if (this.#cancel === stop) this.#cancel = null;
      events.abort();
      observer.disconnect();
      worker.postMessage("stop");
      glow.cancel();
      light.remove();
      rim.remove();
    };
    this.#cancel = stop;
    worker.onmessage = ({ data }) => {
      if (data === "static") fallback();
      if (data === "landed") light.remove();
    };
    glow.onfinish = stop;
    for (const type of ["pointerdown", "keydown", "wheel"]) {
      win.addEventListener(type, stop, { capture: true, signal: events.signal });
    }
  }
}
