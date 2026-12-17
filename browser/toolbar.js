window.addEventListener("DOMContentLoaded", () => {
  const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
  const button = document.createXULElement("toolbarbutton");
  button.id = "nym-route";
  button.className = "toolbarbutton-1 chromeclass-toolbar-additional";
  button.setAttribute("tooltiptext", "Manage Nym connection");
  button.setAttribute("removable", "false");
  button.addEventListener("command", () => {
    const home = "about:mullvad-browser";
    const existing = gBrowser.tabs.find(tab => tab.linkedBrowser.currentURI.spec === home);
    if (existing) {
      gBrowser.selectedTab = existing;
    } else {
      openTrustedLinkIn(home, "tab");
    }
  });
  document.getElementById("PanelUI-button").before(button);
  const unsubscribe = Nym.subscribe(({ phase, mode }) => {
    const label = phase === "connected" ? (mode === "mixnet" ? "Mixnet" : "Fast") :
      phase === "connecting" ? "Connecting…" : "Offline";
    button.setAttribute("label", label);
    button.setAttribute("aria-label", `Nym: ${label}. Manage connection`);
    button.setAttribute("phase", phase);
  });
  window.addEventListener("unload", unsubscribe, { once: true });
}, { once: true });
