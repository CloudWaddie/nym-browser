import { Nym } from "resource://gre/modules/Nym.sys.mjs";

export class AboutMullvadBrowserParent extends JSWindowActorParent {
  #unsubscribe;
  #stopMotion;

  receiveMessage({ name, data }) {
    const browser = this.browsingContext.top.embedderElement;
    if (!browser || this.browsingContext.parent ||
        this.manager.documentURI.spec !== "about:mullvad-browser") {
      return;
    }
    if (name === "Nym:Subscribe") {
      const chrome = this.browsingContext.topChromeWindow;
      const motion = () => this.sendAsyncMessage("Nym:Motion", {
        enabled: !!chrome.NymMotion?.enabled,
        scene: chrome.NymMotion?.scene,
      });
      chrome.addEventListener("NymMotionChange", motion);
      this.#stopMotion = () => chrome.removeEventListener("NymMotionChange", motion);
      motion();
      let initial = true;
      this.#unsubscribe ??= Nym.subscribe(({ phase, mode, error, authenticated, awaitingCode, remembered, status }) => {
        const win = this.browsingContext.topChromeWindow;
        if (initial && phase === "connected" && browser === win?.gBrowser?.selectedBrowser &&
            win.document.hasFocus() && !win.gURLBar.focused) {
          win.gURLBar.focus();
        }
        initial = false;
        this.sendAsyncMessage("Nym:State", {
          phase, mode, error, authenticated, awaitingCode, remembered, status, elapsed: Nym.connectingSeconds,
        });
      });
      return;
    }
    const win = this.browsingContext.topChromeWindow;
    if (browser !== win?.gBrowser?.selectedBrowser || !this.manager.isCurrentGlobal) {
      return;
    }
    if (name === "Nym:Connect") {
      Nym.connect(data, win);
    } else if (name === "Nym:Disconnect") {
      Nym.disconnect();
    } else if (name === "Nym:NewTab" && win.document.hasFocus()) {
      if (data === "search") win.gURLBar.select();
      if (data === "route") win.document.getElementById("nym-route").doCommand();
      if (data === "log") win.document.getElementById("nym-show-log").click();
      if (data === "settings") win.openPreferences("paneNym");
    }
  }

  preloadedRemoved() {}

  didDestroy() {
    this.#stopMotion?.();
    this.#unsubscribe?.();
  }
}
