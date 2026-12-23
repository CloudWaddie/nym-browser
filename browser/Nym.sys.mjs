import { Subprocess } from "resource://gre/modules/Subprocess.sys.mjs";
import { clearTimeout, setTimeout } from "resource://gre/modules/Timer.sys.mjs";

const windows = Services.appinfo?.OS === "WINNT";
const mac = Services.appinfo?.OS === "Darwin";
const blocked = windows ? "\\\\.\\pipe\\" : "file:///dev/null";
const privateRoute = windows ? /^\\\\\.\\pipe\\nym-[0-9a-f]{32}$/ : /^file:\/\/\/tmp\/nym-[\w-]+\/socks$/;
const proxy = "network.proxy.socks";
const profilePref = "nym.mixnet.options";
const fastPref = "nym.fast.countries";
const checkInterval = 6 * 60 * 60 * 1000;
const retryInterval = 15 * 60 * 1000;
const errors = {
  login_start: "Couldn’t start the Nym helper. Check that the browser is fully extracted.",
  login_reply: "The Nym helper started but didn’t respond correctly. Check the installation and try again.",
  login_form: "Couldn’t open the sign-in form. Restart Nym Browser and try again.",
  settings: "Check your advanced Mixnet settings or restore the defaults.",
  no_pair: "No two available gateways match your settings. Try another country or identity.",
  no_alternative: "No other exit matches your settings. Change countries or reconnect to allow the previous exit.",
  invalid: "NymVPN couldn’t log in. Check your 24-word access code.",
  subscription: "An active NymVPN subscription is required.",
  devices: "NymVPN couldn’t register this browser. Check your available device slots.",
  bandwidth: "NymVPN couldn’t provide bandwidth. Check your account and try again.",
  tunnel: "Fast couldn’t establish both WireGuard hops.",
  gateway: "No Mixnet route responded. Try again to choose new gateways.",
  unavailable: "The route couldn’t be verified. Browsing is blocked.",
};
const routeSteps = new Set([
  "directory_loading", "directory_pending", "directory_ready", "directory_failed", "directory_missing", "route_selecting",
  "selected", "automatic", "route_mismatch", "bandwidth_opening", "bandwidth_starting",
  "bandwidth_waiting", "setup", "mixnet_building", "mixnet_connecting", "mixnet_connected",
  "mixnet_build_failed", "mixnet_connect_failed", "fast_starting", "fast_registering",
  "fast_registered", "tunnel_starting", "tunnel_handshake", "tunnel_established",
  "fast_start_failed", "fast_registration_failed", "tunnel_start_failed", "tunnel_handshake_failed",
  "socks_bind_failed", "verifying", "socks_opening", "socks_retry", "socks_peer",
  "socks_negotiating", "socks_connecting", "tls_handshake", "http_check", "probe_passed",
  "socks_open_failed", "socks_peer_failed", "socks_negotiation_failed", "socks_connect_failed",
  "tls_failed", "http_failed", "probe_timeout",
  "gateway_socket", "gateway_unavailable", "gateway_timeout", "gateway_connect_failed",
  "gateway_registration_failed", "gateway_auth_failed", "gateway_bandwidth_failed",
  "topology_failed", "topology_timeout", "tunnel_entry_failed", "tunnel_exit_failed",
]);
const bandwidthFailures = new Set([
  "bandwidth_storage", "bandwidth_fetch", "bandwidth_timeout", "bandwidth_unavailable",
]);

function updaterPath() {
  try {
    const bin = Services.dirsvc.get("XREExeF", Ci.nsIFile).parent;
    const root = windows ? bin : mac ? bin.parent.parent.parent : bin.parent;
    const marker = root.clone();
    marker.append(windows || mac ? "nym-release.json" : "release.json");
    if (marker.exists() && marker.isFile() && !marker.isSymlink()) {
      return windows || mac ? helper("nym-route") : `${root.path}/update.py`;
    }
  } catch {}
  return null;
}

function helper(name) {
  const bin = Services.dirsvc.get("XREExeF", Ci.nsIFile).parent;
  if (windows) {
    return `${bin.path}\\network\\nym-route\\${name}.exe`;
  }
  if (mac) {
    return `${bin.parent.path}/Resources/network/nym-route/${name}`;
  }
  return `${bin.path}/network/${name}`;
}

async function discardStderr(pipe) {
  try {
    while ((await pipe.read()).byteLength) {}
  } catch {}
}

const updater = updaterPath();
const installFailed = (windows || mac) && Services.env?.get("NYM_UPDATE_FAILED") === "1";
const initialUpdate = { status: !updater ? "unsupported" : installFailed ? "install-failed" : "idle" };

function loginFile() {
  const file = Services.dirsvc.get("ProfD", Ci.nsIFile);
  file.append("nym-login.age");
  return file;
}

function hasSavedLogin() {
  try {
    return loginFile().exists();
  } catch {
    return false;
  }
}

async function vault(session, action, password, data) {
  if (/[\r\n]/.test(password)) throw new Error("Invalid password");
  const proc = await Subprocess.call({
    command: helper("nym-browser-proxy"),
    arguments: [action],
  });
  session.vault = proc;
  try {
    if (session.closed) throw new Error("Login cancelled");
    await proc.stdin.write(password + "\n" + data);
    await proc.stdin.close();
    let output = "";
    for (;;) {
      const chunk = await proc.stdout.readString();
      if (!chunk) break;
      output += chunk;
    }
    if ((await proc.wait()).exitCode !== 0) throw new Error("Login unavailable");
    return output;
  } catch (error) {
    await proc.kill().catch(() => {});
    throw error;
  } finally {
    delete session.vault;
  }
}

async function unlockLogin(session, password) {
  const file = loginFile();
  if (!file.isFile() || file.isSymlink() || file.fileSize > 4096) {
    throw new Error("Invalid saved login");
  }
  const code = await vault(session, "unlock-login", password, await IOUtils.readUTF8(file.path));
  if (!/^[a-z]+(?: [a-z]+){23}$/.test(code)) throw new Error("Invalid saved login");
  return code;
}

function saveLogin(ciphertext) {
  const file = loginFile();
  if (file.exists() || !ciphertext.startsWith("-----BEGIN AGE ENCRYPTED FILE-----")) {
    throw new Error("Cannot save login");
  }
  const stream = Cc["@mozilla.org/network/safe-file-output-stream;1"]
    .createInstance(Ci.nsIFileOutputStream);
  stream.init(file, -1, 0o600, 0);
  try {
    if (stream.write(ciphertext, ciphertext.length) !== ciphertext.length) {
      throw new Error("Incomplete saved login");
    }
    stream.QueryInterface(Ci.nsISafeOutputStream).finish();
  } catch (error) {
    stream.close();
    throw error;
  }
}

class NymConnection {
  #listeners = new Set();
  #logListeners = new Set();
  #log = [];
  #attemptStart;
  #lastStep;
  #session = null;
  #code = "";
  #countries;
  #pendingUpdate;
  #state = {
    phase: "offline", mode: "mixnet", authenticated: false,
    remembered: hasSavedLogin(), update: initialUpdate,
  };

  subscribe(listener) {
    this.#listeners.add(listener);
    listener(this.#state);
    return () => this.#listeners.delete(listener);
  }

  subscribeLog(listener) {
    this.#logListeners.add(listener);
    listener(this.#log.slice());
    return () => this.#logListeners.delete(listener);
  }

  #record(event) {
    const now = ChromeUtils.now();
    if (event === "mixnet" || event === "fast") this.#attemptStart = this.#code ? now : undefined;
    if (event === "checking") this.#attemptStart ??= now;
    const elapsed = Math.min(9999, (now - (this.#attemptStart ?? now)) / 1000);
    this.#log.push(Object.freeze({ event, elapsed }));
    this.#lastStep = now;
    if (event === "connected" || event === "cancelled" || event.startsWith("error-")) {
      this.#attemptStart = undefined;
    }
    if (this.#log.length > 64) this.#log.shift();
    this.#notifyLog();
  }

  clearLog() {
    this.#log.length = 0;
    this.#lastStep = undefined;
    this.#attemptStart = this.#state.phase === "connecting" && !this.#state.awaitingCode ? ChromeUtils.now() : undefined;
    this.#notifyLog();
  }

  get waitingSeconds() {
    if (this.#lastStep === undefined || this.#state.phase !== "connecting" || this.#state.awaitingCode) return 0;
    return Math.min(9999, Math.floor((ChromeUtils.now() - this.#lastStep) / 1000));
  }

  get connectingSeconds() {
    if (!this.#state.status || this.#session?.started === undefined) return null;
    return Math.min(9999, Math.floor((ChromeUtils.now() - this.#session.started) / 1000));
  }

  #notifyLog() {
    for (const listener of this.#logListeners) {
      try {
        listener(this.#log.slice());
      } catch {}
    }
  }

  #publish(phase, extra = {}) {
    if (phase === "connecting" && !extra.awaitingCode) {
      this.#session.started ??= ChromeUtils.now();
      extra.status ??= "Checking your account…";
    }
    this.#state = {
      mode: this.#state.mode, phase, authenticated: !!this.#code,
      remembered: this.#state.remembered,
      mixnet: this.#session?.mixnet,
      countries: this.#countries,
      update: this.#state.update.status === "staged" ? this.#state.update : initialUpdate,
      ...extra,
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
    if (session) this.#record(session.address ? "disconnected" : "cancelled");
    this.#publish("offline");
  }

  #stop(session) {
    session?.login?.cancel();
    if (session?.proc && !session.closed) {
      session.closed = true;
      delete session.password;
      delete session.code;
      session.vault?.kill().catch(() => {});
      clearTimeout(session.updateTimer);
      session.updater?.kill().catch(() => {});
      session.proc.stdin.close()?.catch(() => {});
    }
  }

  endSession() {
    this.#code = "";
    this.#countries = undefined;
    try {
      this.disconnect();
    } finally {
      this.clearLog();
    }
  }

  #forget() {
    const file = loginFile();
    if (file.exists()) file.remove(false);
    const state = this.#state.errorKind === "forget" ? {} : this.#state;
    this.#publish(this.#state.phase, { ...state, remembered: false });
  }

  forgetLogin(win) {
    if (!this.#state.remembered || !Services.prompt.confirm(win, "Forget saved login?",
      "This deletes the encrypted code from this device. You’ll need your 24 words to log in again.")) return false;
    try {
      this.#forget();
      return true;
    } catch {
      Services.prompt.alert(win, "Couldn’t delete the saved login",
        "Check your profile permissions and try again.");
      return false;
    }
  }

  logout() {
    this.endSession();
    try {
      this.#forget();
    } catch {
      this.#publish("offline", {
        errorKind: "forget",
        error: "Logged out, but couldn’t remove the saved login. Try forgetting it again.",
      });
    }
  }

  get options() {
    return JSON.parse(Services.prefs.getStringPref(profilePref, "{}"));
  }

  routeOptions(mode = this.#state.mode) {
    return mode === "mixnet" ? this.options :
      JSON.parse(Services.prefs.getStringPref(fastPref, "{}"));
  }

  rotateExit(win) {
    const { phase, endpoints, mode } = this.#state;
    if (phase !== "connected" || !endpoints?.canRotate || !endpoints.exit?.id) return;
    this.disconnect();
    this.connect(mode, win, endpoints.exit.id);
  }

  chooseCountry(role, code, win) {
    if (!this.#code || this.#state.phase === "connecting" ||
        !["entry", "exit"].includes(role) ||
        (code !== "" && !this.#countries?.[role]?.includes(code))) {
      return;
    }
    const options = this.routeOptions();
    const key = `route.${role}_country`;
    if ((options[key] || "") === code) {
      return;
    }
    if (code) {
      options[key] = code;
    } else {
      delete options[key];
    }
    const { mode } = this.#state;
    this.#save(options, mode === "mixnet" ? profilePref : fastPref);
    this.disconnect();
    this.connect(mode, win);
  }

  async validateOptions(options) {
    const proc = await Subprocess.call({
      command: helper("nym-browser-proxy"),
      arguments: ["check-options"],
    });
    await proc.stdin.write(JSON.stringify(options) + "\n");
    await proc.stdin.close();
    const result = await proc.stdout.readString();
    await proc.wait();
    return JSON.parse(result).error;
  }

  #save(options, pref) {
    const previous = Services.prefs.getStringPref(pref, "{}");
    const next = JSON.stringify(options);
    if (previous === next) {
      return false;
    }
    if (Object.keys(options).length) {
      Services.prefs.setStringPref(pref, next);
    } else {
      Services.prefs.clearUserPref(pref);
    }
    return true;
  }

  saveOptions(options, win) {
    if (this.#save(options, profilePref) && this.#state.mode === "mixnet" && this.#code) {
      this.#countries = undefined;
      if (!this.#session) {
        this.#publish("offline");
        return;
      }
      this.disconnect();
      this.connect("mixnet", win);
    }
  }

  get canRestart() {
    return (windows || mac) && this.#state.update.status === "staged";
  }

  restart() {
    if (!this.canRestart) return;
    try {
      const bin = Services.dirsvc.get("XREExeF", Ci.nsIFile).parent;
      const launcher = windows ? bin.parent : bin;
      launcher.append(windows ? "nym-browser.exe" : "nym-browser");
      const process = Cc["@mozilla.org/process/util;1"].createInstance(Ci.nsIProcess);
      process.init(launcher);
      process.run(false, ["--nym-restart"], 1);
      Services.startup.quit(Ci.nsIAppStartup.eAttemptQuit);
    } catch {
      Services.prompt.alert(null, "Update ready", "Quit and reopen Nym Browser to install the update.");
    }
  }

  async update(action) {
    const session = this.#session;
    const { status, version } = this.#state.update;
    const allowed = action === "check"
      ? ["idle", "install-failed", "current", "available", "error"].includes(status)
      : action === "stage" && status === "available";
    if (!session?.address || !updater || !allowed) {
      return;
    }
    clearTimeout(session.updateTimer);
    const { endpoints } = this.#state;
    const progress = action === "stage" ? { status: "staging", version } : { status: "checking" };
    this.#publish("connected", { endpoints, update: progress });
    await this.#pendingUpdate;
    if (session !== this.#session) {
      return;
    }
    this.#pendingUpdate = this.#runUpdate(session, action);
    const update = await this.#pendingUpdate;
    if (session !== this.#session) {
      return;
    }
    if (["current", "available", "error"].includes(update.status)) {
      session.updateTimer = setTimeout(() => {
        if (session === this.#session) {
          this.update("check");
        }
      }, update.status === "error" ? retryInterval : checkInterval);
    }
    this.#publish("connected", { endpoints, update });
  }

  async #runUpdate(session, action) {
    try {
      const proc = await Subprocess.call(windows || mac ? {
        command: updater,
        arguments: ["update", action, session.address, String(session.proxyPid)],
        stderr: windows ? "pipe" : "ignore",
      } : {
        command: "/usr/bin/python3",
        arguments: ["-I", updater, action, session.address],
      });
      if (windows) discardStderr(proc.stderr);
      if (session !== this.#session) {
        await proc.kill();
        return;
      }
      session.updater = proc;
      const output = await proc.stdout.readString();
      const { exitCode } = await proc.wait();
      const result = JSON.parse(output);
      if (exitCode !== 0 || !["current", "available", "staged", "unsupported"].includes(result.status)) {
        throw new Error("Update failed");
      }
      return result;
    } catch {
      return { status: "error" };
    } finally {
      session.updater = null;
    }
  }

  async connect(mode, win, previousExit) {
    if (!["mixnet", "fast"].includes(mode) || (this.#session && this.#state.mode === mode)) {
      return;
    }
    this.#stop(this.#session);
    const switched = this.#state.mode !== mode;
    if (switched) {
      this.#countries = undefined;
    }
    const session = {};
    this.#session = session;
    let failure = "unavailable";
    try {
      this.#route(blocked);
      this.#record(mode);
      let profile = "";
      try {
        const options = this.routeOptions(mode);
        if (previousExit) options.rotate_from = previousExit;
        if (Object.keys(options).length) {
          profile = JSON.stringify(options) + "\n";
        }
        if (mode === "mixnet") {
          session.mixnet = {
            direct: !!options["traffic.disable_mix_hops"],
            deterministic: !!options["traffic.deterministic_route_selection"],
            poisson: !options["traffic.disable_main_poisson_packet_distribution"],
            loop: !options["cover_traffic.disable_loop_cover_traffic_stream"],
            anonymous: options["socks.send_anonymously"] !== false,
          };
        }
      } catch {
        session.error = "settings";
        return;
      }
      this.#publish("connecting", { mode, awaitingCode: !this.#code });
      const origin = win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal;
      const options = profile ? ["--settings", mode] : [mode];
      failure = "login_start";
      const proc = await Subprocess.call({
        command: windows || mac ? helper("nym-route") : "/usr/bin/python3",
        arguments: windows || mac ? options : ["-E", "-s", helper("route.py"), ...options],
        stderr: windows ? "pipe" : "ignore",
      });
      session.proc = proc;
      if (windows) discardStderr(proc.stderr);
      failure = "login_reply";
      let pending = "";
      while (session === this.#session) {
        const chunk = await proc.stdout.readString();
        if (!chunk) {
          session.error = failure;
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
            session.error = failure === "login_reply" && !this.#code ? failure : message.error;
            return;
          }
          if (message.account) {
            failure = "unavailable";
            if (this.#code) {
              this.#record("checking");
              await proc.stdin.write(profile + this.#code + "\n");
              continue;
            }
            if (win.closed || !win.document.hasFocus() ||
                win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal !== origin) {
              this.disconnect();
              return;
            }
            let phrase;
            failure = "login_form";
            if (win.NymLogin) {
              session.login = win.NymLogin.request({
                unlock: this.#state.remembered ? password => unlockLogin(session, password) : null,
                forget: () => session === this.#session && this.forgetLogin(win),
              });
              const entry = await session.login.promise;
              phrase = entry?.code ?? entry;
              session.password = entry?.password;
              delete session.login;
            } else {
              const result = { value: "" };
              const accepted = Services.prompt.promptPassword(
                win, "Log in to NymVPN",
                "Enter your 24-word access code. This registers the browser as a device. Your code is kept in memory until you log out or quit.",
                result, null, {}
              );
              phrase = accepted ? result.value : null;
            }
            failure = "unavailable";
            if (session !== this.#session) {
              return;
            }
            if (phrase === null || win.closed || !win.document.hasFocus() ||
                win.gBrowser.selectedBrowser.browsingContext.currentWindowGlobal !== origin) {
              this.disconnect();
              return;
            }
            const code = phrase.trim().replace(/\s+/g, " ");
            phrase = "";
            if (!/^[a-z]+(?: [a-z]+){23}$/.test(code)) {
              session.error = "invalid";
              return;
            }
            session.code = code;
            this.#publish("connecting", { mode });
            win.NymLogin?.follow?.(this, mode);
            this.#record("checking");
            await proc.stdin.write(profile + code + "\n");
          } else if (message.authenticated === true && !session.authenticated && (session.code || this.#code)) {
            let remembered = this.#state.remembered;
            if (session.password) {
              try {
                const sealed = vault(session, "seal-login", session.password, session.code);
                delete session.password;
                const ciphertext = await sealed;
                if (session !== this.#session) return;
                saveLogin(ciphertext);
                remembered = true;
              } catch {
                if (session !== this.#session) return;
                Services.prompt.alert(win.closed ? null : win, "Couldn’t save login",
                  "You’re signed in for this session only. You’ll need your access code next time.");
                if (session !== this.#session) return;
              }
            }
            this.#code = session.code || this.#code;
            delete session.code;
            session.authenticated = true;
            this.#record("authenticated");
            this.#record("preparing");
            this.#publish("connecting", { mode, remembered, status: "Getting your access pass…" });
          } else if ((session.authenticated && routeSteps.has(message.progress)) ||
                     message.progress === "startup_timeout" || message.progress === "login_timeout") {
            this.#record(message.progress);
            if (!session.address && !session.verifying) {
              if (message.progress === "setup" && !session.routing) {
                session.routing = true;
                this.#publish("connecting", { status: `Connecting to ${mode === "mixnet" ? "Mixnet" : "Fast"}…` });
              } else if (message.progress === "verifying") {
                session.verifying = true;
                this.#publish("connecting", { status: "Checking the connection…" });
              }
            }
          } else if (session.authenticated && message.countries) {
            this.#countries = message.countries;
          } else if (session.authenticated && privateRoute.test(message.ready)) {
            if (previousExit && (!message.endpoints?.exit?.id || message.endpoints.exit.id === previousExit)) {
              session.error = "no_alternative";
              return;
            }
            this.#countries = message.endpoints?.countries;
            this.#route(message.ready);
            session.address = message.ready;
            session.proxyPid = message.proxy_pid;
            this.#record("connected");
            const change = previousExit ? "exit" : switched ? "mode" : "connect";
            this.#publish("connected", { endpoints: message.endpoints, change });
            this.update("check");
          }
        }
      }
    } catch {
      session.error = failure;
    } finally {
      this.#stop(session);
      if (this.#session === session) {
        if (["invalid", "subscription", "devices"].includes(session.error)) {
          this.#code = "";
          this.#countries = undefined;
        }
        this.#session = null;
        this.#route(blocked);
        const known = typeof session.error === "string" && Object.hasOwn(errors, session.error);
        const bandwidth = bandwidthFailures.has(session.error);
        const errorKind = bandwidth ? "bandwidth" : known ? session.error : "unavailable";
        const detail = bandwidth || session.error === "directory" ? session.error : errorKind;
        this.#record(`error-${detail}`);
        this.#publish("offline", { error: errors[errorKind], errorKind });
      }
    }
  }
}

export const Nym = new NymConnection();
Services.obs.addObserver(() => Nym.endSession(), "quit-application-granted");
