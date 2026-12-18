window.NymLogin = {
  request() {
    const dialog = document.getElementById("nym-login-template").content.firstElementChild.cloneNode(true);
    document.body.append(dialog);
    const field = dialog.querySelector("#nym-code");
    const count = dialog.querySelector("#nym-count");
    const meter = dialog.querySelector("#nym-meter");
    const error = dialog.querySelector("#nym-code-error");
    const viewport = document.getElementById("tabbrowser-tabbox");
    const events = new AbortController();
    const { signal } = events;
    const { promise, resolve } = Promise.withResolvers();

    function finish(value) {
      if (signal.aborted) return;
      events.abort();
      field.value = "";
      dialog.close();
      dialog.remove();
      resolve(value);
    }
    function cancel() {
      finish(null);
    }
    function fit() {
      const rect = viewport.getBoundingClientRect();
      dialog.style.inset = `${rect.top}px auto auto ${rect.left}px`;
      dialog.style.width = `${rect.width}px`;
      dialog.style.height = `${rect.height}px`;
    }
    function update() {
      const words = field.value.trim().split(/\s+/).filter(Boolean);
      count.textContent = `${words.length} / 24 words`;
      const invalid = words.some(word => !/^[a-z]+$/.test(word));
      meter.style.setProperty("--progress", `${Math.min(100, words.length / 24 * 100)}%`);
      error.textContent = invalid ? "Use lowercase words separated by spaces." :
        words.length > 24 ? "Your access code should have exactly 24 words." : "";
      return !invalid && words.length === 24;
    }
    function submit() {
      if (!update()) {
        if (!error.textContent) error.textContent = "Enter all 24 words to continue.";
        field.focus();
        return;
      }
      finish(field.value);
    }
    const progress = { onLocationChange: cancel };
    gBrowser.addProgressListener(progress);
    const observer = new ResizeObserver(fit);
    observer.observe(viewport);
    signal.addEventListener("abort", () => {
      observer.disconnect();
      gBrowser.removeProgressListener(progress);
    });
    for (const name of ["TabSelect", "unload"]) {
      window.addEventListener(name, cancel, { signal });
    }
    window.addEventListener("deactivate", () => { field.revealPassword = false; }, { signal });
    dialog.addEventListener("cancel", cancel, { signal });
    dialog.querySelector("#nym-back-login").addEventListener("click", cancel, { signal });
    dialog.querySelector("#nym-submit").addEventListener("click", submit, { signal });
    field.addEventListener("input", update, { signal });
    field.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing) {
        event.preventDefault();
        submit();
      }
    }, { signal });
    field.addEventListener("paste", event => {
      const text = event.clipboardData.getData("text/plain");
      if (!/[\r\n]/.test(text)) return;
      event.preventDefault();
      const normalized = text.replace(/\s+/g, " ");
      if (field.value.length - field.selectionEnd + field.selectionStart + normalized.length > field.maxLength) {
        error.textContent = "Your access code should have exactly 24 words.";
        return;
      }
      field.setRangeText(normalized, field.selectionStart, field.selectionEnd, "end");
      update();
    }, { signal });
    try {
      fit();
      dialog.showModal();
      field.focus();
    } catch (e) {
      cancel();
      throw e;
    }
    return { promise, cancel };
  },
};
