import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../browser/Nym.sys.mjs", import.meta.url), "utf8");
const win = { document: { hasFocus: () => true }, gBrowser: { selectedBrowser: { browsingContext: {} } } };

async function browser() {
  const clients = [];
  const addresses = [];
  const prompts = [];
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
    Ci: {},
    Services: {
      prefs,
      prompt: { promptPassword(_win, _title, _text, phrase) {
        prompts.push(true);
        phrase.value = Array(24).fill("fixture").join(" ");
        return true;
      } },
      dirsvc: { get: () => ({ parent: { path: "/browser" } }) },
      obs: { addObserver() {}, notifyObservers() {} },
    },
  });
  const module = new vm.SourceTextModule(source, { context });
  await module.link(() => new vm.SyntheticModule(["Subprocess"], function () {
    this.setExport("Subprocess", {
      call({ arguments: args }) {
        const client = {
          mode: args.at(-1),
          args,
          stdin: {
            close: () => { client.closed = true; },
            write: code => { client.received = code; },
          },
          stdout: { readString: () => new Promise(resolve => {
            client.send = message => resolve(JSON.stringify(message) + "\n");
          }) },
        };
        clients.push(client);
        return client;
      },
    });
  }, { context }));
  await module.evaluate();
  const states = [];
  const controller = module.namespace.Nym;
  controller.subscribe(state => states.push(state));
  return { controller, clients, addresses, states, prompts };
}

const tick = () => new Promise(resolve => setImmediate(resolve));

async function login(client) {
  client.send({ account: true });
  await tick();
  assert.equal(client.received, Array(24).fill("fixture").join(" ") + "\n");
  client.send({ authenticated: true });
  await tick();
}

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
