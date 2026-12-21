const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");

window.addEventListener("DOMContentLoaded", () => {
  const dialog = document.getElementById("connection-log");
  const copy = dialog.getButton("extra1");
  const clear = dialog.getButton("extra2");
  const history = document.getElementById("history");
  const list = document.getElementById("events");
  const empty = document.getElementById("empty");
  const feedback = document.getElementById("feedback");
  document.l10n.setAttributes(copy, "nym-log-copy");
  document.l10n.setAttributes(clear, "nym-log-clear");
  let revision = 0;
  let text = "";

  async function render(events) {
    const current = ++revision;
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
    const lines = await document.l10n.formatValues(events.map(event => ({ id: `nym-log-${event}` })));
    if (current !== revision) return;
    const atEnd = history.scrollHeight - history.clientHeight - history.scrollTop < 8;
    list.replaceChildren(...lines.map((line, index) => {
      const item = document.createElementNS("http://www.w3.org/1999/xhtml", "li");
      const event = events[index];
      if (event === "fast" || event === "mixnet") item.className = "attempt";
      if (event.startsWith("error-")) item.className = "failure";
      if (event === "connected") item.className = "success";
      item.textContent = line;
      return item;
    }));
    if (atEnd) history.scrollTop = history.scrollHeight;
    text = lines.join("\n");
    copy.disabled = false;
  }

  document.addEventListener("dialogextra1", () => {
    if (!text) return;
    try {
      Cc["@mozilla.org/widget/clipboardhelper;1"].getService(Ci.nsIClipboardHelper).copyString(text);
      document.l10n.setAttributes(feedback, "nym-log-copied");
    } catch {
      document.l10n.setAttributes(feedback, "nym-log-copy-failed");
    }
  });
  document.addEventListener("dialogextra2", () => Nym.clearLog());
  const unsubscribe = Nym.subscribeLog(render);
  window.addEventListener("unload", () => {
    revision++;
    unsubscribe();
  }, { once: true });
}, { once: true });
