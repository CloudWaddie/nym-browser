export class AboutMullvadBrowserChild extends JSWindowActorChild {
  handleEvent(event) {
    if (event.type === "DOMContentLoaded") {
      this.sendAsyncMessage("Nym:Subscribe");
    } else if (event.isTrusted && event.button === 0) {
      const action = event.target.closest("button")?.id;
      if (action === "login" || action === "guest") {
        this.sendAsyncMessage("Nym:Connect", action === "login" ? "fast" : "mixnet");
      } else if (action === "disconnect") {
        this.sendAsyncMessage("Nym:Disconnect");
      } else if (action === "browse") {
        this.sendAsyncMessage("Nym:Browse");
      }
    }
  }

  receiveMessage({ name, data }) {
    if (name === "Nym:State") {
      const win = this.contentWindow;
      win.dispatchEvent(new win.CustomEvent("NymState", { detail: Cu.cloneInto(data, win) }));
    }
  }
}
