import { Subprocess } from "resource://gre/modules/Subprocess.sys.mjs";

const blocked = "file:///dev/null";
const proxy = "network.proxy.socks";
const errors = {
  tun: "Fast needs access to /dev/net/tun. You can still use Mixnet on this device.",
  namespace: "Fast couldn’t create a private network. Check Linux user namespaces and TUN access.",
  invalid: "NymVPN couldn’t log in. Check your 24-word access code.",
  tunnel: "Fast couldn’t connect. Check your NymVPN subscription and try again.",
  gateway: "No Mixnet route responded. Try again to choose new gateways.",
  unavailable: "The route couldn’t be verified. Browsing is blocked.",
};

class NymConnection {
  #listeners = new Set();
  #session = null;
  #state = { phase: "offline", mode: "mixnet" };

  subscribe(listener) {
    this.#listeners.add(listener);
    listener(this.#state);
    return () => this.#listeners.delete(listener);
  }

  #publish(phase, extra = {}) {
    this.#state = { mode: this.#state.mode, phase, ...extra };
    for (const listener of this.#listeners) {
      try {
        listener(this.#state);
      } catch (error) {
        console.error(error);
      }
    }
  }

  #route(address) {
    const prefs = Services.prefs;
    // Gecko ignores writes to locked defaults. Never expose a saved user
    // value while replacing one private socket with another.
    prefs.clearUserPref(proxy);
    prefs.unlockPref(proxy);
    try {
      prefs.getDefaultBranch("").setCharPref(proxy, address);
    } finally {
      prefs.lockPref(proxy);
    }
    Services.obs.notifyObservers(null, "net:cancel-all-connections");
    if (!Services.prefs.prefIsLocked(proxy) || Services.prefs.getCharPref(proxy) !== address) {
      throw new Error("Nym proxy settings unavailable");
    }
  }

  disconnect() {
    const session = this.#session;
    this.#session = null;
    session?.proc?.stdin.close();
    this.#route(blocked);
    this.#publish("offline");
  }

  async connect(mode, win) {
    if (!["mixnet", "fast"].includes(mode) || (this.#session && this.#state.mode === mode)) {
      return;
    }
    this.#session?.proc?.stdin.close();
    const session = {};
    this.#session = session;
    try {
      this.#route(blocked);
      this.#publish("connecting", { mode });
      const origin = win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal;
      const root = Services.dirsvc.get("XREExeF", Ci.nsIFile).parent.path;
      const proc = await Subprocess.call({
        command: "/usr/bin/python3",
        arguments: ["-E", "-s", `${root}/network/route.py`, mode],
      });
      session.proc = proc;
      let pending = "";
      while (session === this.#session) {
        const chunk = await proc.stdout.readString();
        if (!chunk) {
          break;
        }
        const lines = (pending + chunk).split("\n");
        pending = lines.pop();
        for (const line of lines) {
          if (session !== this.#session) {
            return;
          }
          const message = JSON.parse(line);
          if (message.error) {
            session.error = message.error;
            return;
          }
          if (message.account && mode === "fast") {
            if (win.closed || !win.document.hasFocus() ||
                win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal !== origin) {
              this.disconnect();
              return;
            }
            const phrase = { value: "" };
            const accepted = Services.prompt.promptPassword(
              win, "Log in to NymVPN",
              "Enter your 24-word access code. The NymVPN client saves this account on this device.",
              phrase, null, {}
            );
            if (session !== this.#session) {
              return;
            }
            if (!accepted) {
              this.disconnect();
              return;
            }
            const code = phrase.value.trim().replace(/\s+/g, " ");
            phrase.value = "";
            if (!/^[a-z]+(?: [a-z]+){23}$/.test(code)) {
              session.error = "invalid";
              return;
            }
            await proc.stdin.write(code + "\n");
          } else if (/^file:\/\/\/tmp\/nym-[\w-]+\/socks$/.test(message.ready)) {
            this.#route(message.ready);
            this.#publish("connected", { endpoints: message.endpoints });
          }
        }
      }
    } catch (error) {
      console.error("Nym connection failed", error.name);
    } finally {
      session.proc?.stdin.close();
      if (this.#session === session) {
        this.#session = null;
        this.#route(blocked);
        this.#publish("offline", { error: errors[session.error] || errors.unavailable });
      }
    }
  }
}

export const Nym = new NymConnection();
Services.obs.addObserver(() => Nym.disconnect(), "quit-application-granted");
