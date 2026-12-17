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
      this.#unsubscribe ??= Nym.subscribe(({ phase, mode, error }) => {
        this.sendAsyncMessage("Nym:State", { phase, mode, error });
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
    } else if (name === "Nym:Browse") {
      win.gURLBar.focus();
    }
  }

  preloadedRemoved() {}

  didDestroy() {
    this.#unsubscribe?.();
  }
}
