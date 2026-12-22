window.NymLogin = {
  open(template, cancel, modal = true) {
    const dialog = document.getElementById(template).content.firstElementChild.cloneNode(true);
    document.body.append(dialog);
    const viewport = document.getElementById("tabbrowser-tabbox");
    const events = new AbortController();
    const { signal } = events;

    function close() {
      if (signal.aborted) return;
      if (template === "nym-login-template") {
        window.NymMotion?.rememberOrigin(dialog.querySelector("#nym-code"));
      }
      events.abort();
      dialog.close();
      dialog.remove();
    }
    function fit() {
      const rect = viewport.getBoundingClientRect();
      const bounds = document.getElementById("main-window").getBoundingClientRect();
      const right = bounds.right - rect.right;
      const bottom = bounds.bottom - rect.bottom;
      dialog.style.inset = `${rect.top}px ${right}px ${bottom}px ${rect.left}px`;
    }
    const progress = { onLocationChange: close };
    gBrowser.addProgressListener(progress);
    const observer = new ResizeObserver(fit);
    observer.observe(viewport);
    signal.addEventListener("abort", () => {
      observer.disconnect();
      gBrowser.removeProgressListener(progress);
    });
    for (const name of ["TabSelect", "unload"]) {
      window.addEventListener(name, close, { signal });
    }
    dialog.addEventListener("cancel", cancel ?? close, { signal });
    try {
      fit();
      if (modal) dialog.showModal();
      else dialog.open = true;
    } catch (e) {
      close();
      throw e;
    }
    return { dialog, signal, close };
  },

  request({ unlock, forget }) {
    const { promise, resolve } = Promise.withResolvers();
    const { dialog, signal, close } = this.open("nym-login-template");
    const field = dialog.querySelector("#nym-code");
    const count = dialog.querySelector("#nym-count");
    const meter = dialog.querySelector("#nym-meter");
    const error = dialog.querySelector("#nym-code-error");
    const remember = dialog.querySelector("#nym-remember");
    const passwords = dialog.querySelector("#nym-passwords");
    const password = dialog.querySelector("#nym-password");
    const confirm = dialog.querySelector("#nym-confirm");
    const submitButton = dialog.querySelector("#nym-submit");
    const forgetButton = dialog.querySelector("#nym-forget");
    const note = dialog.querySelector("#nym-login-note");
    const sessionNote = note.textContent;

    signal.addEventListener("abort", () => {
      field.value = password.value = confirm.value = "";
      resolve(null);
    });
    function render() {
      const locked = !!unlock;
      dialog.setAttribute("aria-labelledby", locked ? "nym-password-label" : "nym-login-label");
      dialog.querySelector("#nym-entry").hidden = locked;
      dialog.querySelector("#nym-remember-label").hidden = locked;
      passwords.hidden = !locked && !remember.checked;
      confirm.hidden = locked;
      password.placeholder = locked ? "Enter your local password" : "At least 12 characters";
      forgetButton.hidden = !locked;
      submitButton.textContent = locked ? "Unlock and connect" : "Log in and connect";
      note.textContent = locked ? "Your password unlocks the saved code on this device. If you’ve forgotten it, you’ll need your 24 words." :
        remember.checked ? "This registers your browser and saves your code encrypted on this device. Use a unique password to unlock it after you quit." : sessionNote;
      password.value = confirm.value = error.textContent = "";
      (passwords.hidden ? field : password).focus();
    }
    remember.addEventListener("change", render, { signal });
    forgetButton.addEventListener("click", () => {
      if (forget()) {
        unlock = null;
        render();
      }
    }, { signal });
    function update() {
      const words = field.value.trim().split(/\s+/).filter(Boolean);
      count.textContent = `${words.length} / 24 words`;
      const invalid = words.some(word => !/^[a-z]+$/.test(word));
      meter.style.setProperty("--progress", `${Math.min(100, words.length / 24 * 100)}%`);
      error.textContent = invalid ? "Use lowercase words separated by spaces." :
        words.length > 24 ? "Your access code should have exactly 24 words." : "";
      return !invalid && words.length === 24;
    }
    async function submit() {
      if (submitButton.disabled) return;
      if (unlock) {
        if (!password.value) {
          error.textContent = "Enter your local unlock password.";
          password.focus();
          return;
        }
        submitButton.disabled = forgetButton.disabled = password.disabled = true;
        submitButton.textContent = "Unlocking…";
        error.textContent = "";
        try {
          const code = await unlock(password.value);
          if (signal.aborted) return;
          resolve(code);
          close();
        } catch {
          if (signal.aborted) return;
          submitButton.disabled = forgetButton.disabled = password.disabled = false;
          render();
          error.textContent = "Wrong password or unreadable saved login. Try again or forget it and enter your code.";
        }
        return;
      }
      if (!update()) {
        if (!error.textContent) error.textContent = "Enter all 24 words to continue.";
        field.focus();
        return;
      }
      if (remember.checked) {
        if ([...password.value.trim()].length < 12 ||
            password.value.trim().replace(/\s+/g, " ") === field.value.trim().replace(/\s+/g, " ")) {
          error.textContent = "Choose a separate password with at least 12 characters.";
          password.focus();
          return;
        }
        if (password.value !== confirm.value) {
          error.textContent = "The passwords don’t match.";
          confirm.focus();
          return;
        }
      }
      resolve({ code: field.value, password: remember.checked ? password.value : null });
      close();
    }
    window.addEventListener("deactivate", () => {
      field.revealPassword = password.revealPassword = confirm.revealPassword = false;
    }, { signal });
    dialog.querySelector("#nym-back-login").addEventListener("click", close, { signal });
    submitButton.addEventListener("click", submit, { signal });
    field.addEventListener("input", update, { signal });
    dialog.addEventListener("keydown", event => {
      if (event.key === "Enter" && !event.isComposing && event.target.type === "password") {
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
    render();
    return { promise, cancel: close };
  },

  follow(nym, mode) {
    const view = this.open("nym-progress-template", cancel, false);
    const { dialog, signal, close } = view;
    const title = dialog.querySelector("#nym-step");
    const subtitle = dialog.querySelector("#nym-detail");
    const retry = dialog.querySelector("#nym-retry");
    const back = dialog.querySelector("#nym-cancel");
    const log = dialog.querySelector("#nym-progress-log");
    log.hidden = false;
    log.addEventListener("click", () => document.getElementById("nym-show-log").click(), { signal });
    const showElapsed = window.NymElapsed(dialog.querySelector(".nym-elapsed"), signal);
    const finish = window.NymMotion?.play(view);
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
          (dialog.dataset.step === "error" && !error)) {
        close();
        return;
      }
      showElapsed(nym.connectingSeconds);
      if (error) {
        window.NymMotion?.stop();
        const [heading, detail] = {
          invalid: ["Incorrect access code", "Check the spelling and order of all 24 words, then enter your code again."],
          devices: ["Couldn’t add this browser", "Check your device slots in NymVPN. If they’re full, remove an unused device and try again."],
          subscription: ["Paid subscription required", "Subscribe or renew your NymVPN plan at nym.com, then log in again."],
        }[errorKind] || [authenticated ? "Couldn’t connect" : "Couldn’t log in", error];
        dialog.dataset.step = "error";
        dialog.toggleAttribute("data-invalid", errorKind === "invalid");
        title.textContent = heading;
        subtitle.textContent = detail;
        retry.textContent = errorKind === "invalid" ? "Enter code again" : "Try again";
        retry.hidden = false;
        back.textContent = "Back";
        if (!document.getElementById("nym-log-frame")) retry.focus();
      } else if (phase === "connected") {
        dialog.dataset.step = "success";
        if (finish) finish();
        else close();
      } else {
        dialog.dataset.step = authenticated ? "routing" : "checking";
        title.textContent = state.status;
      }
    });
    signal.addEventListener("abort", unsubscribe);
  },
};
