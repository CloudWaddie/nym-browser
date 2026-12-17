import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { test } from "node:test";
import vm from "node:vm";

const source = await readFile(new URL("../browser/Nym.sys.mjs", import.meta.url), "utf8");
const win = { gBrowser: { selectedBrowser: { browsingContext: {} } } };

async function browser() {
  const clients = [];
  const addresses = [];
  const prefs = {
    clearUserPref() {},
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
          stdin: { close: () => { client.closed = true; } },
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
  return { controller, clients, addresses, states };
}

const tick = () => new Promise(resolve => setImmediate(resolve));

test("a switch blocks traffic first and ignores late replies from the old route", async () => {
  const { controller, clients, addresses, states } = await browser();
  const mix = controller.connect("mixnet", win);
  await tick();
  clients[0].send({ ready: "file:///tmp/nym-mix/socks" });
  await tick();
  assert.equal(addresses.at(-1), "file:///tmp/nym-mix/socks");
  const fast = controller.connect("fast", win);
  assert.equal(addresses.at(-1), "file:///dev/null");
  assert.ok(clients[0].closed);
  clients[0].send({ ready: "file:///tmp/nym-stale/socks" });
  await mix;
  assert.equal(addresses.at(-1), "file:///dev/null");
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
});
