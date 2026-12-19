const enabledPref = "nym.animations.enabled";
const connectedPref = "nym.animations.hasConnected";
let connectedThisLaunch = false;
let slow = false;

export class Motion {
  #win;
  #origin;
  #cancel;
  #switch;
  #preview;
  #reduced;

  constructor(win) {
    this.#win = win;
    this.#reduced = win.matchMedia("(prefers-reduced-motion: reduce)");
    const refresh = () => {
      this.enabled = !this.#staticReason();
      win.document.documentElement.toggleAttribute("nym-motion", this.enabled);
      win.dispatchEvent(new win.Event("NymMotionChange"));
      if (!this.enabled || !this.#visible()) this.stop();
    };
    Services.prefs.addObserver(enabledPref, refresh);
    Services.obs.addObserver(refresh, "nym-motion-fallback");
    this.#reduced.addEventListener("change", refresh);
    win.document.addEventListener("visibilitychange", refresh);
    win.addEventListener("activate", refresh);
    for (const event of ["deactivate", "TabSelect"]) {
      win.addEventListener(event, () => this.stop());
    }
    win.addEventListener("unload", () => {
      this.stop();
      Services.prefs.removeObserver(enabledPref, refresh);
      Services.obs.removeObserver(refresh, "nym-motion-fallback");
    }, { once: true });
    refresh();
  }

  #staticReason() {
    if (!Services.prefs.getBoolPref(enabledPref, true)) return "Animations are off in Nym Settings.";
    if (this.#reduced.matches) return "Your system has reduced motion enabled.";
    if (this.#win.windowUtils.layerManagerType !== "WebRender") return "Hardware acceleration is unavailable.";
    if (slow) return "Animation paused to keep the browser responsive.";
    return "";
  }

  #visible() {
    return !this.#win.document.hidden && this.#win.document.hasFocus();
  }

  rememberOrigin(field) {
    const rect = field?.getBoundingClientRect();
    this.#origin = rect?.width ? [rect.right - 18, rect.top + rect.height / 2] : null;
  }

  stop() {
    this.#switch?.();
    this.#cancel?.();
    this.#cancel = null;
  }

  update(state, previous) {
    const { phase, mode, authenticated } = state;
    if (phase === "connected") {
      this.#switch?.();
      if (!connectedThisLaunch) {
        connectedThisLaunch = true;
        if (!Services.prefs.getBoolPref(connectedPref, false)) {
          Services.prefs.setBoolPref(connectedPref, true);
        }
      }
      return;
    }
    if (phase === previous?.phase && mode === previous.mode) return;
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
    const arc = win.document.createElementNS("http://www.w3.org/1999/xhtml", "div");
    arc.id = "nym-mode-warp";
    arc.setAttribute("aria-hidden", "true");
    const events = new win.AbortController();
    const stop = () => {
      if (this.#switch === stop) this.#switch = null;
      events.abort();
      arc.remove();
    };
    this.#switch = stop;
    for (const type of ["pointerdown", "keydown", "wheel", "resize"]) {
      win.addEventListener(type, stop, { capture: true, signal: events.signal });
    }
    viewport.append(arc);
    const warp = arc.animate([
      { opacity: 0, transform: "translateY(38%) scaleY(1.4)" },
      { opacity: .94, transform: "translateY(0) scaleY(1)", offset: .45 },
      { opacity: 0, transform: "translateY(-4%) scaleY(.2)" },
    ], { duration: 720, easing: "ease-in-out", direction: mode === "fast" ? "normal" : "reverse" });
    warp.onfinish = stop;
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
    win.addEventListener("pointerdown", event => {
      if (!dialog.contains(event.target)) close();
    }, events);
    win.addEventListener("keydown", event => {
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
      if (!dialog.contains(event.target)) close();
    }, events);
    const canvas = dialog.querySelector("canvas");
    let worker, playing = false;
    const finish = () => {
      const frozen = playing && this.#visible() ? worker : null;
      const rect = frozen && dialog.getBoundingClientRect();
      if (frozen) {
        frozen.postMessage("freeze");
        worker = null;
      }
      this.stop();
      close();
      if (!preview && this.#visible() && !win.gURLBar.focused &&
          win.gBrowser.currentURI.spec === "about:mullvad-browser") {
        win.gURLBar.focus();
      }
      if (frozen) this.#fold(canvas, rect, frozen);
    };
    if ((!preview && connectedThisLaunch) || !this.enabled || !this.#visible()) {
      return finish;
    }

    const short = !preview && Services.prefs.getBoolPref(connectedPref, false);
    const controls = dialog.querySelector(".nym-skip");
    const cancel = () => {
      playing = false;
      if (this.#cancel === cancel) this.#cancel = null;
      worker?.terminate();
      canvas.hidden = controls.hidden = true;
      delete dialog.dataset.playing;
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
    const fallback = () => {
      slow = true;
      Services.obs.notifyObservers(null, "nym-motion-fallback");
    };
    try {
      const rect = dialog.getBoundingClientRect();
      const point = origin && !short && !preview
        ? [(origin[0] - rect.left) / rect.width, (origin[1] - rect.top) / rect.height]
        : [.5, .5];
      worker = new win.Worker("chrome://browser/content/nym/connection-worker.js");
      worker.onerror = fallback;
      worker.onmessage = ({ data }) => {
        if (this.#cancel !== cancel) return;
        if (data === "static") {
          fallback();
        } else if (data === "done") {
          if (preview) finish();
        } else {
          playing = true;
          canvas.hidden = false;
        }
      };
      const surface = canvas.transferControlToOffscreen();
      worker.postMessage({ surface, point, short }, [surface]);
    } catch {
      fallback();
    }
    return finish;
  }

  #fold(canvas, rect, worker) {
    const win = this.#win;
    const doc = win.document;
    const bar = doc.querySelector("#urlbar > .urlbar-background");
    const target = bar?.getBoundingClientRect();
    if (!(target?.width && rect.width && rect.height)) return worker.terminate();
    const light = doc.createElementNS("http://www.w3.org/1999/xhtml", "div");
    light.id = "nym-fold";
    Object.assign(light.style, {
      left: `${rect.left}px`, top: `${rect.top}px`,
      width: `${rect.width}px`, height: `${rect.height}px`,
    });
    canvas.hidden = false;
    light.append(canvas);
    doc.body.append(light);
    const x = target.x + target.width / 2 - rect.x - rect.width / 2;
    const y = target.y + target.height / 2 - rect.y - rect.height / 2;
    const fold = light.animate([
      { opacity: .88 },
      { opacity: .68, offset: .42 },
      { opacity: 0, transform: `translate(${x}px, ${y}px) scale(${target.width / rect.width}, ${target.height / rect.height})` },
    ], { duration: 480, easing: "cubic-bezier(.36,0,.24,1)" });
    const glow = bar.animate([
      { boxShadow: "0 0 0 #69ffb900" },
      { boxShadow: "0 0 18px 1px #69ffb9aa", offset: .55 },
      { boxShadow: "0 0 0 #69ffb900" },
    ], { duration: 740 });
    const events = new win.AbortController();
    const stop = () => {
      if (this.#cancel === stop) this.#cancel = null;
      events.abort();
      worker.terminate();
      fold.cancel();
      glow.cancel();
      light.remove();
    };
    this.#cancel = stop;
    fold.onfinish = () => light.remove();
    glow.onfinish = stop;
    for (const type of ["pointerdown", "keydown", "wheel", "resize"]) {
      win.addEventListener(type, stop, { capture: true, signal: events.signal });
    }
  }
}
