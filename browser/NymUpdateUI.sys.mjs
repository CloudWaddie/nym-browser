import { AppMenuNotifications } from "resource://gre/modules/AppMenuNotifications.sys.mjs";
import { Nym } from "resource://gre/modules/Nym.sys.mjs";

let previous;
let notifiedVersion;

Nym.subscribe(({ update }) => {
  const { status, version } = update;
  const last = previous;
  previous = update;
  if (last?.status === status && last.version === version) {
    return;
  }
  if (last?.status === "available") {
    AppMenuNotifications.removeNotification("update-available");
  }
  if (last?.status === "staging") {
    AppMenuNotifications.removeNotification("update-downloading");
  }
  if (status === "available") {
    AppMenuNotifications.showNotification(
      "update-available",
      { callback: () => Nym.update("stage"), dismiss: false },
      null,
      { dismissed: version === notifiedVersion, popupIconURL: "chrome://branding/content/icon48.png" }
    );
    notifiedVersion = version;
  } else if (status === "staging") {
    AppMenuNotifications.showNotification(
      "update-downloading",
      { callback: win => win.openPreferences("paneNym"), dismiss: true },
      null,
      { dismissed: true }
    );
  } else if (last?.status === "staging" && ["staged", "error"].includes(status)) {
    const box = Services.wm.getMostRecentWindow("navigator:browser")?.gNotificationBox;
    const ready = status === "staged";
    box?.appendNotification("nym-update", {
      label: ready ? "Restart Nym Browser to install the verified update." :
        "The update failed. Try again in Nym Settings.",
      priority: ready ? box.PRIORITY_INFO_MEDIUM : box.PRIORITY_WARNING_MEDIUM,
    }).catch(console.error);
  }
});
