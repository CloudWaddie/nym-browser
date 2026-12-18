window.NymLogin = {
  open(template, cancel) {
    const dialog = document.getElementById(template).content.firstElementChild.cloneNode(true);
    document.body.append(dialog);
    const viewport = document.getElementById("tabbrowser-tabbox");
    const events = new AbortController();
    const { signal } = events;

    function close() {
      if (signal.aborted) return;
      events.abort();
      dialog.close();
      dialog.remove();
    }
    function fit() {
      const rect = viewport.getBoundingClientRect();
      dialog.style.inset = `${rect.top}px auto auto ${rect.left}px`;
      dialog.style.width = `${rect.width}px`;
      dialog.style.height = `${rect.height}px`;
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
    dialog.addEventListener("cancel", cancel, { signal });
    try {
      fit();
      dialog.showModal();
    } catch (e) {
      close();
      throw e;
    }
    return { dialog, signal, close };
  },

  request() {
    const { promise, resolve } = Promise.withResolvers();
    const { dialog, signal, close } = this.open("nym-login-template", cancel);
    const field = dialog.querySelector("#nym-code");
    const count = dialog.querySelector("#nym-count");
    const meter = dialog.querySelector("#nym-meter");
    const error = dialog.querySelector("#nym-code-error");

    function finish(value) {
      field.value = "";
      close();
      resolve(value);
    }
    function cancel() {
      finish(null);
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
    window.addEventListener("deactivate", () => { field.revealPassword = false; }, { signal });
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
    field.focus();
    return { promise, cancel };
  },

  follow(nym, mode) {
    const { dialog, signal, close } = this.open("nym-progress-template", cancel);
    const title = dialog.querySelector("#nym-step");
    const subtitle = dialog.querySelector("#nym-detail");
    const retry = dialog.querySelector("#nym-retry");
    const back = dialog.querySelector("#nym-cancel");
    const name = mode === "mixnet" ? "Mixnet" : "Fast";
    let timer;
    function cancel() {
      close();
      if (dialog.dataset.step !== "success") nym.disconnect();
    }
    back.addEventListener("click", cancel, { signal });
    retry.addEventListener("click", () => {
      close();
      nym.connect(mode, window);
    }, { signal });
    const unsubscribe = nym.subscribe(state => {
      const { phase, authenticated, error, errorKind } = state;
      if (state.mode !== mode || state.awaitingCode || (phase === "offline" && !error) ||
          (dialog.dataset.step === "success" && phase !== "connected") ||
          (dialog.dataset.step === "error" && !error)) {
        close();
        return;
      }
      if (error) {
        const [heading, detail] = {
          invalid: ["Incorrect access code", "Check the spelling and order of all 24 words, then enter your code again."],
          devices: ["Couldn’t add this browser", "Check your device slots in NymVPN. If they’re full, remove an unused device and try again."],
          subscription: ["Subscription required", "Activate or renew your NymVPN subscription, then log in again."],
        }[errorKind] || [authenticated ? "Couldn’t connect" : "Couldn’t log in", error];
        dialog.dataset.step = "error";
        dialog.toggleAttribute("data-invalid", errorKind === "invalid");
        title.textContent = heading;
        subtitle.textContent = detail;
        retry.textContent = errorKind === "invalid" ? "Enter code again" : "Try again";
        retry.hidden = false;
        back.textContent = "Back";
        retry.focus();
      } else if (phase === "connected") {
        if (dialog.dataset.step === "success") return;
        dialog.dataset.step = "success";
        title.textContent = "You’re connected";
        subtitle.textContent = `Browsing through ${name}`;
        back.hidden = true;
        dialog.close();
        dialog.show();
        timer = setTimeout(close, 1750);
      } else {
        dialog.dataset.step = authenticated ? "routing" : "checking";
        title.textContent = authenticated ? `Connecting to ${name}` : "Checking your code";
        subtitle.textContent = authenticated ? "Signed in. Setting up your route…" : "Verifying your NymVPN account…";
      }
    });
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      unsubscribe();
    });
  },
};
