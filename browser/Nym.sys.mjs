import { Subprocess } from "resource://gre/modules/Subprocess.sys.mjs";

const blocked = "file:///dev/null";
const proxy = "network.proxy.socks";
const errors = {
  invalid: "NymVPN couldn’t log in. Check your 24-word access code.",
  subscription: "An active NymVPN subscription is required.",
  devices: "NymVPN couldn’t register this browser. Check your available device slots.",
  bandwidth: "NymVPN couldn’t provide bandwidth. Check your account and try again.",
  tunnel: "Fast couldn’t establish both WireGuard hops.",
  gateway: "No Mixnet route responded. Try again to choose new gateways.",
  unavailable: "The route couldn’t be verified. Browsing is blocked.",
};

class NymConnection {
  #listeners = new Set();
  #session = null;
  #code = "";
  #state = { phase: "offline", mode: "mixnet", authenticated: false, update: { status: "unsupported" } };

  subscribe(listener) {
    this.#listeners.add(listener);
    listener(this.#state);
    return () => this.#listeners.delete(listener);
  }

  #publish(phase, extra = {}) {
    this.#state = {
      mode: this.#state.mode, phase, authenticated: !!this.#code,
      update: { status: "unsupported" }, ...extra,
    };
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
    this.#stop(session);
    this.#route(blocked);
    this.#publish("offline");
  }

  #stop(session) {
    if (session?.proc && !session.closed) {
      session.closed = true;
      session.proc.stdin.close()?.catch(() => {});
    }
  }

  logout() {
    this.#code = "";
    this.disconnect();
  }

  async update(action) {
    const session = this.#session;
    if (!session?.address || session.updating || !["stage", "check"].includes(action) ||
        (action === "stage" && this.#state.update.status !== "available")) {
      return;
    }
    session.updating = true;
    const publish = update => {
      if (this.#session === session) {
        this.#publish("connected", { endpoints: this.#state.endpoints, update });
      }
    };
    try {
      const root = Services.dirsvc.get("XREExeF", Ci.nsIFile).parent.parent;
      const marker = root.clone();
      marker.append("release.json");
      if (!marker.exists()) {
        return;
      }
      publish({ status: action === "stage" ? "staging" : "checking" });
      const proc = await Subprocess.call({
        command: "/usr/bin/python3",
        arguments: ["-I", `${root.path}/update.py`, action, session.address],
      });
      const status = await proc.stdout.readString();
      await proc.wait();
      publish(JSON.parse(status));
    } catch {
      publish({ status: "error" });
    } finally {
      session.updating = false;
    }
  }

  async connect(mode, win) {
    if (!["mixnet", "fast"].includes(mode) || (this.#session && this.#state.mode === mode)) {
      return;
    }
    this.#stop(this.#session);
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
          if (message.account) {
            if (this.#code) {
              await proc.stdin.write(this.#code + "\n");
              continue;
            }
            if (win.closed || !win.document.hasFocus() ||
                win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal !== origin) {
              this.disconnect();
              return;
            }
            const phrase = { value: "" };
            const accepted = Services.prompt.promptPassword(
              win, "Log in to NymVPN",
              "Enter your 24-word access code. This registers the browser as a device. Your code is kept in memory until you log out or quit.",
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
            session.code = code;
            await proc.stdin.write(code + "\n");
          } else if (message.authenticated && (session.code || this.#code)) {
            this.#code = session.code || this.#code;
            delete session.code;
            session.authenticated = true;
            this.#publish("connecting", { mode });
          } else if (session.authenticated && /^file:\/\/\/tmp\/nym-[\w-]+\/socks$/.test(message.ready)) {
            this.#route(message.ready);
            session.address = message.ready;
            this.#publish("connected", { endpoints: message.endpoints });
            this.update("check");
          }
        }
      }
    } catch (error) {
      console.error("Nym connection failed", error.name);
    } finally {
      this.#stop(session);
      if (this.#session === session) {
        if (["invalid", "subscription", "devices"].includes(session.error)) {
          this.#code = "";
        }
        this.#session = null;
        this.#route(blocked);
        this.#publish("offline", { error: errors[session.error] || errors.unavailable });
      }
    }
  }
}

export const Nym = new NymConnection();
Services.obs.addObserver(() => Nym.logout(), "quit-application-granted");
