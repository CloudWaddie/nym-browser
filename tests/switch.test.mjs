import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../browser/Nym.sys.mjs", import.meta.url), "utf8");
const elapsed = await readFile(new URL("../browser/elapsed.js", import.meta.url), "utf8");
const win = { document: { hasFocus: () => true }, gBrowser: { selectedBrowser: { browsingContext: {} } } };

async function browser({ signed = false, nativeRelease = false, os = "Linux", profile = {}, launchError } = {}) {
  const clients = [];
  const addresses = [];
  const prompts = [];
  const updates = [];
  const timers = new Map();
  const observers = {};
  const alerts = [];
  const vaultCalls = [];
  const login = {
    path: "/profile/nym-login.age",
    append(name) { assert.equal(name, "nym-login.age"); },
    exists: () => profile.login !== undefined,
    isFile: () => true,
    isSymlink: () => false,
    get fileSize() { return profile.login.length; },
    remove() {
      if (profile.readOnly) throw new Error();
      delete profile.login;
    },
  };
  const root = {
    path: "/bundle",
    clone: () => ({
      append(name) { this.name = name; },
      exists() { return (signed && this.name === "release.json") || (nativeRelease && this.name === "nym-release.json"); },
      isFile: () => true,
      isSymlink: () => false,
    }),
  };
  root.parent = { parent: root };
  const bin = { path: "/bundle/Browser", parent: root, clone: root.clone };
  const settings = new Map();
  const prefs = {
    clearUserPref(key) { settings.delete(key); },
    getStringPref: (key, fallback) => settings.get(key) ?? fallback,
    setStringPref: (key, value) => settings.set(key, value),
    unlockPref() {},
    lockPref() {},
    prefIsLocked: () => true,
    getDefaultBranch: () => prefs,
    setCharPref: (_, address) => addresses.push(address),
    getCharPref: () => addresses.at(-1),
  };
  const context = vm.createContext({
    ChromeUtils: { now: () => context.time ?? 0 },
    Ci: {},
    Cc: {
      "@mozilla.org/network/safe-file-output-stream;1": {
        createInstance: () => ({
          init(file, flags, mode) {
            assert.equal(file, login);
            assert.equal(mode, 0o600);
            if (profile.readOnly) throw new Error();
          },
          write(text) { this.text = text; return text.length; },
          QueryInterface() { return this; },
          finish() { profile.login = this.text; },
        }),
      },
    },
    IOUtils: { readUTF8: async () => profile.login },
    Services: {
      appinfo: { OS: os },
      prefs,
      prompt: { confirm: () => true, alert: (...args) => alerts.push(args), promptPassword(_win, _title, _text, phrase) {
        prompts.push(true);
        phrase.value = Array(24).fill("fixture").join(" ");
        return true;
      } },
      dirsvc: { get: key => key === "ProfD" ? login : ({ parent: bin }) },
      obs: { addObserver(callback, key) { observers[key] = callback; }, notifyObservers() {} },
    },
  });
  const module = new vm.SourceTextModule(source, { context });
  const subprocess = new vm.SyntheticModule(["Subprocess"], function () {
    this.setExport("Subprocess", {
      call({ command, arguments: args, stderr }) {
        if (["seal-login", "unlock-login"].includes(args[0])) {
          const call = { command, args };
          vaultCalls.push(call);
          let chunks;
          return {
            stdin: {
              write(data) { call.data = data; },
              close() {
                const expected = args[0] === "seal-login" ? dummyCode : ciphertext;
                call.ok = call.data === dummyPassword + "\n" + expected;
                chunks = call.ok ? (args[0] === "seal-login" ? ciphertext : dummyCode).match(/.{1,16}/gs) : [];
              },
            },
            stdout: { readString: async () => { await profile.gate; return chunks.shift() || ""; } },
            wait: async () => ({ exitCode: call.ok ? 0 : 1 }),
            kill: async () => {},
          };
        }
        if (args[1] === "/bundle/update.py" || args[0] === "update") {
          const update = {
            command, args,
            stdout: { readString: () => new Promise(resolve => {
              update.finish = (result, exitCode = 0) => {
                update.exitCode = exitCode;
                resolve(JSON.stringify(result));
              };
            }) },
            wait: async () => ({ exitCode: update.exitCode }),
            kill: async () => { update.killed = true; },
          };
          updates.push(update);
          return update;
        }
        if (launchError) throw launchError;
        const client = {
          command,
          mode: args.at(-1),
          args,
          stderrReads: 0,
          stderr: stderr === "pipe" ? {
            async read() {
              if (++client.stderrReads > 2) return new ArrayBuffer(0);
              return new TextEncoder().encode("private diagnostic\n").buffer;
            },
          } : undefined,
          stdin: {
            close: () => { client.closed = true; },
            write: code => { client.received = code; },
          },
          stdout: { readString: () => new Promise(resolve => {
            client.send = message => resolve(JSON.stringify(message) + "\n");
            client.chunk = resolve;
          }) },
        };
        clients.push(client);
        return client;
      },
    });
  }, { context });
  await module.link(specifier => {
    if (specifier === "resource://gre/modules/Subprocess.sys.mjs") {
      return subprocess;
    }
    assert.equal(specifier, "resource://gre/modules/Timer.sys.mjs");
    return new vm.SyntheticModule(["setTimeout", "clearTimeout"], function () {
      this.setExport("setTimeout", (callback, delay) => {
        timers.set(callback, delay);
        return callback;
      });
      this.setExport("clearTimeout", id => timers.delete(id));
    }, { context });
  });
  await module.evaluate();
  const states = [];
  const controller = module.namespace.Nym;
  controller.subscribe(state => states.push(state));
  return { controller, clients, addresses, states, prompts, updates, timers, context,
    profile, vaultCalls, alerts, settings, quit: observers["quit-application-granted"] };
}

const tick = () => new Promise(resolve => setImmediate(resolve));

async function login(client) {
  client.send({ account: true });
  await tick();
  assert.equal(client.received, Array(24).fill("fixture").join(" ") + "\n");
  client.send({ authenticated: true });
  await tick();
}

async function connect({ controller, clients }, mode) {
  controller.connect(mode, win);
  await tick();
  const client = clients.at(-1);
  await login(client);
  client.send({ ready: `file:///tmp/nym-${mode}/socks`, endpoints: { exit: mode } });
  await tick();
}

async function openLog({ context, controller }) {
  const messages = await readFile(new URL("../browser/settings.ftl", import.meta.url), "utf8");
  const labels = new Map([...messages.matchAll(/^(nym-log-[\w-]+) = (.+)$/gm)].map(([, key, text]) => [key, text]));
  const window = new EventTarget();
  window.setInterval = callback => window.refresh = callback;
  window.clearInterval = () => { window.refresh = null; };
  const document = new EventTarget();
  const fields = {
    "connection-log": { getButton: id => fields[id] },
    extra1: {}, extra2: {}, empty: {}, history: {}, waiting: {},
    feedback: { removeAttribute() {} },
    events: { replaceChildren(...nodes) { this.lines = nodes.map(node => node.textContent); } },
  };
  const clipboard = [];
  context.Cc["@mozilla.org/widget/clipboardhelper;1"] = {
    getService: () => ({ copyString: value => clipboard.push(value) }),
  };
  document.getElementById = id => fields[id];
  document.createElementNS = () => ({});
  document.l10n = {
    setAttributes(element, id) { element.label = id; },
    async formatValues(keys) {
      await document.pending;
      return keys.map(({ id }) => {
        assert.ok(labels.has(id), `Missing localized message for ${id}`);
        return labels.get(id);
      });
    },
  };
  Object.assign(context, { window, document });
  context.ChromeUtils.importESModule = () => ({ Nym: controller });
  vm.runInContext(await readFile(new URL("../browser/connection-log.js", import.meta.url), "utf8"), context);
  window.dispatchEvent(new Event("DOMContentLoaded"));
  return {
    fields, document, clipboard, window,
    copy: () => document.dispatchEvent(new Event("dialogextra1")),
    clear: () => document.dispatchEvent(new Event("dialogextra2")),
  };
}

test("only fixed connection messages reach the dialog and clipboard across retries", async () => {
  const app = await browser();
  const { controller, clients, states, addresses } = app;
  const log = await openLog(app);
  const raw = "fixture private-key /home/example https://example.invalid 192.0.2.33\nstack";
  const attempt = controller.connect("mixnet", win);
  await tick();
  await login(clients[0]);
  for (const message of [
    { progress: raw }, { progress: "__proto__" }, { progress: ["setup"] },
    { progress: "selected", gateway: raw }, { error: "bandwidth_fetch", detail: raw },
  ]) {
    clients[0].send(message);
    await tick();
  }
  await attempt;
  assert.equal(states.at(-1).errorKind, "bandwidth");
  assert.equal(addresses.at(-1), "file:///dev/null");
  controller.disconnect();
  assert.deepEqual(log.fields.events.lines, [
    "+0.0s [NOTICE] (mixnet) Connecting to Mixnet",
    "+0.0s [INFO] (checking) Checking NymVPN access.",
    "+0.0s [INFO] (authenticated) NymVPN login confirmed.",
    "+0.0s [INFO] (preparing) Checking bandwidth and loading the gateway list.",
    "+0.0s [INFO] (selected) Selected an entry and exit.",
    "+0.0s [ERR] (error-bandwidth_fetch) Couldn’t fetch bandwidth credentials.",
  ]);
  assert.deepEqual(log.clipboard, []);
  log.copy();
  assert.equal(log.clipboard[0], log.fields.events.lines.join("\n"));
  assert.equal(log.fields.feedback.label, "nym-log-copied");
  controller.connect("fast", win);
  await tick();
  await login(clients[1]);
  for (const progress of ["automatic", "setup", "verifying"]) {
    clients[1].send({ progress, raw });
    await tick();
    assert.equal(addresses.at(-1), "file:///dev/null");
  }
  clients[1].send({
    ready: "file:///tmp/nym-private/socks",
    endpoints: { entry: { id: raw, country: "NZ" }, exit: { id: raw, city: raw } },
  });
  await tick();
  controller.disconnect();
  await tick();
  assert.equal(log.clipboard.length, 1);
  log.copy();
  assert.equal(log.clipboard[1], log.fields.events.lines.join("\n"));
  assert.deepEqual(log.fields.events.lines.slice(6), [
    "+0.0s [NOTICE] (fast) Connecting to Fast",
    "+0.0s [INFO] (checking) Checking NymVPN access.",
    "+0.0s [INFO] (authenticated) NymVPN login confirmed.",
    "+0.0s [INFO] (preparing) Checking bandwidth and loading the gateway list.",
    "+0.0s [INFO] (automatic) Using automatic gateway selection.",
    "+0.0s [INFO] (setup) Bandwidth available. Setting up the route.",
    "+0.0s [INFO] (verifying) Route established. Verifying the connection.",
    "+0.0s [NOTICE] (connected) Connection verified. Browsing enabled.",
    "+0.0s [NOTICE] (disconnected) Disconnected. Browsing blocked.",
  ]);
  for (const error of [raw, "constructor", ["bandwidth_storage"], { data: raw }]) {
    const retry = controller.connect("fast", win);
    await tick();
    clients.at(-1).send({ error });
    await retry;
    await tick();
    assert.equal(log.fields.events.lines.at(-1), "+0.0s [ERR] (error-unavailable) Connection failed. Browsing blocked.");
  }
  log.copy();
  assert.doesNotMatch(log.clipboard.join("\n"), /fixture|private|example|192\.0|NZ|constructor|stack|tmp/);
  assert.ok(!states.some(state => "log" in state));
  log.clear();
  assert.deepEqual(log.fields.events.lines, []);
  assert.equal(log.fields.extra1.disabled, true);
  log.copy();
  assert.equal(log.clipboard.length, 3);
});

test("a stalled route reports only time since real milestones, clears on failure and stops on close", async () => {
  const app = await browser();
  app.context.time = 777123;
  const log = await openLog(app);
  const pending = app.controller.connect("mixnet", win);
  await tick();
  const client = app.clients[0];
  await login(client);
  app.context.time += 1250;
  client.send({ progress: "mixnet_connecting", host: "example.invalid" });
  await tick();
  const lines = log.fields.events.lines;
  assert.match(lines.at(-1), /^\+1\.3s \[INFO\] \(mixnet_connecting\)/);
  app.context.time += 5200;
  log.window.refresh();
  assert.equal(log.fields.waiting.textContent, "[INFO] Waiting 5s since (mixnet_connecting)");
  log.copy();
  assert.equal(log.clipboard[0], [...lines, log.fields.waiting.textContent].join("\n"));
  assert.doesNotMatch(log.clipboard[0], /example|777123/);
  app.context.time += 50000000;
  log.window.refresh();
  assert.match(log.fields.waiting.textContent, /9999s/);
  client.send({ progress: "gateway_timeout" });
  await tick();
  assert.equal(log.fields.waiting.textContent, "");
  assert.match(log.fields.events.lines.at(-1), /^\+9999\.0s \[WARN\] \(gateway_timeout\)/);
  client.send({ error: "gateway" });
  await pending;
  await tick();
  assert.equal(log.window.refresh, null);
  assert.match(log.fields.events.lines.at(-1), /\[ERR\] \(error-gateway\)/);
  app.controller.connect("fast", win);
  await tick();
  await login(app.clients[1]);
  assert.match(log.fields.events.lines.at(-1), /^\+0\.0s/);
  log.window.dispatchEvent(new Event("unload"));
  assert.equal(log.window.refresh, null);
  const last = log.fields.events.lines;
  app.clients[1].send({ progress: "fast_registered" });
  await tick();
  assert.equal(log.fields.events.lines, last);
  assert.equal(app.states.at(-1).phase, "connecting");
  app.controller.disconnect();
});

test("connection log is bounded and logout invalidates even pending translations", async () => {
  const app = await browser();
  const { controller, quit } = app;
  for (let i = 0; i < 12; i++) {
    await connect(app, "mixnet");
    controller.disconnect();
  }
  const log = await openLog(app);
  await tick();
  assert.equal(log.fields.events.lines.length, 64);
  const gate = Promise.withResolvers();
  log.document.pending = gate.promise;
  await connect(app, "fast");
  controller.logout();
  gate.resolve();
  await tick();
  assert.deepEqual(log.fields.events.lines, []);
  log.copy();
  assert.deepEqual(log.clipboard, []);
  await connect(app, "fast");
  assert.ok(log.fields.events.lines.length);
  quit();
  assert.deepEqual(log.fields.events.lines, []);
});

test("Windows sign-in distinguishes launch, first reply and form failures without exposing details", async () => {
  const detail = "private installation path";
  for (const [failure, kind] of [
    ["launch", "login_start"], ["eof", "login_reply"], ["malformed", "login_reply"],
    ["error", "login_reply"], ["form", "login_form"],
  ]) {
    const app = await browser({ os: "WINNT", launchError: failure === "launch" ? Error(detail) : null });
    const log = await openLog(app);
    const { window } = loginWindow();
    window.NymLogin.request = () => { throw Error(detail); };
    const pending = app.controller.connect("mixnet", window);
    await tick();
    const [client] = app.clients;
    if (failure === "form") client.chunk('{"account": true}\r\n');
    if (failure === "eof") client.chunk("");
    if (failure === "malformed") client.chunk(detail + "\r\n");
    if (failure === "error") client.send({ error: "unavailable" });
    await pending;
    await tick();
    const state = app.states.at(-1);
    assert.equal(state.errorKind, kind);
    assert.equal(state.phase, "offline");
    assert.equal(state.authenticated, false);
    assert.equal(client?.received, undefined);
    assert.ok(!client || client.closed);
    assert.ok(app.addresses.every(address => address === "\\\\.\\pipe\\"));
    log.copy();
    assert.equal(log.fields.events.lines.length, 2);
    assert.ok(log.clipboard[0].includes(`(error-${kind})`));
    assert.doesNotMatch(state.error + log.clipboard[0], /private installation path|route|Checking NymVPN access/);
  }
});

test("Windows first-click cancellation and focus loss are not login failures", async () => {
  for (const focused of [true, false]) {
    const app = await browser({ os: "WINNT" });
    const { window, resolve } = loginWindow();
    window.document = { hasFocus: () => focused };
    const pending = app.controller.connect("mixnet", window);
    await tick();
    app.clients[0].chunk('{"account": true}\r\n');
    await tick();
    assert.equal(!!window.NymLogin.options, focused);
    resolve(null);
    await pending;
    assert.equal(app.states.at(-1).error, undefined);
    assert.equal(app.clients[0].received, undefined);
    assert.equal(app.addresses.at(-1), "\\\\.\\pipe\\");
  }
});

test("Windows gives the supervisor a separate stderr pipe and discards it outside the login protocol", async () => {
  const app = await browser({ os: "WINNT" });
  const log = await openLog(app);
  const { window, resolve } = loginWindow();
  const pending = app.controller.connect("fast", window);
  await tick();
  const [client] = app.clients;
  assert.equal(client.stderrReads, 3);
  client.chunk('{"account": true}\r\n');
  await tick();
  assert.ok(window.NymLogin.options);
  assert.equal(client.received, undefined);
  resolve(null);
  await pending;
  await tick();
  log.copy();
  assert.doesNotMatch(log.clipboard[0], /private diagnostic|error-/);
  assert.equal(app.addresses.at(-1), "\\\\.\\pipe\\");
});

test("native launchers accept only the authenticated endpoint for their platform", async () => {
  const pipe = "\\\\.\\pipe\\nym-" + "a".repeat(32);
  const socket = "file:///tmp/nym-session/socks";
  for (const [os, helper, ready, blocked] of [
    ["WINNT", "/bundle/Browser\\network\\nym-route\\nym-route.exe", pipe, "\\\\.\\pipe\\"],
    ["Darwin", "/bundle/Resources/network/nym-route/nym-route", socket, "file:///dev/null"],
  ]) {
    const { controller, clients, addresses, states, updates } = await browser({ signed: true, os });
    const pending = controller.connect("fast", win);
    await tick();
    const client = clients[0];
    assert.equal(client.command, helper);
    assert.deepEqual([...client.args], ["fast"]);
    client.send({ ready });
    await tick();
    assert.equal(addresses.at(-1), blocked);
    await login(client);
    for (const invalid of ["127.0.0.1", ready === pipe ? socket : pipe, ready + "/other"]) {
      client.send({ ready: invalid });
      await tick();
      assert.equal(addresses.at(-1), blocked);
    }
    client.send({ ready });
    await tick();
    assert.equal(addresses.at(-1), ready);
    assert.equal(states.at(-1).update.status, "unsupported");
    assert.equal(updates.length, 0);
    controller.disconnect();
    client.send({ error: "unavailable" });
    await pending;
    assert.equal(addresses.at(-1), blocked);
  }
});

async function updateSettings({ controller, context }) {
  const settings = {};
  context.ChromeUtils.importESModule = () => ({ Nym: controller });
  const source = await readFile(new URL("../browser/settings.mjs", import.meta.url), "utf8");
  const module = new vm.SourceTextModule(source, { context });
  await module.link(() => new vm.SyntheticModule(["Preferences", "SettingGroupManager"], function () {
    this.setExport("Preferences", { addSetting(item) { settings[item.id] = item; } });
    this.setExport("SettingGroupManager", { registerGroups() {} });
  }, { context }));
  await module.evaluate();
  settings.nymStatus.setup(() => {});
  return {
    action: settings.nymUpdateAction,
    status: () => settings.nymUpdateStatus.getControlConfig({}).l10nId,
  };
}

test("signed native updates use only the verified helper endpoint and restart via the launcher", async () => {
  for (const [os, endpoint, launcher] of [
    ["WINNT", "\\\\.\\pipe\\nym-" + "a".repeat(32), "nym-browser.exe"],
    ["Darwin", "file:///tmp/nym-session/socks", "nym-browser"],
  ]) {
    const app = await browser({ os, nativeRelease: true });
    const { controller, clients, updates, timers, context } = app;
    const { action, status } = await updateSettings(app);
    const pending = controller.connect("fast", win);
    await tick();
    const client = clients[0];
    await login(client);
    await controller.update("check");
    assert.equal(updates.length, 0);
    client.send({ ready: endpoint, proxy_pid: 123 });
    await tick();
    assert.equal(updates[0].command, client.command);
    assert.deepEqual([...updates[0].args], ["update", "check", endpoint, "123"]);
    updates[0].finish({ status: "current", version: 6 });
    await tick();
    assert.equal(status(), "nym-update-current");
    assert.equal([...timers.values()][0], 21600000);
    action.onUserClick();
    await tick();
    updates[1].finish({ status: "available", version: 7 });
    await tick();
    action.onUserClick();
    await tick();
    assert.deepEqual([...updates[2].args], ["update", "stage", endpoint, "123"]);
    updates[2].finish({ status: "staged", version: 7 });
    await tick();
    controller.disconnect();
    assert.equal(status(), "nym-update-staged");
    assert.equal(action.visible(), true);
    assert.equal(action.getControlConfig({}).l10nId, "nym-restart");
    const calls = [];
    const bin = context.Services.dirsvc.get("XREExeF").parent;
    (os === "WINNT" ? bin.parent : bin).append = name => calls.push(name);
    context.Cc["@mozilla.org/process/util;1"] = { createInstance: () => ({
      init() {}, run(block, args) { calls.push(block, ...args); },
    }) };
    context.Ci.nsIAppStartup = { eAttemptQuit: 2 };
    context.Services.startup = { quit: mode => calls.push(mode) };
    action.onUserClick();
    assert.deepEqual(calls, [launcher, false, "--nym-restart", 2]);
    client.send({ error: "unavailable" });
    await pending;
  }
});

test("the app menu offers a signed update once and stages only on Download", async () => {
  const app = await browser({ signed: true });
  const notifications = new Map();
  const messages = [];
  const box = {
    async appendNotification(id, { label }) { messages.push([id, label]); },
  };
  app.context.Services.wm = { getMostRecentWindow: () => ({ gNotificationBox: box }) };
  const ui = new vm.SourceTextModule(
    await readFile(new URL("../browser/NymUpdateUI.sys.mjs", import.meta.url), "utf8"),
    { context: app.context }
  );
  await ui.link(() => new vm.SyntheticModule(["Nym", "AppMenuNotifications"], function () {
    this.setExport("Nym", app.controller);
    this.setExport("AppMenuNotifications", {
      showNotification(id, action, secondary, options) {
        notifications.set(id, { action, options });
      },
      removeNotification(id) { notifications.delete(id); },
    });
  }, { context: app.context }));
  await ui.evaluate();
  await connect(app, "mixnet");
  assert.equal(notifications.size, 0);
  app.updates[0].finish({ status: "available", version: 2 });
  await tick();
  assert.equal(notifications.get("update-available").options.dismissed, false);
  app.timers.keys().next().value();
  await tick();
  assert.equal(notifications.size, 0);
  app.updates[1].finish({ status: "available", version: 2 });
  await tick();
  const offer = notifications.get("update-available");
  assert.equal(offer.options.dismissed, true);
  assert.deepEqual(app.updates.map(item => item.args[2]), ["check", "check"]);
  offer.action.callback();
  await tick();
  assert.equal(app.updates[2].args[2], "stage");
  assert.ok(notifications.has("update-downloading"));
  app.updates[2].finish({ status: "staged", version: 2 });
  await tick();
  assert.equal(notifications.size, 0);
  assert.match(messages[0][1], /Restart Nym Browser/);
});

test("unsigned builds never run the updater or offer a manual check", async () => {
  const app = await browser();
  const { action, status } = await updateSettings(app);
  await connect(app, "fast");
  await app.controller.update("check");
  await app.controller.update("stage");
  assert.equal(status(), "nym-update-unsupported");
  assert.equal(action.visible(), false);
  assert.equal(app.updates.length, 0);
  assert.equal(app.timers.size, 0);
});

test("verified routes check automatically but only a click starts the download", async () => {
  const app = await browser({ signed: true });
  const { controller, clients, updates, timers, states } = app;
  const { action, status } = await updateSettings(app);
  assert.equal(status(), "nym-update-idle");
  assert.equal(action.visible(), false);
  controller.connect("mixnet", win);
  await tick();
  clients[0].send({ ready: "file:///tmp/nym-too-early/socks" });
  await tick();
  await login(clients[0]);
  clients[0].send({ ready: "http://localhost:9999" });
  await tick();
  await controller.update("check");
  assert.equal(updates.length, 0);
  const socket = "file:///tmp/nym-verified/socks";
  clients[0].send({ ready: socket, endpoints: { exit: "fixture-exit" } });
  await tick();
  assert.equal(updates[0].command, "/usr/bin/python3");
  assert.deepEqual([...updates[0].args], ["-I", "/bundle/update.py", "check", socket]);
  assert.equal(status(), "nym-update-checking");
  assert.equal(action.disabled(), true);
  await action.onUserClick();
  await controller.update("stage");
  assert.equal(updates.length, 1);
  updates[0].finish({ status: "available", version: 2 });
  await tick();
  assert.equal(status(), "nym-update-version");
  assert.equal(states.at(-1).update.version, 2);
  assert.equal(action.getControlConfig({}).l10nId, "nym-stage");
  assert.equal(updates.length, 1);
  assert.deepEqual([...timers.values()], [6 * 60 * 60 * 1000]);
  action.onUserClick();
  await tick();
  assert.equal(timers.size, 0);
  assert.equal(status(), "nym-update-staging");
  assert.deepEqual([...updates[1].args], ["-I", "/bundle/update.py", "stage", socket]);
  await controller.update("stage");
  assert.equal(updates.length, 2);
  updates[1].finish({ status: "staged", version: 2 });
  await tick();
  assert.equal(states.at(-1).endpoints.exit, "fixture-exit");
  assert.equal(status(), "nym-update-staged");
  assert.equal(action.visible(), false);
  controller.disconnect();
  assert.equal(status(), "nym-update-staged");
  await connect(app, "fast");
  assert.equal(states.at(-1).update.version, 2);
  assert.equal(timers.size, 0);
  assert.equal(updates.length, 2);
});

test("scheduled checks never download an offered update or retry a failed download", async () => {
  const app = await browser({ signed: true });
  const { controller, updates, timers } = app;
  await connect(app, "mixnet");
  updates[0].finish({ status: "available", version: 2 });
  await tick();
  const [check] = timers.keys();
  check();
  await tick();
  assert.equal(updates[1].args[2], "check");
  updates[1].finish({ status: "available", version: 2 });
  await tick();
  controller.update("stage");
  await tick();
  updates[2].finish({ status: "error" }, 1);
  await tick();
  assert.deepEqual([...timers.values()], [15 * 60 * 1000]);
  const [retry] = timers.keys();
  retry();
  await tick();
  assert.deepEqual(updates.map(update => update.args[2]), ["check", "check", "stage", "check"]);
});

test("periodic and manual checks share a single retry timer scoped to the route", async () => {
  const app = await browser({ signed: true });
  const { updates, timers, clients, states } = app;
  const { action, status } = await updateSettings(app);
  await connect(app, "fast");
  updates[0].finish({ status: "current", version: 1 });
  await tick();
  assert.equal(status(), "nym-update-current");
  assert.deepEqual([...timers.values()], [6 * 60 * 60 * 1000]);
  const [check] = timers.keys();
  check();
  await tick();
  assert.equal(updates.length, 2);
  updates[1].finish({ status: "current" }, 1);
  await tick();
  assert.equal(status(), "nym-update-error");
  assert.deepEqual([...timers.values()], [15 * 60 * 1000]);
  const [retry] = timers.keys();
  retry();
  await tick();
  updates[2].finish({ status: "current", version: 1 });
  await tick();
  assert.equal(action.visible(), true);
  assert.equal(action.disabled(), false);
  assert.equal(action.getControlConfig({}).l10nId, "nym-check");
  action.onUserClick();
  await tick();
  assert.equal(timers.size, 0);
  assert.equal(updates[3].args[2], "check");
  updates[3].finish({ status: "current", version: 1 });
  await tick();
  const [stale] = timers.keys();
  clients[0].send({ error: "tunnel" });
  await tick();
  assert.equal(timers.size, 0);
  stale();
  await tick();
  assert.equal(states.at(-1).phase, "offline");
  assert.equal(status(), "nym-update-idle");
  assert.equal(updates.length, 4);
});

test("mode changes cancel and drain old updates before using the new socket", async () => {
  const app = await browser({ signed: true });
  const { controller, states, timers, updates } = app;
  await connect(app, "mixnet");
  await connect(app, "fast");
  assert.ok(updates[0].killed);
  assert.equal(updates.length, 1);
  updates[0].finish({ status: "available", version: 2 });
  await tick();
  assert.equal(updates[1].args.at(-1), "file:///tmp/nym-fast/socks");
  assert.equal(states.at(-1).update.status, "checking");
  assert.equal(states.at(-1).endpoints.exit, "fast");
  await controller.update("stage");
  assert.equal(updates.length, 2);
  controller.logout();
  assert.ok(updates[1].killed);
  updates[1].finish({ status: "error" }, 1);
  await tick();
  assert.equal(states.at(-1).phase, "offline");
  assert.equal(timers.size, 0);
});

function loginWindow() {
  const global = {};
  const { promise, resolve } = Promise.withResolvers();
  const cancel = () => resolve(null);
  const window = {
    document: win.document,
    gBrowser: { selectedBrowser: { browsingContext: { currentWindowGlobal: global } } },
    NymLogin: { request(options) { this.options = options; return { promise, cancel }; } },
  };
  return { window, resolve };
}

const dummyCode = Array(24).fill("fixture").join(" ");
const dummyPassword = "local dummy password";
const ciphertext = "-----BEGIN AGE ENCRYPTED FILE-----\nmock encrypted data";

async function requestLogin(app) {
  const { window, resolve } = loginWindow();
  const pending = app.controller.connect("fast", window);
  await tick();
  const client = app.clients.at(-1);
  client.send({ account: true });
  await tick();
  return { client, resolve, pending, ...window.NymLogin.options };
}

test("only opt-in authenticated logins persist, never unfinished or rejected attempts", async () => {
  for (const outcome of ["session", "invalid", "subscription", "devices", "unavailable", "cancel", "quit"]) {
    const app = await browser();
    const { client, resolve, pending } = await requestLogin(app);
    resolve({ code: dummyCode, password: outcome === "session" ? null : dummyPassword });
    await tick();
    assert.equal(client.received, dummyCode + "\n");
    if (outcome === "cancel") app.controller.disconnect();
    if (outcome === "quit") app.quit();
    client.send(["session", "cancel", "quit"].includes(outcome) ? { authenticated: true } : { error: outcome });
    await tick();
    if (outcome === "session") {
      assert.equal(app.states.at(-1).authenticated, true);
      app.quit();
      client.send({ error: "unavailable" });
    }
    await pending;
    assert.equal(app.vaultCalls.length, 0);
    assert.equal(app.profile.login, undefined);
    assert.equal(app.states.at(-1).authenticated, false);
  }
});

test("disconnect retains login, relaunch is locked and offline, logout deletes the vault", async () => {
  const app = await browser();
  const first = await requestLogin(app);
  first.resolve({ code: dummyCode, password: dummyPassword });
  await tick();
  assert.equal(app.vaultCalls.length, 0);
  first.client.send({ authenticated: true });
  await tick();
  assert.equal(app.profile.login, ciphertext);
  assert.equal(app.states.at(-1).remembered, true);
  app.controller.disconnect();
  assert.equal(app.states.at(-1).authenticated, true);
  app.quit();
  assert.equal(app.states.at(-1).authenticated, false);
  const next = await browser({ profile: app.profile });
  assert.equal(next.states.at(-1).phase, "offline");
  assert.equal(next.states.at(-1).authenticated, false);
  assert.equal(next.states.at(-1).remembered, true);
  assert.equal(next.clients.length + next.vaultCalls.length, 0);
  const locked = await requestLogin(next);
  await assert.rejects(locked.unlock("wrong"));
  assert.equal(locked.client.received, undefined);
  assert.equal(next.profile.login, ciphertext);
  locked.resolve(await locked.unlock(dummyPassword));
  await loginAfterUnlock(locked.client);
  assert.equal(next.states.at(-1).authenticated, true);
  next.controller.logout();
  assert.equal(next.profile.login, undefined);
  assert.equal(next.states.at(-1).remembered, false);
  for (const run of [app, next]) {
    const publicData = JSON.stringify([run.states, [...run.settings], run.vaultCalls.map(call => call.args)]);
    assert.ok(!publicData.includes("fixture") && !publicData.includes(dummyPassword));
  }
});

async function loginAfterUnlock(client) {
  await tick();
  assert.equal(client.received, dummyCode + "\n");
  client.send({ authenticated: true });
  await tick();
}

test("forget permits fresh session-only entry and deletion failures never claim success", async () => {
  const app = await browser({ profile: { login: ciphertext, readOnly: true } });
  const locked = await requestLogin(app);
  assert.equal(locked.forget(), false);
  assert.equal(app.alerts.length, 1);
  app.controller.logout();
  assert.match(app.states.at(-1).error, /couldn’t remove/);
  assert.equal(app.states.at(-1).remembered, true);
  app.profile.readOnly = false;
  const next = await requestLogin(app);
  next.forget();
  assert.equal(app.profile.login, undefined);
  next.resolve({ code: dummyCode, password: null });
  await loginAfterUnlock(next.client);
  assert.equal(app.states.at(-1).authenticated, true);
  assert.equal(app.states.at(-1).remembered, false);
});

test("forgetting a saved login in Settings leaves the active route alone", async () => {
  const app = await browser({ profile: { login: ciphertext } });
  const locked = await requestLogin(app);
  locked.resolve(await locked.unlock(dummyPassword));
  await loginAfterUnlock(locked.client);
  locked.client.send({ ready: "file:///tmp/nym-current/socks", endpoints: { exit: "current" } });
  await tick();
  app.context.Services.prompt.confirm = () => false;
  assert.equal(app.controller.forgetLogin(win), false);
  assert.equal(app.profile.login, ciphertext);
  app.context.Services.prompt.confirm = () => true;
  assert.equal(app.controller.forgetLogin(win), true);
  assert.equal(app.profile.login, undefined);
  const state = app.states.at(-1);
  assert.equal(state.phase, "connected");
  assert.equal(state.endpoints.exit, "current");
  assert.equal(state.authenticated, true);
  assert.equal(state.remembered, false);
  assert.equal(app.addresses.at(-1), "file:///tmp/nym-current/socks");
});

test("logout or cancellation racing encryption cannot restore the saved login", async () => {
  for (const stop of ["logout", "disconnect", "quit"]) {
    const { promise, resolve } = Promise.withResolvers();
    const app = await browser({ profile: { gate: promise } });
    const entry = await requestLogin(app);
    entry.resolve({ code: dummyCode, password: dummyPassword });
    await tick();
    entry.client.send({ authenticated: true });
    await tick();
    assert.equal(app.vaultCalls.length, 1);
    if (stop === "quit") app.quit();
    else app.controller[stop]();
    resolve();
    await entry.pending;
    assert.equal(app.profile.login, undefined);
    assert.equal(app.states.at(-1).authenticated, false);
  }
});

test("failed writes warn and leave a usable memory-only session", async () => {
  const app = await browser({ profile: { readOnly: true } });
  const entry = await requestLogin(app);
  entry.resolve({ code: dummyCode, password: dummyPassword });
  await loginAfterUnlock(entry.client);
  assert.equal(app.alerts.length, 1);
  assert.equal(app.states.at(-1).authenticated, true);
  assert.equal(app.profile.login, undefined);
});

test("the browser login view sends the normalized code only to the waiting helper", async () => {
  const { controller, clients, states, prompts, addresses } = await browser();
  const { window, resolve } = loginWindow();
  const pending = controller.connect("mixnet", window);
  await tick();
  assert.equal(states.at(-1).awaitingCode, true);
  clients[0].send({ account: true });
  await tick();
  assert.equal(clients[0].received, undefined);
  assert.equal(addresses.at(-1), "file:///dev/null");
  resolve(Array(24).fill("fixture").join("  \n"));
  await tick();
  assert.equal(clients[0].received, Array(24).fill("fixture").join(" ") + "\n");
  assert.equal(prompts.length, 0);
  assert.ok(!states.at(-1).awaitingCode);
  assert.equal(states.at(-1).authenticated, false);
  clients[0].send({ error: "invalid" });
  await pending;
  assert.equal(states.at(-1).phase, "offline");
  assert.ok(!JSON.stringify(states).includes("fixture"));
});

test("cancel, disconnect and navigation discard pending login input", async () => {
  for (const action of ["cancel", "disconnect", "navigate", "invalid"]) {
    const { controller, clients, states } = await browser();
    const { window, resolve } = loginWindow();
    const pending = controller.connect("fast", window);
    await tick();
    clients[0].send({ account: true });
    await tick();
    if (action === "disconnect") controller.disconnect();
    if (action === "navigate") window.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal = {};
    resolve(action === "cancel" ? null : Array(action === "invalid" ? 23 : 24).fill("fixture").join(" "));
    await pending;
    assert.equal(clients[0].received, undefined);
    assert.equal(clients[0].closed, true);
    assert.equal(states.at(-1).phase, "offline");
    assert.equal(states.at(-1).authenticated, false);
  }
});

test("connecting reports only forward milestones, independent of directory work and the log", async () => {
  for (const mode of ["mixnet", "fast"]) {
    const { controller, clients, context, states, addresses } = await browser();
    controller.connect(mode, win);
    await tick();
    assert.equal(controller.connectingSeconds, null);
    context.time = 30000;
    await login(clients[0]);
    const send = async message => {
      clients[0].send(message);
      await tick();
    };
    for (const progress of ["bandwidth_waiting", "directory_ready", "route_selecting", "selected"]) {
      await send({ progress });
    }
    context.time += 18000;
    controller.clearLog();
    let current;
    const stop = controller.subscribe(state => { current = state.status; });
    assert.equal(current, "Getting your access pass…");
    assert.equal(controller.connectingSeconds, 18);
    for (const progress of ["setup", "directory_pending", "setup", "bandwidth_waiting", "verifying",
      "setup", "verifying", "directory_ready", "probe_passed"]) {
      await send({ progress });
    }
    assert.deepEqual(states.map(state => state.status).filter(Boolean), [
      "Checking your account…", "Getting your access pass…",
      `Connecting to ${mode === "mixnet" ? "Mixnet" : "Fast"}…`, "Checking the connection…",
    ]);
    assert.equal(addresses.at(-1), "file:///dev/null");
    await send({ ready: "file:///tmp/nym-verified/socks" });
    assert.equal(current, undefined);
    assert.equal(controller.connectingSeconds, null);
    controller.connect(mode === "mixnet" ? "fast" : "mixnet", win);
    await tick();
    assert.equal(current, "Checking your account…");
    assert.equal(controller.connectingSeconds, 0);
    await login(clients[1]);
    clients[1].send({ error: "bandwidth_timeout" });
    await tick();
    assert.equal(current, undefined);
    assert.equal(controller.connectingSeconds, null);
    controller.connect(mode, win);
    await tick();
    assert.equal(current, "Checking your account…");
    controller.disconnect();
    assert.equal(controller.connectingSeconds, null);
    stop();
  }
});

test("elapsed hint appears only for long waits and stops when hidden, reset or dismissed", () => {
  const window = {}, element = {}, document = new EventTarget();
  const events = new AbortController();
  let now = 0, timer;
  vm.runInNewContext(elapsed, {
    window, document, performance: { now: () => now },
    setTimeout(fn, delay) { return timer = { fn, delay }; },
    clearTimeout(handle) { if (handle === timer) timer = null; },
  });
  const show = window.NymElapsed(element, events.signal);
  show(0);
  assert.equal(element.textContent, "");
  assert.equal(timer.delay, 10000);
  now = 10000;
  timer.fn();
  assert.equal(element.textContent, "10s");
  document.hidden = true;
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(timer, null);
  now = 18500;
  document.hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(element.textContent, "18s");
  assert.equal(timer.delay, 500);
  show(null);
  assert.equal(timer, null);
  assert.equal(element.textContent, "");
  show(21);
  assert.equal(element.textContent, "21s");
  show(0);
  assert.equal(element.textContent, "");
  events.abort();
  document.dispatchEvent(new Event("visibilitychange"));
  assert.equal(timer, null);
});

test("onboarding waits for a verified route and dismisses success on disconnect", async () => {
  const { controller, clients, context, states } = await browser();
  const { window, resolve } = loginWindow();
  const field = new EventTarget();
  const events = new AbortController();
  const dialog = {
    dataset: {}, querySelector: () => field, close() {}, show() {},
  };
  const request = window.NymLogin.request;
  Object.assign(context, { window, document: new EventTarget(), performance, setTimeout, clearTimeout });
  vm.runInContext(elapsed, context);
  vm.runInContext(await readFile(new URL("../browser/login.js", import.meta.url), "utf8"), context);
  window.NymLogin.request = request;
  window.NymLogin.open = () => ({ dialog, signal: events.signal, close: () => events.abort() });
  controller.connect("mixnet", window);
  await tick();
  clients[0].send({ account: true });
  resolve(Array(24).fill("fixture").join(" "));
  await tick();
  assert.equal(dialog.dataset.step, "checking");
  clients[0].send({ ready: "file:///tmp/nym-early/socks" });
  await tick();
  assert.equal(dialog.dataset.step, "checking");
  clients[0].send({ authenticated: true });
  await tick();
  assert.equal(dialog.dataset.step, "routing");
  clients[0].send({ ready: "file:///tmp/nym-verified/socks" });
  await tick();
  assert.equal(dialog.dataset.step, "success");
  assert.equal(states.at(-1).phase, "connected");
  controller.disconnect();
  assert.ok(events.signal.aborted);
});

test("quitting during entry or verification leaves a fresh login available", async () => {
  for (const stage of ["entry", "verification"]) {
    const { controller, clients, states, addresses } = await browser();
    const first = loginWindow();
    const interrupted = controller.connect("mixnet", first.window);
    await tick();
    clients[0].send({ account: true });
    await tick();
    if (stage === "verification") {
      first.resolve(Array(24).fill("fixture").join(" "));
      await tick();
    }
    controller.logout();
    assert.ok(clients[0].closed);
    const next = loginWindow();
    controller.connect("mixnet", next.window);
    await tick();
    if (stage === "verification") clients[0].send({ authenticated: true });
    await interrupted;
    assert.equal(states.at(-1).awaitingCode, true);
    assert.equal(addresses.at(-1), "file:///dev/null");
    clients[1].send({ account: true });
    next.resolve(Array(24).fill("fixture").join(" "));
    await tick();
    assert.equal(clients[1].received, Array(24).fill("fixture").join(" ") + "\n");
    clients[1].send({ authenticated: true });
    await tick();
    clients[1].send({ ready: "file:///tmp/nym-restart/socks" });
    await tick();
    assert.equal(states.at(-1).phase, "connected");
    controller.logout();
  }
});

test("leaving login progress dismisses the view without disconnecting other tabs", async () => {
  const login = await readFile(new URL("../browser/login.js", import.meta.url), "utf8");
  for (const action of ["TabSelect", "navigate", "cancel"]) {
    const window = new EventTarget();
    const dialog = Object.assign(new EventTarget(), {
      dataset: {}, style: {}, querySelector: () => new EventTarget(),
      showModal() {}, close() {}, remove() {},
    });
    const document = Object.assign(new EventTarget(), {
      body: { append() {} },
      getElementById: () => ({
        content: { firstElementChild: { cloneNode: () => dialog } },
        getBoundingClientRect: () => ({}),
      }),
    });
    let listener, disconnected = false, unsubscribed = false;
    const gBrowser = {
      addProgressListener(value) { listener = value; },
      removeProgressListener() { listener = null; },
    };
    vm.runInNewContext(elapsed + login, {
      window, document, gBrowser, AbortController, clearTimeout,
      ResizeObserver: class { observe() {} disconnect() {} },
    });
    window.NymLogin.follow({
      subscribe(update) {
        update({ phase: "connecting", mode: "fast", authenticated: false });
        return () => { unsubscribed = true; };
      },
      disconnect() { disconnected = true; },
    }, "fast");
    if (action === "navigate") listener.onLocationChange();
    else (action === "cancel" ? dialog : window).dispatchEvent(new Event(action));
    assert.equal(listener, null);
    assert.equal(unsubscribed, true);
    assert.equal(disconnected, action === "cancel");
  }
});

test("new exit blocks immediately and never saves or reuses the previous exit", async () => {
  for (const mode of ["fast", "mixnet"]) {
    const { controller, clients, states, addresses } = await browser();
    controller.connect(mode, win);
    await tick();
    await login(clients[0]);
    const endpoints = { exit: { id: "a".repeat(44) }, canRotate: true };
    clients[0].send({ ready: "file:///tmp/nym-first/socks", endpoints });
    await tick();
    controller.rotateExit(win);
    assert.equal(addresses.at(-1), "file:///dev/null");
    assert.equal(clients[0].closed, true);
    assert.equal(controller.routeOptions().rotate_from, undefined);
    await tick();
    clients[1].send({ account: true });
    await tick();
    assert.deepEqual(JSON.parse(clients[1].received.split("\n")[0]), { rotate_from: endpoints.exit.id });
    clients[1].send({ authenticated: true });
    await tick();
    clients[1].send({ ready: "file:///tmp/nym-reused/socks", endpoints });
    await tick();
    assert.equal(states.at(-1).phase, "offline");
    assert.equal(states.at(-1).errorKind, "no_alternative");
    assert.equal(addresses.at(-1), "file:///dev/null");
  }
});

test("neither mode accepts a proxy before subscription authentication", async () => {
  for (const mode of ["mixnet", "fast"]) {
    const { controller, clients, addresses, states } = await browser();
    const pending = controller.connect(mode, win);
    await tick();
    clients[0].send({ ready: "file:///tmp/nym-guest/socks" });
    await tick();
    assert.equal(addresses.at(-1), "file:///dev/null");
    clients[0].send({ error: "subscription" });
    await pending;
    assert.equal(states.at(-1).authenticated, false);
  }
});

test("saved options reconnect Mixnet through stdin and never reach Fast", async () => {
  const { controller, clients, addresses, states, prompts } = await browser();
  const first = controller.connect("mixnet", win);
  await tick();
  await login(clients[0]);
  clients[0].send({ ready: "file:///tmp/nym-first/socks" });
  await tick();
  const options = { "route.exit_country": "SE", "traffic.disable_mix_hops": true };
  controller.saveOptions(options, win);
  assert.equal(addresses.at(-1), "file:///dev/null");
  clients[0].send({ error: "gateway" });
  await first;
  await tick();
  assert.ok(clients[1].args.includes("--settings"));
  assert.ok(!clients[1].args.join(" ").includes("exit_country"));
  clients[1].send({ account: true });
  await tick();
  assert.equal(clients[1].received.split("\n")[0], JSON.stringify(options));
  clients[1].send({ authenticated: true });
  await tick();
  clients[1].send({ ready: "file:///tmp/nym-second/socks" });
  await tick();
  assert.equal(states.at(-1).mixnet.direct, true);
  assert.equal(prompts.length, 1);
  assert.equal(addresses.at(-1), "file:///tmp/nym-second/socks");
  const fast = controller.connect("fast", win);
  clients[1].send({ error: "gateway" });
  await tick();
  assert.ok(!clients[2].args.includes("--settings"));
  await login(clients[2]);
  controller.saveOptions({}, win);
  assert.equal(Object.keys(controller.options).length, 0);
  assert.equal(clients.length, 3);
  clients[2].send({ error: "tunnel" });
  await fast;
});

test("country changes block all windows, respect the directory and stay mode-specific", async () => {
  const app = await browser();
  const { controller, clients, states, addresses, prompts } = app;
  const otherWindow = [];
  controller.subscribe(state => otherWindow.push(state));
  await connect(app, "fast");
  const countries = { entry: ["CH", "GB"], exit: ["NL"] };
  controller.disconnect();
  controller.connect("fast", win);
  await tick();
  await login(clients[1]);
  clients[1].send({ ready: "file:///tmp/nym-fast/socks", endpoints: { countries } });
  await tick();
  controller.chooseCountry("exit", "GB", win);
  controller.chooseCountry("entry", "", win);
  assert.equal(clients.length, 2);
  controller.chooseCountry("entry", "GB", win);
  assert.equal(clients[1].closed, true);
  assert.equal(addresses.at(-1), "file:///dev/null");
  assert.equal(otherWindow.at(-1).phase, "connecting");
  await tick();
  clients[2].send({ account: true });
  await tick();
  assert.deepEqual([...clients[2].args.slice(-2)], ["--settings", "fast"]);
  assert.equal(clients[2].received.split("\n")[0], '{"route.entry_country":"GB"}');
  assert.equal(prompts.length, 1);
  clients[2].send({ authenticated: true });
  await tick();
  clients[2].send({ countries: { entry: [], exit: [] } });
  await tick();
  clients[2].send({ error: "no_pair" });
  await tick();
  assert.equal(states.at(-1).phase, "offline");
  assert.equal(addresses.at(-1), "file:///dev/null");
  controller.chooseCountry("entry", "", win);
  await tick();
  await login(clients[3]);
  assert.equal(clients[3].args.includes("--settings"), false);
  await connect(app, "mixnet");
  assert.equal(states.at(-1).countries, undefined);
  assert.deepEqual(Object.keys(controller.options), []);
  controller.logout();
  assert.equal(otherWindow.at(-1).countries, undefined);
});

test("the Mixnet picker preserves advanced identity and traffic constraints", async () => {
  const { controller, clients } = await browser();
  controller.saveOptions({ "route.exit_id": "pin", "traffic.disable_mix_hops": true }, win);
  controller.connect("mixnet", win);
  await tick();
  for (const message of [{ account: true }, { authenticated: true },
    { ready: "file:///tmp/nym-mixnet/socks", endpoints: { countries: { entry: ["GB"], exit: ["NL"] } } }]) {
    clients[0].send(message);
    await tick();
  }
  controller.chooseCountry("exit", "NL", win);
  assert.deepEqual({ ...controller.options }, {
    "route.exit_id": "pin", "traffic.disable_mix_hops": true, "route.exit_country": "NL",
  });
  controller.logout();
});

test("a switch blocks traffic first and ignores late replies from the old route", async () => {
  const { controller, clients, addresses, states, prompts } = await browser();
  const mix = controller.connect("mixnet", win);
  await tick();
  await login(clients[0]);
  clients[0].send({ ready: "file:///tmp/nym-mix/socks" });
  await tick();
  assert.equal(addresses.at(-1), "file:///tmp/nym-mix/socks");
  const fast = controller.connect("fast", win);
  assert.equal(addresses.at(-1), "file:///dev/null");
  assert.ok(clients[0].closed);
  clients[0].send({ ready: "file:///tmp/nym-stale/socks" });
  await mix;
  assert.equal(addresses.at(-1), "file:///dev/null");
  await login(clients[1]);
  assert.equal(prompts.length, 1);
  clients[1].send({ ready: "file:///tmp/nym-fast/socks" });
  await tick();
  assert.equal(states.at(-1).mode, "fast");
  assert.equal(addresses.at(-1), "file:///tmp/nym-fast/socks");
  const retry = controller.connect("mixnet", win);
  clients[1].send({ error: "tunnel" });
  await fast;
  clients[2].send({ error: "gateway" });
  await retry;
  assert.equal(states.at(-1).phase, "offline");
  assert.equal(addresses.at(-1), "file:///dev/null");
  assert.equal(states.at(-1).authenticated, true);
  controller.logout();
  assert.equal(states.at(-1).authenticated, false);
  assert.ok(!JSON.stringify(states).includes("fixture"));
});
