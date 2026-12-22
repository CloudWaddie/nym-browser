export class AboutMullvadBrowserChild extends JSWindowActorChild {
  handleEvent(event) {
    if (event.type === "DOMContentLoaded") {
      this.sendAsyncMessage("Nym:Subscribe");
    } else if (event.isTrusted && event.button === 0) {
      const action = event.target.closest("button")?.id;
      if (action === "login" || action === "fallback") {
        this.sendAsyncMessage("Nym:Connect", action === "fallback" ? "mixnet" : this.mode);
      } else if (action === "disconnect") {
        this.sendAsyncMessage("Nym:Disconnect");
      } else if (action === "search" || action === "route" || action === "settings" || action === "log") {
        this.sendAsyncMessage("Nym:NewTab", action);
      }
    }
  }

  receiveMessage({ name, data }) {
    if (name === "Nym:Motion") {
      const win = this.contentWindow;
      win.document.documentElement.toggleAttribute("nym-motion", data.enabled);
      win.dispatchEvent(new win.CustomEvent("NymSky", { detail: Cu.cloneInto(data.scene, win) }));
    }
    if (name === "Nym:State") {
      this.mode = data.mode;
      const win = this.contentWindow;
      win.dispatchEvent(new win.CustomEvent("NymState", { detail: Cu.cloneInto(data, win) }));
    }
  }
}
