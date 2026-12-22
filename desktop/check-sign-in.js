window.addEventListener("load", async () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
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
    await IOUtils.writeUTF8(PathUtils.join(PathUtils.profileDir, "sign-in-test.txt"),
      passed ? "opened" : state.errorKind || "no prompt");
  } finally {
    Services.startup.quit(Ci.nsIAppStartup.eForceQuit);
  }
}, { once: true });
