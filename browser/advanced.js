const { Nym } = ChromeUtils.importESModule("resource://gre/modules/Nym.sys.mjs");
const byId = id => document.getElementById(id);
const controls = new Map();
let selectedGroup = 0;

function element(tag, text) {
  const node = document.createElementNS("http://www.w3.org/1999/xhtml", tag);
  if (text) {
    node.textContent = text;
  }
  return node;
}

function fieldControl(field, index, fields) {
  const label = element("label");
  const row = element("div");
  const parent = field.requires?.replace(/^!/, "");
  row.className = parent && fields[index - 1]?.id === parent ? "row dependent" : "row";
  label.htmlFor = field.id;
  const caption = element("span", field.label);
  const input = element(field.choices || field.kind === "country" ? "select" : "input");
  input.id = field.id;
  if (field.kind === "country" || field.choices) {
    let choices = field.choices;
    if (field.kind === "country") {
      const regions = new Intl.DisplayNames(["en"], { type: "region", fallback: "none" });
      const entries = countries.map(code => code.toUpperCase())
        .map(code => [code, regions.of(code)]).filter(([, name]) => name);
      choices = { "": "Automatic", ...Object.fromEntries(entries.sort((a, b) => a[1].localeCompare(b[1]))) };
    }
    for (const [value, name] of Object.entries(choices)) {
      const option = element("option", name);
      option.value = value;
      input.append(option);
    }
  } else if (field.kind === "identity") {
    input.type = "text";
    input.maxLength = 44;
    input.placeholder = "Automatic";
    input.spellcheck = false;
    input.autocomplete = "off";
    label.className = "identity";
  } else if (typeof field.value === "boolean") {
    input.type = "checkbox";
  } else {
    input.type = "number";
    input.min = field.min;
    input.max = field.max;
    input.step = field.step ?? 1;
    input.required = field.value !== null;
    input.placeholder = field.placeholder ?? "";
  }
  if (input.type === "checkbox") {
    label.append(input, caption);
  } else {
    label.append(caption, input);
  }
  if (field.unit || input.type === "number" || input.type === "select-one") {
    label.append(element("small", field.unit));
  }
  controls.set(field, input);
  const reset = element("button", "Reset");
  reset.type = "button";
  reset.className = "reset";
  reset.setAttribute("aria-label", `Reset ${field.label}`);
  reset.addEventListener("click", () => {
    setValue(field, input, field.value);
    refresh();
    input.focus();
  });
  row.append(label, reset);
  return row;
}

function selectGroup(index) {
  selectedGroup = index;
  byId("filter").value = "";
  byId("modified").checked = false;
  refresh();
  byId("fields").scrollTop = 0;
}

function filterFields() {
  const query = byId("filter").value.toLowerCase().trim();
  const modified = byId("modified").checked;
  const searching = query || modified;
  let matches = 0;
  for (const [index, group] of groups.entries()) {
    const button = byId("sections").children[index];
    if (!searching && index === selectedGroup) {
      button.setAttribute("aria-current", "page");
    } else {
      button.removeAttribute("aria-current");
    }
    const section = byId("fields").children[index];
    let count = 0;
    for (const field of group.fields) {
      const row = controls.get(field).closest(".row");
      row.hidden = (modified && !row.hasAttribute("data-changed")) ||
        !`${group.title} ${field.label} ${field.id}`.toLowerCase().includes(query);
      if (!row.hidden) count++;
    }
    section.hidden = searching ? !count : index !== selectedGroup;
    section.querySelector("h3").hidden = !searching;
    section.querySelector("p").hidden = !!searching;
    matches += count;
  }
  byId("empty").hidden = matches !== 0;
}

function values() {
  const options = {};
  for (const [field, input] of controls) {
    let value = input.value.trim();
    if (input.type === "checkbox") {
      value = field.invert ? !input.checked : input.checked;
    } else if (field.value === null && !value) {
      value = null;
    } else if (input.type === "number") {
      value = input.valueAsNumber;
    }
    options[field.id] = value;
  }
  return options;
}

function refresh() {
  const options = values();
  byId("message").textContent = "";
  const reduced = options["traffic.disable_mix_hops"] || options["traffic.deterministic_route_selection"] ||
    options["traffic.disable_main_poisson_packet_distribution"] || options["cover_traffic.disable_loop_cover_traffic_stream"] ||
    !options["socks.send_anonymously"] || options["traffic.secondary_packet_size"] !== null;
  byId("warning").toggleAttribute("data-reduced", reduced);
  byId("warning").textContent = reduced ?
    "These changes can reduce anonymity. Saving reconnects an active Mixnet session." :
    "Custom settings can make your traffic easier to identify. Saving reconnects an active Mixnet session.";
  for (const [field, input] of controls) {
    const row = input.closest(".row");
    const changed = options[field.id] !== field.value;
    row.toggleAttribute("data-changed", changed);
    row.querySelector(".reset").hidden = !changed;
    if (field.requires) {
      const key = field.requires;
      input.disabled = key.startsWith("!") ? !!options[key.slice(1)] : !options[key];
    }
  }
  filterFields();
}

function setValue(field, input, value) {
  if (input.type === "checkbox") {
    input.checked = field.invert ? !value : value;
  } else {
    input.value = value ?? "";
    if (field.kind === "country" && value && input.selectedIndex === -1) {
      const previous = element("option", `Unknown region (${value})`);
      previous.value = value;
      previous.disabled = true;
      input.append(previous);
      input.value = value;
    }
  }
}

function load(options) {
  for (const [field, input] of controls) {
    setValue(field, input, options[field.id] ?? field.value);
  }
  refresh();
}

async function accept(event) {
  event.preventDefault();
  const dialog = byId("mixnet");
  const save = dialog.getButton("accept");
  if (save.disabled) {
    return;
  }
  const changes = values();
  for (const [field, input] of controls) {
    if (!input.checkValidity() || (input.type === "number" && Number.isNaN(changes[field.id]))) {
      selectGroup(groups.findIndex(group => group.fields.includes(field)));
      input.focus();
      byId("message").textContent = `${field.label}: ${input.validationMessage || "Enter a valid number."}`;
      return;
    }
    if (changes[field.id] === field.value) {
      delete changes[field.id];
    }
  }
  save.disabled = true;
  try {
    const error = await Nym.validateOptions(changes);
    if (window.closed) {
      return;
    }
    if (error) {
      byId("message").textContent = error;
      byId("message").scrollIntoView({ block: "nearest" });
      return;
    }
    Nym.saveOptions(changes, window.browsingContext.topChromeWindow);
    window.close();
  } catch {
    byId("message").textContent = "Could not verify these settings. No changes were saved.";
  } finally {
    save.disabled = false;
  }
}

window.addEventListener("DOMContentLoaded", () => {
  for (const [index, group] of groups.entries()) {
    const button = element("button", group.title);
    button.type = "button";
    button.addEventListener("click", () => selectGroup(index));
    byId("sections").append(button);
    const section = element("div");
    section.append(element("h3", group.title), element("p", group.description), ...group.fields.map(fieldControl));
    byId("fields").append(section);
  }
  const empty = element("p", "No matching settings.");
  empty.id = "empty";
  byId("fields").append(empty);
  try {
    load(Nym.options);
  } catch {
    load({});
    byId("message").textContent = "Saved settings could not be read. Save to restore defaults.";
  }
  byId("fields").addEventListener("input", refresh);
  byId("search").addEventListener("input", () => {
    filterFields();
    byId("fields").scrollTop = 0;
  });
  document.addEventListener("dialogextra1", () => load({}));
  document.addEventListener("dialogaccept", accept);
}, { once: true });
