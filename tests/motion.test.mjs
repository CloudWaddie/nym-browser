import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../browser/NymMotion.sys.mjs", import.meta.url), "utf8");
const worker = await readFile(new URL("../browser/connection-worker.js", import.meta.url), "utf8");
const wallpaper = await readFile(new URL("../browser/sky.js", import.meta.url), "utf8");
const enabled = "nym.animations.enabled";
const seen = "nym.animations.hasConnected";

test("dialog insets track the tab area without rounding fractional display pixels", async () => {
  const login = await readFile(new URL("../browser/login.js", import.meta.url), "utf8");
  const window = new EventTarget();
  const dialog = Object.assign(new EventTarget(), { style: {}, close() {}, remove() {} });
  const bounds = { right: 510.75, bottom: 469.25 };
  const tab = { left: 0, top: 85, ...bounds };
  const document = {
    body: { append() {} },
    getElementById: id => ({
      content: { firstElementChild: { cloneNode: () => dialog } },
      getBoundingClientRect: () => id === "main-window" ? bounds : tab,
    }),
  };
  let resize;
  vm.runInNewContext(login, {
    window, document, AbortController,
    gBrowser: { addProgressListener() {}, removeProgressListener() {} },
    ResizeObserver: class {
      constructor(fit) { resize = fit; }
      observe() {}
      disconnect() { resize = null; }
    },
  });
  const progress = window.NymLogin.open("nym-progress-template", null, false);
  assert.equal(dialog.style.inset, "85px 0px 0px 0px");
  bounds.right = 1080.5;
  Object.assign(tab, { left: 20, top: 95, right: 1020.5, bottom: 449.25 });
  resize();
  assert.equal(dialog.style.inset, "95px 60px 20px 20px");
  progress.close();
  assert.equal(resize, null);
});

function view() {
  const events = new AbortController();
  const elements = new Map();
  const dialog = {
    dataset: {},
    style: { setProperty() {} },
    hasAttribute: name => name === "data-playing" && "playing" in dialog.dataset,
    contains: () => false,
    getBoundingClientRect: () => ({ left: 0, top: 90, width: 1000, height: 600 }),
    querySelector(selector) {
      if (!elements.has(selector)) {
        elements.set(selector, Object.assign(new EventTarget(), {
          hidden: true, focus() {}, transferControlToOffscreen: () => ({}),
        }));
      }
      return elements.get(selector);
    },
  };
  return { dialog, signal: events.signal, close: () => events.abort() };
}

async function launch(profile = new Map(), cores = 8, ram = 16) {
  const listeners = new Set();
  const prefs = {
    getBoolPref: (key, fallback) => profile.get(key) ?? fallback,
    setBoolPref(key, value) {
      profile.set(key, value);
      if (key === enabled) listeners.forEach(refresh => refresh());
    },
    addObserver: (_, fn) => listeners.add(fn),
    removeObserver: (_, fn) => listeners.delete(fn),
  };
  const obs = {
    addObserver() {}, removeObserver() {},
    notifyObservers: () => listeners.forEach(refresh => refresh()),
  };
  const sysinfo = { getProperty: () => ram * 1024 ** 3 };
  const module = new vm.SourceTextModule(source, { context: vm.createContext({ Services: { prefs, obs, sysinfo } }) });
  await module.link(() => {});
  await module.evaluate();
  return function open({ hardware = true, reduced = false, hidden = false, windowUtils } = {}) {
    const workers = [], ripples = [], arcs = [], frames = [];
    const attributes = new Set();
    const media = Object.assign(new EventTarget(), { matches: reduced });
    const win = Object.assign(new EventTarget(), {
      Event, AbortController, matchMedia: () => media,
      navigator: { hardwareConcurrency: cores },
      time: 0, performance: { timeOrigin: 1, now: () => win.time },
      requestAnimationFrame: fn => frames.push(fn),
      cancelAnimationFrame: () => frames.pop(),
      clearTimeout() {},
      windowUtils: windowUtils ?? { layerManagerType: hardware ? "WebRender" : "WebRender (Software)" },
      document: Object.assign(new EventTarget(), {
        hidden, hasFocus: () => true, documentElement: {
          toggleAttribute(name, on) { if (on) attributes.add(name); else attributes.delete(name); },
          hasAttribute: name => attributes.has(name),
        },
        getElementById: id => id === "tabbrowser-tabbox" ? { append: arc => arcs.push(arc) } :
          { animate: (_, opts) => { ripples.push(opts); return { cancel() {} }; } },
        createElementNS: (_, tag) => ({
          tag, transferControlToOffscreen: () => ({}),
          setAttribute() {}, remove() { this.removed = true; },
          animate(_, options) { return this.animation = options; },
        }),
        querySelector: () => null,
      }),
      gBrowser: { currentURI: { spec: "about:mullvad-browser" } },
      gURLBar: { focus() { this.focused = true; } },
      NymLogin: { open: () => win.preview = view() },
      Worker: class {
        constructor() { workers.push(this); }
        postMessage(data) {
          if (data === "stop") this.stopped = true;
          else this.data = data;
        }
        terminate() { this.stopped = true; }
      },
    });
    const motion = new module.namespace.Motion(win);
    return { motion, win, workers, ripples, arcs, prefs, media, frames };
  };
}

test("both accelerated WebRender backends enable connection motion and Replay", async () => {
  const open = await launch();
  for (const layerManagerType of ["WebRender", "WebRender Layer Compositor"]) {
    const { motion, win, workers } = open({ windowUtils: { layerManagerType } });
    assert.ok(win.document.documentElement.hasAttribute("nym-motion"), layerManagerType);
    const progress = view();
    motion.play(progress);
    assert.equal(workers[0].data.sustain, true);
    progress.close();
    motion.replay();
    assert.equal(win.preview.dialog.querySelector("#nym-detail").textContent, "Your route won’t change.");
    assert.equal(workers[1].data.sustain, false);
  }
});

test("software, unknown and unavailable backends keep motion and Replay static", async () => {
  const open = await launch();
  const backends = [
    "WebRender (Software)", "WebRender (Software D3D11)", "WebRender (Software OpenGL)",
    "WebRender Layer Compositor (Software)", "WebRender Unknown", "Basic", "None",
  ].map(layerManagerType => ({ layerManagerType }));
  backends.push({}, { get layerManagerType() { throw new Error("No renderer"); } });
  for (const windowUtils of backends) {
    const { motion, win, workers } = open({ windowUtils });
    assert.equal(motion.enabled, false);
    motion.play(view());
    motion.replay();
    assert.equal(workers.length, 0);
    assert.equal(win.preview.dialog.querySelector("#nym-detail").textContent, "Hardware acceleration is unavailable.");
  }
});

test("only ready consumes first use; another window shares the launch but replay does not", async () => {
  const profile = new Map();
  const open = await launch(profile);
  const { motion, win, workers } = open();
  const first = view();
  motion.play(first);
  assert.equal(workers[0].data.short, false);
  assert.equal(workers[0].data.sustain, true);
  motion.update({ phase: "offline", error: "failed" });
  assert.ok(workers[0].stopped);
  assert.equal(profile.has(seen), false);
  first.close();
  const next = view();
  const ready = motion.play(next);
  assert.equal(workers[1].data.sustain, true);
  workers[1].onmessage({ data: "playing" });
  workers[1].onmessage({ data: "done" });
  assert.ok(!next.signal.aborted && !win.gURLBar.focused);
  motion.update({ phase: "connected" });
  ready();
  assert.ok(next.signal.aborted && win.gURLBar.focused && workers[1].stopped);
  assert.equal(profile.get(seen), true);
  const sibling = open();
  sibling.motion.play(view());
  assert.equal(sibling.workers.length, 0);
  sibling.motion.update({ phase: "connecting", authenticated: true, mode: "mixnet" }, { mode: "mixnet" });
  assert.equal(sibling.ripples.length, 1);
  const again = (await launch(profile))();
  again.motion.replay();
  assert.equal(again.workers[0].data.short, false);
  assert.equal(again.workers[0].data.sustain, false);
  again.workers[0].onmessage({ data: "done" });
  assert.ok(again.win.preview.signal.aborted && !again.win.gURLBar.focused);
  const quick = view();
  const finish = again.motion.play(quick);
  assert.equal(again.workers[1].data.short, true);
  assert.equal(again.workers[1].data.sustain, true);
  finish();
  assert.ok(quick.signal.aborted && again.workers[1].stopped);
});

test("the URL bar follows the attempt, not login input, an animation timer or a replay", async () => {
  for (const mode of ["mixnet", "fast"]) {
    const open = await launch();
    const { win, motion, workers, media, prefs } = open();
    const root = win.document.documentElement;
    const busy = { phase: "connecting", mode };
    const prompt = { ...busy, awaitingCode: true };
    motion.update(prompt);
    assert.ok(!root.hasAttribute("nym-connecting"));
    motion.update(busy, prompt);
    assert.ok(root.hasAttribute("nym-connecting"));
    const login = view();
    const finish = motion.play(login);
    workers[0].onmessage({ data: "playing" });
    workers[0].onmessage({ data: "done" });
    assert.ok("waiting" in login.dialog.dataset);
    const auth = { ...busy, authenticated: true };
    motion.update(auth, busy);
    assert.ok(root.hasAttribute("nym-connecting") && !login.signal.aborted);
    assert.equal(workers.length, 1);
    win.document.querySelector = selector => selector === "#nym-log-frame" ? {} : null;
    win.dispatchEvent(new Event("focusin"));
    assert.ok(!login.signal.aborted);
    motion.update({ ...auth, phase: "connected" }, auth);
    assert.ok(!root.hasAttribute("nym-connecting"));
    finish();
    assert.ok(!win.gURLBar.focused && !("waiting" in login.dialog.dataset));
    for (const state of [{ phase: "offline", error: "failed" }, { phase: "offline" }]) {
      motion.update(auth, state);
      assert.ok(root.hasAttribute("nym-connecting"));
      media.matches = true;
      media.dispatchEvent(new Event("change"));
      assert.ok(root.hasAttribute("nym-connecting") && !root.hasAttribute("nym-motion"));
      media.matches = false;
      prefs.setBoolPref(enabled, false);
      assert.ok(root.hasAttribute("nym-connecting") && !root.hasAttribute("nym-motion"));
      motion.update(state, auth);
      assert.ok(!root.hasAttribute("nym-connecting"));
      prefs.setBoolPref(enabled, true);
    }
    motion.replay();
    assert.ok(!root.hasAttribute("nym-connecting"));
    const fallback = open({ hardware: false });
    fallback.motion.update(auth);
    assert.ok(fallback.win.document.documentElement.hasAttribute("nym-connecting"));
    assert.ok(!fallback.motion.enabled && !fallback.frames.length && !fallback.workers.length);
  }
});

test("only deliberate mode changes warp the page; stop on input, ready, failure or motion opt-out", async () => {
  const open = await launch();
  const start = (motion, mode) => motion.update(
    { phase: "connecting", authenticated: true, mode },
    { phase: "connected", mode: mode === "fast" ? "mixnet" : "fast" }
  );
  for (const mode of ["fast", "mixnet"]) {
    const { motion, win, workers, arcs, ripples, prefs } = open();
    for (const action of ["keydown", "connected", "offline", "disable"]) {
      start(motion, mode);
      const arc = arcs.at(-1);
      assert.equal(arc.tag, "canvas");
      assert.equal(workers.at(-1).data.mode, mode);
      assert.ok(!arc.removed);
      if (action === "keydown") win.dispatchEvent(new Event(action));
      else if (action === "disable") prefs.setBoolPref(enabled, false);
      else motion.update({ phase: action, mode }, { phase: "connecting", mode });
      assert.ok(arc.removed);
      assert.ok(workers.at(-1).stopped);
    }
    start(motion, mode);
    assert.equal(arcs.length, 4);
    assert.equal(workers.length, 4);
    assert.equal(ripples.length, 0);
    prefs.setBoolPref(enabled, true);
  }
  for (const options of [{ hardware: false }, { reduced: true }, { hidden: true }]) {
    const { motion, arcs } = open(options);
    start(motion, "fast");
    assert.equal(arcs.length, 0);
  }
});

test("live resize preserves the attempt, mode effects and motion eligibility", async () => {
  const open = await launch();
  const { motion, win, workers, arcs, frames } = open();
  const busy = { phase: "connecting", mode: "fast", authenticated: true };
  motion.update(busy);
  const progress = view();
  motion.play(progress);
  workers[0].onmessage({ data: "playing" });
  workers[0].onmessage({ data: "done" });
  win.devicePixelRatio = 1.5;
  for (let i = 0; i < 12; i++) {
    win.time += 75;
    win.innerWidth = i % 2 ? 500 : 1400;
    win.dispatchEvent(new Event("resize"));
    frames.shift()(win.time);
    assert.equal(workers[0].data.width, win.innerWidth * 1.5);
  }
  assert.equal(workers.length, 1);
  assert.ok(motion.enabled && "waiting" in progress.dialog.dataset);
  assert.ok(!workers[0].stopped && !progress.signal.aborted);
  progress.close();
  for (const mode of ["mixnet", "fast"]) {
    motion.update({ ...busy, mode }, { ...ready, mode: mode === "mixnet" ? "fast" : "mixnet" });
    const worker = workers.at(-1);
    const arc = arcs.at(-1);
    win.innerWidth = 960;
    win.dispatchEvent(new Event("resize"));
    assert.equal(worker.data.width, 1440);
    assert.ok(!arc.removed && !worker.stopped);
    worker.onmessage({ data: "done" });
    assert.ok(arc.removed && worker.stopped);
  }
});

test("Skip, Escape and disable stop rendering but not login; disable reaches every window", async () => {
  for (const action of ["#nym-skip", "Escape", "#nym-disable"]) {
    const profile = new Map();
    const open = await launch(profile);
    const { motion, win, workers, prefs } = open();
    const sibling = open();
    const progress = view();
    const ready = motion.play(progress);
    assert.equal(progress.dialog.querySelector(".nym-skip").hidden, false);
    if (action === "Escape") win.dispatchEvent(Object.assign(new Event("keydown"), { key: action }));
    else progress.dialog.querySelector(action).dispatchEvent(new Event("click"));
    assert.ok(workers[0].stopped && !progress.signal.aborted);
    assert.equal(sibling.motion.enabled, action !== "#nym-disable");
    assert.equal(profile.has(enabled), action === "#nym-disable");
    ready();
    assert.ok(win.gURLBar.focused);
    prefs.setBoolPref(enabled, true);
    assert.ok(sibling.motion.enabled);
  }
});

test("software, reduced motion and background never start a worker; losing visibility stops it", async () => {
  const open = await launch();
  for (const options of [{ hardware: false }, { reduced: true }, { hidden: true }]) {
    const { motion, workers } = open(options);
    motion.play(view());
    assert.equal(workers.length, 0);
  }
  for (const action of ["deactivate", "TabSelect", "unload", "reduce", "navigation", "static"]) {
    const { motion, workers, win, media } = open();
    const progress = view();
    motion.play(progress);
    if (action === "navigation") progress.close();
    else if (action === "static") workers[0].onmessage({ data: "static" });
    else if (action === "reduce") {
      media.matches = true;
      media.dispatchEvent(new Event("change"));
    } else win.dispatchEvent(new Event(action));
    assert.ok(workers[0].stopped);
    workers[0].onmessage({ data: "playing" });
    assert.equal(progress.dialog.querySelector("canvas").hidden, true);
  }
});

function home() {
  const window = new EventTarget();
  let root, time = 0, created = 0;
  const document = Object.assign(new EventTarget(), {
    body: { prepend(node) { root = node; } },
    createElement() {
      created++;
      return {
        children: [], style: {}, dataset: {}, animations: [],
        setAttribute() {}, append(node) { this.children.push(node); },
        remove() { if (root === this) root = null; },
        animate(frames, options) { this.animations.push(options); return {}; },
      };
    },
  });
  vm.runInNewContext(wallpaper, { window, document, performance: { now: () => time } });
  return {
    get layers() { return root?.children[0].children ?? []; },
    get created() { return created; },
    send(type, detail) { window.dispatchEvent(Object.assign(new Event(type), { detail })); },
    hide(hidden, at) {
      time = at;
      document.hidden = hidden;
      document.dispatchEvent(new Event("visibilitychange"));
    },
  };
}

const ready = { phase: "connected", mode: "mixnet", change: "connect", authenticated: true };

test("software, low memory, low core count, reduced motion and opt-out allocate no scene or worker", async () => {
  const windowUtils = { layerManagerType: "WebRender Layer Compositor" };
  for (const [cores, ram, options, on] of [
    [8, 16, { hardware: false }, true], [8, 4, {}, true], [2, 8, {}, true],
    [8, 16, { reduced: true }, true], [8, 16, {}, false],
    [8, 4, { windowUtils }, true], [2, 8, { windowUtils }, true],
    [8, 16, { windowUtils, reduced: true }, true], [8, 16, { windowUtils }, false],
  ]) {
    const open = await launch(new Map([[enabled, on]]), cores, ram);
    const { motion, frames, workers } = open(options);
    const page = home();
    motion.play(view());
    motion.update(ready);
    page.send("NymSky", motion.scene);
    page.send("NymState", ready);
    assert.equal(motion.enabled, false);
    assert.equal(page.created + workers.length + frames.length, 0);
  }
});

test("live reduced motion and opt-out remove the sky; sustained home frame misses stop every window", async () => {
  const open = await launch();
  const { motion, media, win, frames, prefs } = open();
  const sibling = open();
  const page = home();
  win.addEventListener("NymMotionChange", () => page.send("NymSky", motion.scene));
  motion.update(ready);
  page.send("NymState", ready);
  assert.ok(page.layers.length);
  for (const reduced of [true, false]) {
    media.matches = reduced;
    media.dispatchEvent(new Event("change"));
    assert.equal(page.layers.length === 0, reduced);
  }
  prefs.setBoolPref(enabled, false);
  assert.equal(page.layers.length + frames.length, 0);
  prefs.setBoolPref(enabled, true);
  assert.ok(page.layers.length);
  for (let i = 0; i < 9; i++) frames.shift()(i * 55);
  assert.equal(page.layers.length + frames.length, 0);
  assert.equal(sibling.motion.enabled, false);
});

test("verified arrivals share sky phase; hidden tabs stop and never replay an expired strike", async () => {
  const open = await launch();
  const { motion, win } = open();
  const page = home();
  function show() {
    page.send("NymSky", motion.scene);
    page.send("NymState", ready);
  }
  const names = () => page.layers.map(node => node.style.backgroundImage ?? "").join();
  motion.update(ready);
  show();
  assert.match(names(), /entry-bolt/);
  const bends = page.layers.filter(node => /sky-river/.test(node.style.backgroundImage));
  assert.equal(bends.length, 16);
  assert.equal(bends[15].animations[0].delay - bends[0].animations[0].delay, 1640);
  page.hide(true, 20);
  assert.equal(page.layers.length, 0);
  win.time = 11000;
  const sibling = open();
  sibling.win.time = win.time;
  sibling.motion.update(ready);
  assert.equal(sibling.motion.scene.age, 11000);
  page.hide(false, win.time);
  assert.doesNotMatch(names(), /bolt|river/);
  assert.equal(page.layers[0].animations[0].delay, -11000);
  const busy = { ...ready, phase: "connecting" };
  motion.update(busy, ready);
  page.send("NymState", busy);
  assert.equal(page.layers.length, 0);
  motion.update({ ...busy, phase: "offline", error: "No exit" }, busy);
  assert.equal(motion.scene.strike, "entry");
  motion.update({ ...ready, change: "exit" }, busy);
  show();
  assert.match(names(), /exit-bolt/);
  assert.equal(motion.scene.age, 11000);
  win.time += 500;
  motion.update({ ...ready, change: "exit" }, busy);
  show();
  assert.doesNotMatch(names(), /bolt/);
  motion.update({ ...ready, mode: "fast", change: "mode" }, busy);
  show();
  assert.match(names(), /arch/);
  motion.update({ ...ready, change: "mode" }, busy);
  show();
  assert.doesNotMatch(names(), /bolt/);
  assert.ok(page.layers.some(node => node.children.some(item => /points/.test(item.style.backgroundImage))));
});

function renderer() {
  const frames = [], sizes = [], messages = [];
  const flow = [];
  let now = 0;
  const gl = new Proxy({
    getProgramParameter: () => true,
    getUniformLocation: (_, name) => name,
    uniform1f(name, value) {
      if (name === "flow") flow.push(value);
    },
    FRAMEBUFFER_COMPLETE: 1,
    checkFramebufferStatus: () => 1,
    viewport() {},
  }, { get: (target, key) => target[key] ?? (() => {}) });
  function start(short, options) {
    const context = vm.createContext({
      performance: { now: () => now },
      requestAnimationFrame: fn => frames.push(time => { now = time; fn(now); }),
      cancelAnimationFrame: () => frames.pop(),
      close: () => messages.push("closed"),
      postMessage: message => messages.push(message),
    });
    vm.runInContext(worker, context);
    const surface = {
      getContext: () => gl, addEventListener() {},
      set width(w) { sizes.push(w); },
      get width() { return sizes.at(-1); },
    };
    context.onmessage({ data: { short, point: [.5, .5], surface, ...options } });
    return data => context.onmessage({ data });
  }
  return { start, frames, sizes, messages, flow };
}

test("live cuts sustain motion for minutes and fold from the current frame only on verification", () => {
  for (const short of [false, true]) {
    const { start, frames, messages, flow } = renderer();
    const send = start(short, { sustain: true });
    let time = 0;
    const tick = () => frames.shift()(time += 1000/60);
    for (let i = 0; i < 120*60; i++) tick();
    assert.deepEqual(messages, ["playing", "done"]);
    const wait = flow.filter(t => t > 0);
    assert.equal(wait.length, Math.ceil((120 - (short ? .82 : 7.63))*60) - 1);
    assert.ok(wait.every((t, i) => !i || Math.abs(t - wait[i-1] - 1/60) < 1e-9));
    assert.ok(wait.at(-1) > 112);
    send({ target: .46 });
    for (let i = 0; frames.length && i < 140; i++) tick();
    assert.equal(flow.at(-1), wait.at(-1));
    assert.deepEqual(messages, ["playing", "done", "landed"]);
    assert.equal(frames.length, 0);
  }
});

test("resizing reuses the scene and retargets the fold without restarting its clock", () => {
  for (const short of [false, true]) {
    const { start, frames, sizes, messages, flow } = renderer();
    const send = start(short, { sustain: true, width: 500 });
    let time = 0;
    const tick = () => frames.shift()(time += 16);
    while (time < 8000) tick();
    for (let i = 0; i < 60; i++) {
      send({ width: i % 2 ? 1400 : 900 });
      tick();
    }
    assert.deepEqual(sizes, [960]);
    for (let i = 0; i < 70; i++) tick();
    assert.deepEqual(sizes, [960, 1920]);
    assert.ok(flow.at(-1) > flow.at(-2));
    send({ target: .47 });
    const landing = time;
    while (frames.length && time - landing < 2300) {
      send({ width: 550, target: .41 });
      tick();
    }
    assert.deepEqual(messages, ["playing", "done", "landed"]);
    assert.deepEqual(sizes, [960, 1920, 960]);
    assert.ok(time - landing < (short ? 800 : 2180));
  }
});

test("resize stalls can lower quality but only sustained misses after settling force static", () => {
  const { start, frames, sizes, messages } = renderer();
  const send = start(false, { sustain: true, width: 1920 });
  let time = 0;
  for (let i = 0; i < 40; i++) {
    send({ width: 1600 + i });
    frames.shift()(time += 60);
  }
  assert.deepEqual(sizes, [1920, 960, 576]);
  assert.deepEqual(messages, ["playing"]);
  for (let i = 0; i < 25 && frames.length; i++) frames.shift()(time += 60);
  assert.deepEqual(messages, ["playing", "static"]);
});

test("high-refresh waits back off only under sustained load and recover at display pace", () => {
  for (const hz of [90, 120, 144, 165, 240]) {
    const { start, frames, sizes, flow, messages } = renderer();
    const send = start(false, { sustain: true, width: 1920 });
    let time = 0;
    const tick = (gap = 1000/hz) => frames.shift()(time += gap);
    for (let i = 0; i < 10*hz; i++) tick();
    assert.deepEqual(messages, ["playing", "done"]);
    assert.equal(flow.length, 10*hz);
    assert.deepEqual(sizes, [1920]);
    for (let i = 0; i < 4; i++) tick(25);
    assert.deepEqual(sizes, [1920, 960]);
    const medium = flow.length;
    for (let i = 0; i < hz; i++) tick();
    assert.equal(flow.length - medium, hz);
    for (let i = 0; i < 4; i++) tick(25);
    assert.deepEqual(sizes, [1920, 960, 576]);
    for (let i = 0; i < 4; i++) tick(25);
    const low = flow.length;
    for (let i = 0; i < hz; i++) tick();
    assert.ok(flow.length - low >= 25 && flow.length - low <= 32);
    for (let i = 0; i < 2*hz; i++) tick();
    const recovered = flow.length;
    for (let i = 0; i < hz; i++) tick();
    assert.equal(flow.length - recovered, hz);
    for (let i = 0; i < 4; i++) tick(25);
    send({ target: .46 });
    const landing = flow.length;
    for (let i = 0; i < hz; i++) tick();
    assert.equal(flow.length - landing, hz);
    send("stop");
  }
});

test("sustained waits still stop on Skip or persistent frame misses", () => {
  for (const skip of [true, false]) {
    const { start, frames, messages } = renderer();
    const send = start(false, { sustain: true });
    frames.shift()(0);
    frames.shift()(8000);
    assert.equal(messages.at(-1), "done");
    if (skip) send("stop");
    else for (let i = 1; frames.length && i <= 9; i++) frames.shift()(8000+i*50);
    assert.equal(messages.at(-1), skip ? "closed" : "static");
    assert.equal(frames.length, 0);
  }
});

test("worker follows 144 Hz timestamps, downshifts on sustained misses and finally stops", () => {
  const { start, frames, sizes, messages } = renderer();
  start(true);
  let time = 0;
  for (let i = 0; i < 108; i++) frames.shift()(time += 1000/144);
  assert.deepEqual(messages, ["playing"]);
  assert.deepEqual(sizes, [960]);
  for (let i = 0; i < 4; i++) frames.shift()(time += 14);
  assert.deepEqual(sizes, [960, 576]);
  assert.deepEqual(messages, ["playing"]);
  frames.shift()(time += 100);
  assert.deepEqual(messages, ["playing", "done"]);
  assert.equal(frames.length, 0);
  start(false);
  for (let i = 0; i < 9; i++) frames.shift()(i*50);
  assert.equal(messages.at(-1), "static");
  assert.equal(frames.length, 0);
});

test("full and short cuts rest until ready, then land on the real address bar", () => {
  for (const short of [false, true]) {
    const { start, frames, sizes, messages } = renderer();
    const send = start(short, { width: 1920 });
    let n = 0;
    const tick = () => frames.shift()(n++ * 1000/144);
    while (frames.length && n < 1200) tick();
    assert.equal(n, Math.ceil(144 * (short ? .82 : 7.63)) + 1);
    assert.deepEqual(sizes, [1920]);
    assert.deepEqual(messages, ["playing", "done"]);
    send({ target: .46 });
    const startFrame = n;
    while (frames.length && n < 1600) tick();
    assert.equal(n - startFrame, Math.ceil(144 * (short ? .78 : 2.16)));
    assert.equal(messages.at(-1), "landed");
    send("stop");
    assert.equal(messages.at(-1), "closed");
  }
});

test("Fast and Mixnet use separate timelines and early interruption cancels pending frames", () => {
  for (const mode of ["fast", "mixnet"]) {
    const { start, frames, messages } = renderer();
    const stop = start(false, { mode });
    frames.shift()(0);
    stop("stop");
    assert.equal(frames.length, 0);
    assert.deepEqual(messages, ["playing", "closed"]);
    start(false, { mode });
    let n = 0;
    while (frames.length && n < 300) frames.shift()(n++ * 1000/60);
    assert.equal(n, Math.ceil(60 * (mode === "fast" ? 1.01 : 4.52)) + 1);
    assert.equal(messages.at(-1), "done");
  }
});
