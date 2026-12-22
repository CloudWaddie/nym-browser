window.addEventListener("load", async () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
  async function checkWindowsHelper(options) {
    const { Subprocess } = ChromeUtils.importESModule("resource://gre/modules/Subprocess.sys.mjs");
    const command = PathUtils.join(Services.dirsvc.get("XREExeF", Ci.nsIFile).parent.path,
      "network", "nym-route", "nym-route.exe");
    const proc = await Subprocess.call({ command, arguments: ["mixnet"], ...options });
    async function startupFault() {
      if (!proc.stderr) return "";
      const faults = ["PermissionError", "OSError", "ImportError", "ModuleNotFoundError", "RuntimeError",
        "UnicodeEncodeError", "ValueError", "Failed to load Python", "Failed to execute script"];
      let fault = "";
      for (;;) {
        const chunk = await proc.stderr.readString();
        if (!chunk) return fault;
        fault ||= faults.find(name => chunk.includes(name));
      }
    }
    const fault = startupFault().catch(() => "stderr unavailable");
    try {
      let output = "";
      while (!output.includes("\n")) {
        const chunk = await proc.stdout.readString();
        if (!chunk) break;
        output += chunk;
      }
      if (!output) {
        const { exitCode } = await proc.wait();
        return `eof(${exitCode}) ${await fault}`;
      }
      return JSON.parse(output).account === true ? "prompt" : "unexpected";
    } catch {
      return "bad reply";
    } finally {
      await proc.stdin.close().catch(() => {});
    }
  }
  let state;
  let opened = false;
  try {
    await gBrowserInit.delayedStartupPromise;
    const deadline = ChromeUtils.now() + 30000;
    while (gBrowser.currentURI.spec !== "about:mullvad-browser" || !document.hasFocus()) {
      if (ChromeUtils.now() >= deadline) throw Error("Login page did not become active");
      await new Promise(resolve => window.setTimeout(resolve, 50));
    }
    Nym.subscribe(next => state = next);
    const request = window.NymLogin.request.bind(window.NymLogin);
    window.NymLogin.request = options => {
      const login = request(options);
      const field = document.getElementById("nym-code");
      opened = field?.closest("dialog")?.open && !field.value;
      login.cancel();
      return login;
    };
    await Nym.connect("mixnet", window);
    const passed = opened && state.phase === "offline" && !state.error && !state.authenticated;
    let result = passed ? "opened" : state.errorKind || "no prompt";
    if (result === "login_reply" && Services.appinfo.OS === "WINNT") {
      const environment = Object.fromEntries(["SystemRoot", "LOCALAPPDATA", "TEMP", "TMP"]
        .map(key => [key, Services.env.get(key)]));
      result += `, default: ${await checkWindowsHelper({})}`;
      result += `, piped stderr: ${await checkWindowsHelper({ stderr: "pipe" })}`;
      result += `, minimal environment: ${await checkWindowsHelper({ environment })}`;
    }
    await IOUtils.writeUTF8(PathUtils.join(PathUtils.profileDir, "sign-in-test.txt"), result);
  } finally {
    Services.startup.quit(Ci.nsIAppStartup.eForceQuit);
  }
}, { once: true });
