import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../browser/NymMotion.sys.mjs", import.meta.url), "utf8");
const worker = await readFile(new URL("../browser/connection-worker.js", import.meta.url), "utf8");
const enabled = "nym.animations.enabled";
const seen = "nym.animations.hasConnected";

function view() {
  const events = new AbortController();
  const elements = new Map();
  const dialog = {
    dataset: {},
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

async function launch(profile = new Map()) {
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
  const module = new vm.SourceTextModule(source, { context: vm.createContext({ Services: { prefs, obs } }) });
  await module.link(() => {});
  await module.evaluate();
  return function open({ hardware = true, reduced = false, hidden = false } = {}) {
    const workers = [], ripples = [], arcs = [];
    const media = Object.assign(new EventTarget(), { matches: reduced });
    const win = Object.assign(new EventTarget(), {
      Event, AbortController, matchMedia: () => media,
      windowUtils: { layerManagerType: hardware ? "WebRender" : "WebRender (Software)" },
      document: Object.assign(new EventTarget(), {
        hidden, hasFocus: () => true, documentElement: { toggleAttribute() {} },
        getElementById: id => id === "tabbrowser-tabbox" ? { append: arc => arcs.push(arc) } :
          { animate: (_, opts) => { ripples.push(opts); return { cancel() {} }; } },
        createElementNS: () => ({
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
        postMessage(data) { this.data = data; }
        terminate() { this.stopped = true; }
      },
    });
    const motion = new module.namespace.Motion(win);
    return { motion, win, workers, ripples, arcs, prefs, media };
  };
}

test("only ready consumes first use; another window shares the launch but replay does not", async () => {
  const profile = new Map();
  const open = await launch(profile);
  const { motion, win, workers } = open();
  const first = view();
  motion.play(first);
  assert.equal(workers[0].data.short, false);
  motion.update({ phase: "offline", error: "failed" });
  assert.ok(workers[0].stopped);
  assert.equal(profile.has(seen), false);
  first.close();
  const next = view();
  const ready = motion.play(next);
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
  again.workers[0].onmessage({ data: "done" });
  assert.ok(again.win.preview.signal.aborted && !again.win.gURLBar.focused);
  const quick = view();
  const finish = again.motion.play(quick);
  assert.equal(again.workers[1].data.short, true);
  finish();
  assert.ok(quick.signal.aborted && again.workers[1].stopped);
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
      assert.equal(arc.animation.direction, mode === "fast" ? "normal" : "reverse");
      assert.ok(!arc.removed);
      if (action === "keydown") win.dispatchEvent(new Event(action));
      else if (action === "disable") prefs.setBoolPref(enabled, false);
      else motion.update({ phase: action, mode }, { phase: "connecting", mode });
      assert.ok(arc.removed);
    }
    start(motion, mode);
    assert.equal(arcs.length, 4);
    assert.equal(workers.length + ripples.length, 0);
    prefs.setBoolPref(enabled, true);
  }
  for (const options of [{ hardware: false }, { reduced: true }, { hidden: true }]) {
    const { motion, arcs } = open(options);
    start(motion, "fast");
    assert.equal(arcs.length, 0);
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

test("worker follows 144 Hz timestamps, downshifts on sustained misses and finally stops", () => {
  const frames = [], sizes = [], messages = [];
  const gl = new Proxy({
    getProgramParameter: () => true,
    viewport: (x, y, width) => sizes.push(width),
  }, { get: (target, key) => target[key] ?? (() => {}) });
  function start(short) {
    const context = vm.createContext({
      requestAnimationFrame: fn => frames.push(fn),
      postMessage: message => messages.push(message),
    });
    vm.runInContext(worker, context);
    const surface = { getContext: () => gl, addEventListener() {} };
    context.onmessage({ data: { short, point: [.5, .5], surface } });
  }
  start(true);
  let time = 0;
  for (let i = 0; i < 144; i++) frames.shift()(time += 1000/144);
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
