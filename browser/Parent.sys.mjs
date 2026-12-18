import { Nym } from "resource://gre/modules/Nym.sys.mjs";

export class AboutMullvadBrowserParent extends JSWindowActorParent {
  #unsubscribe;

  receiveMessage({ name, data }) {
    const browser = this.browsingContext.top.embedderElement;
    if (!browser || this.browsingContext.parent ||
        this.manager.documentURI.spec !== "about:mullvad-browser") {
      return;
    }
    if (name === "Nym:Subscribe") {
      let initial = true;
      this.#unsubscribe ??= Nym.subscribe(({ phase, mode, error, authenticated, awaitingCode }) => {
        const win = this.browsingContext.topChromeWindow;
        if (initial && phase === "connected" && browser === win?.gBrowser?.selectedBrowser &&
            win.document.hasFocus() && !win.gURLBar.focused) {
          win.gURLBar.focus();
        }
        initial = false;
        this.sendAsyncMessage("Nym:State", { phase, mode, error, authenticated, awaitingCode });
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
    }
  }

  preloadedRemoved() {}

  didDestroy() {
    this.#unsubscribe?.();
  }
}
