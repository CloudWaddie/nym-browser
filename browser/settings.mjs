import { Preferences } from "chrome://global/content/preferences/Preferences.mjs";
import { SettingGroupManager } from "chrome://browser/content/preferences/config/SettingGroupManager.mjs";

const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
let state;
let mode;

function connect() {
  Nym.connect(mode, window.browsingContext.topChromeWindow);
}

Preferences.addSetting({
  id: "nymOptions",
  setup(emitChange) {
    const changed = () => emitChange();
    Services.prefs.addObserver("nym.mixnet.options", changed);
    return () => Services.prefs.removeObserver("nym.mixnet.options", changed);
  },
  getControlConfig(config) {
    try {
      const count = Object.keys(Nym.options).length;
      config.l10nId = count ? "nym-custom-options" : "nym-options";
      config.l10nArgs = { count };
    } catch {
      config.l10nId = "nym-invalid-options";
    }
    return config;
  },
});

Preferences.addSetting({
  id: "nymStatus",
  setup(emitChange) {
    return Nym.subscribe(next => {
      if (next.phase !== "offline" || next.mode !== state?.mode) {
        mode = next.mode;
      }
      state = next;
      emitChange();
    });
  },
  getControlConfig(config) {
    const { phase, error } = state;
    const icons = { offline: "blocked", connecting: "loading", connected: "check-filled" };
    config.iconSrc = `chrome://global/skin/icons/${error ? "warning" : icons[phase]}.svg`;
    config.l10nId = error ? "nym-error" : `nym-${phase}`;
    config.l10nArgs = { error: error || "" };
    return config;
  },
});

Preferences.addSetting({
  id: "nymAction",
  deps: ["nymStatus"],
  getControlConfig(config) {
    const actions = {
      offline: state.authenticated || state.remembered ? "nym-connect" : "nym-login",
      connecting: "nym-cancel",
      connected: "nym-disconnect",
    };
    config.l10nId = actions[state.phase];
    config.controlAttrs = { type: state.phase === "offline" ? "primary" : "default" };
    return config;
  },
  onUserClick() {
    if (state.phase === "offline") {
      connect();
    } else {
      Nym.disconnect();
    }
  },
});

Preferences.addSetting({
  id: "nymAccount",
  deps: ["nymStatus"],
  visible: () => state.authenticated,
});

Preferences.addSetting({
  id: "nymLogout",
  onUserClick: () => Nym.logout(),
});

Preferences.addSetting({
  id: "nymSavedLogin",
  deps: ["nymStatus"],
  visible: () => state.remembered && state.phase !== "connecting",
});

Preferences.addSetting({
  id: "nymForget",
  onUserClick: () => Nym.forgetLogin(window.browsingContext.topChromeWindow),
});

Preferences.addSetting({ id: "nymLog" });

Preferences.addSetting({
  id: "nymViewLog",
  onUserClick() {
    gSubDialog.open("chrome://browser/content/nym/connection-log.xhtml");
  },
});

Preferences.addSetting({
  id: "nymMode",
  deps: ["nymStatus"],
  get: () => mode,
  set(value) {
    mode = value;
    if (state.phase !== "offline") {
      connect();
    }
  },
});

Preferences.addSetting({
  id: "nymAdvanced",
  onUserClick() {
    gSubDialog.open("chrome://browser/content/nym/advanced.xhtml");
  },
});

Preferences.addSetting({
  id: "nymAnimations",
  setup(emitChange) {
    const changed = () => emitChange();
    Services.prefs.addObserver("nym.animations.enabled", changed);
    return () => Services.prefs.removeObserver("nym.animations.enabled", changed);
  },
  get: () => Services.prefs.getBoolPref("nym.animations.enabled", true),
  set: value => Services.prefs.setBoolPref("nym.animations.enabled", value),
});

Preferences.addSetting({ id: "nymPreview" });

Preferences.addSetting({
  id: "nymReplay",
  deps: ["nymStatus"],
  disabled: () => state.phase === "connecting",
  onUserClick: () => window.browsingContext.topChromeWindow.NymMotion.replay(),
});

Preferences.addSetting({
  id: "nymUpdateStatus",
  deps: ["nymStatus"],
  getControlConfig(config) {
    const { status, version } = state.update;
    config.l10nId = status === "available" && version != null
      ? "nym-update-version" : `nym-update-${status}`;
    config.l10nArgs = { version: String(version ?? "") };
    return config;
  },
});

Preferences.addSetting({
  id: "nymUpdateAction",
  deps: ["nymStatus"],
  visible: () => Nym.canRestart || (state.phase === "connected" && !["staged", "staging", "unsupported"].includes(state.update.status)),
  disabled: () => state.update.status === "checking",
  getControlConfig(config) {
    config.l10nId = Nym.canRestart ? "nym-restart" :
      state.update.status === "available" ? "nym-stage" : "nym-check";
    return config;
  },
  onUserClick() {
    if (Nym.canRestart) Nym.restart();
    else Nym.update(state.update.status === "available" ? "stage" : "check");
  },
});

SettingGroupManager.registerGroups({
  nymConnection: {
    l10nId: "nym-connection",
    items: [
      {
        id: "nymStatus",
        control: "moz-box-item",
        controlAttrs: { "aria-live": "polite" },
        items: [{ id: "nymAction", control: "moz-button", slot: "actions" }],
      },
      {
        id: "nymAccount",
        control: "moz-box-item",
        l10nId: "nym-account",
        items: [{ id: "nymLogout", control: "moz-button", slot: "actions", l10nId: "nym-logout" }],
      },
      {
        id: "nymSavedLogin",
        control: "moz-box-item",
        l10nId: "nym-saved-login",
        items: [{ id: "nymForget", control: "moz-button", slot: "actions", l10nId: "nym-forget" }],
      },
      {
        id: "nymLog",
        control: "moz-box-item",
        l10nId: "nym-log",
        items: [{ id: "nymViewLog", control: "moz-button", slot: "actions", l10nId: "nym-view-log" }],
      },
    ],
  },
  nymModes: {
    l10nId: "nym-modes",
    items: [{
      id: "nymMode",
      control: "moz-radio-group",
      l10nId: "nym-mode",
      options: [
        { value: "mixnet", l10nId: "nym-mixnet" },
        { value: "fast", l10nId: "nym-fast" },
      ],
    }, {
      id: "nymOptions",
      control: "moz-box-item",
      items: [{ id: "nymAdvanced", control: "moz-button", slot: "actions", l10nId: "nym-advanced" }],
    }],
  },
  nymAppearance: {
    l10nId: "nym-appearance",
    items: [
      { id: "nymAnimations", control: "moz-toggle", l10nId: "nym-animations" },
      {
        id: "nymPreview",
        control: "moz-box-item",
        l10nId: "nym-preview",
        items: [{ id: "nymReplay", control: "moz-button", slot: "actions", l10nId: "nym-replay" }],
      },
    ],
  },
  nymUpdates: {
    l10nId: "nym-updates",
    items: [{
      id: "nymUpdateStatus",
      control: "moz-box-item",
      controlAttrs: { "aria-live": "polite" },
      items: [{ id: "nymUpdateAction", control: "moz-button", slot: "actions" }],
    }],
  },
});
