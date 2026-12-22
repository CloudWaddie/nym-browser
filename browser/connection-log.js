const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");

window.addEventListener("DOMContentLoaded", () => {
  const dialog = document.getElementById("connection-log");
  const copy = dialog.getButton("extra1");
  const clear = dialog.getButton("extra2");
  const history = document.getElementById("history");
  const list = document.getElementById("events");
  const empty = document.getElementById("empty");
  const feedback = document.getElementById("feedback");
  const waiting = document.getElementById("waiting");
  if (window.frameElement?.id === "nym-log-frame") {
    document.documentElement.classList.add("panel");
    for (const type of ["dialogaccept", "dialogcancel"]) {
      document.addEventListener(type, event => {
        event.preventDefault();
        window.frameElement.closest("panel").hidePopup();
      });
    }
  }
  document.l10n.setAttributes(copy, "nym-log-copy");
  document.l10n.setAttributes(clear, "nym-log-clear");
  let revision = 0;
  let text = "";
  let timer;

  function severity(event) {
    if (event.startsWith("error-")) return "ERR";
    if (/_(failed|timeout|missing|unavailable|mismatch|retry)$/.test(event)) return "WARN";
    if (["fast", "mixnet", "connected", "cancelled", "disconnected"].includes(event)) return "NOTICE";
    return "INFO";
  }

  async function render(events) {
    const current = ++revision;
    window.clearInterval(timer);
    waiting.textContent = "";
    text = "";
    copy.disabled = true;
    clear.disabled = !events.length;
    feedback.removeAttribute("data-l10n-id");
    feedback.textContent = "";
    empty.hidden = !!events.length;
    if (!events.length) {
      list.replaceChildren();
      return;
    }
    const messages = await document.l10n.formatValues(events.map(({ event }) => ({ id: `nym-log-${event}` })));
    if (current !== revision) return;
    const lines = events.map(({ event, elapsed }, index) =>
      `+${elapsed.toFixed(1)}s [${severity(event)}] (${event}) ${messages[index]}`);
    const atEnd = history.scrollHeight - history.clientHeight - history.scrollTop < 8;
    list.replaceChildren(...lines.map((line, index) => {
      const item = document.createElementNS("http://www.w3.org/1999/xhtml", "li");
      const { event } = events[index];
      if (event === "fast" || event === "mixnet") item.className = "attempt";
      if (severity(event) === "WARN") item.className = "warning";
      if (event.startsWith("error-")) item.className = "failure";
      if (event === "connected") item.className = "success";
      item.textContent = line;
      return item;
    }));
    if (atEnd) history.scrollTop = history.scrollHeight;
    text = lines.join("\n");
    copy.disabled = false;
    const last = events.at(-1).event;
    if (!["connected", "cancelled", "disconnected"].includes(last) && !last.startsWith("error-")) {
      const update = () => {
        const seconds = Nym.waitingSeconds;
        waiting.textContent = seconds >= 3 ? `[INFO] Waiting ${seconds}s since (${last})` : "";
      };
      update();
      timer = window.setInterval(update, 1000);
    }
  }

  document.addEventListener("dialogextra1", () => {
    if (!text) return;
    try {
      const output = waiting.textContent ? `${text}\n${waiting.textContent}` : text;
      Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(output);
      document.l10n.setAttributes(feedback, "nym-log-copied");
    } catch {
      document.l10n.setAttributes(feedback, "nym-log-copy-failed");
    }
  });
  document.addEventListener("dialogextra2", () => Nym.clearLog());
  const unsubscribe = Nym.subscribeLog(render);
  window.addEventListener("unload", () => {
    revision++;
    window.clearInterval(timer);
    unsubscribe();
  }, { once: true });
}, { once: true });
