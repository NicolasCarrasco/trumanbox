// Small DOM toolkit shared by the panel and the viewer. Everything that shows
// API data goes through textContent; nothing here uses innerHTML.

import { t, getLang, setLang, onLangChange, languages } from "./i18n.js";

const SVG_NS = "http://www.w3.org/2000/svg";

/** h("button", {class: "btn", onclick: fn}, "Label", childNode) */
export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  if (props) {
    for (const [key, value] of Object.entries(props)) {
      if (value == null || value === false) continue;
      if (key === "class") el.className = value;
      else if (key === "dataset") Object.assign(el.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
      else if (key.includes("-") || key === "role" || key === "for") el.setAttribute(key, value === true ? "" : value);
      else if (key in el) el[key] = value;
      else el.setAttribute(key, value === true ? "" : value);
    }
  }
  append(el, children);
  return el;
}

export function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child == null || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

export function clear(el) {
  el.replaceChildren();
  return el;
}

// Stroke icons on a 24 grid. A string is a path; {c:[cx,cy,r]} a circle;
// {r:[x,y,w,h,rx]} a rectangle; {d, fill:true} a filled path.
const ICONS = {
  monitor: [{ r: [2, 3, 20, 14, 2] }, "M8 21h8M12 17v4"],
  plus: ["M12 5v14M5 12h14"],
  copy: [{ r: [9, 9, 13, 13, 2] }, "M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"],
  check: ["M20 6 9 17l-5-5"],
  eye: ["M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7Z", { c: [12, 12, 3] }],
  "eye-off": [
    "M3 3l18 18",
    "M10.6 5.1A10.9 10.9 0 0 1 12 5c6.5 0 10 7 10 7a17.6 17.6 0 0 1-3.2 4.2",
    "M6.6 6.6C3.7 8.5 2 12 2 12s3.5 7 10 7a10.7 10.7 0 0 0 4.9-1.2",
    "M9.9 9.9a3 3 0 0 0 4.2 4.2",
  ],
  play: ["M7 4.5v15l12-7.5z"],
  stop: [{ r: [5.5, 5.5, 13, 13, 2] }],
  revive: ["M21 12a9 9 0 1 1-2.64-6.36", "M21 3v6h-6"],
  trash: [
    "M3 6h18M8 6V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2",
    "M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6",
    "M10 11v6M14 11v6",
  ],
  plug: ["M9 2v6M15 2v6", "M6 8h12v3a6 6 0 0 1-12 0z", "M12 17v5"],
  open: ["M7 17 17 7", "M8 7h9v9"],
  sun: [
    { c: [12, 12, 4] },
    "M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
  ],
  moon: ["M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z"],
  x: ["M18 6 6 18M6 6l12 12"],
  key: [{ c: [8, 15, 4] }, "M10.8 12.2 20 3", "M16.5 6.5l3 3", "M13.5 9.5l2 2"],
  logout: ["M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4", "M16 17l5-5-5-5", "M21 12H9"],
  "arrow-left": ["M19 12H5", "M12 19l-7-7 7-7"],
  "arrow-right": ["M5 12h14", "M12 5l7 7-7 7"],
  fullscreen: [
    "M8 3H5a2 2 0 0 0-2 2v3M21 8V5a2 2 0 0 0-2-2h-3M3 16v3a2 2 0 0 0 2 2h3M16 21h3a2 2 0 0 0 2-2v-3",
  ],
  fit: ["M15 3h6v6M9 21H3v-6", "M21 3l-7 7M3 21l7-7"],
  keyboard: [{ r: [2, 6, 20, 12, 2] }, "M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"],
  clipboard: [
    { r: [8, 2, 8, 4, 1] },
    "M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2",
  ],
  alert: [
    "M12 9v4M12 17h.01",
    "M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z",
  ],
  user: [{ c: [12, 8, 4] }, "M4 21a8 8 0 0 1 16 0"],
  bot: [{ r: [4, 8, 16, 12, 2] }, "M12 8V4M9 13v2M15 13v2M2 14h2M20 14h2"],
  globe: [{ c: [12, 12, 9] }, "M3 12h18", "M12 3a14 14 0 0 1 0 18M12 3a14 14 0 0 0 0 18"],
  power: ["M12 3v9", "M6.3 6.3a8 8 0 1 0 11.4 0"],
  settings: ["M4 6h9M17 6h3", { c: [15, 6, 2] }, "M4 12h3M11 12h9", { c: [9, 12, 2] }, "M4 18h11M19 18h1", { c: [17, 18, 2] }],
  activity: ["M3 12h4l3-8 4 16 3-8h4"],
  download: ["M12 3v12", "M7 10l5 5 5-5", "M5 21h14"],
  star: ["M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1-4.4-4.3 6.1-.9z"],
  message: ["M21 12a8 8 0 0 1-11.6 7.1L4 20l1-4.4A8 8 0 1 1 21 12z"],
  github: [{ d: "M12 .3a12 12 0 0 0-3.8 23.38c.6.12.83-.26.83-.57L9 21.07c-3.34.72-4.04-1.61-4.04-1.61-.55-1.39-1.34-1.76-1.34-1.76-1.08-.74.09-.73.09-.73 1.2.09 1.83 1.24 1.83 1.24 1.07 1.83 2.81 1.3 3.5 1 .1-.78.42-1.31.76-1.61-2.67-.3-5.47-1.33-5.47-5.93 0-1.31.47-2.38 1.24-3.22-.14-.3-.54-1.52.1-3.18 0 0 1-.32 3.3 1.23a11.5 11.5 0 0 1 6 0c2.28-1.55 3.29-1.23 3.29-1.23.64 1.66.24 2.88.12 3.18a4.65 4.65 0 0 1 1.23 3.22c0 4.61-2.8 5.63-5.48 5.92.42.36.81 1.1.81 2.22l-.01 3.29c0 .31.2.69.82.57A12 12 0 0 0 12 .3", fill: true }],
  bell: ["M6 8a6 6 0 0 1 12 0c0 7 3 8 3 8H3s3-1 3-8", "M10.3 21a1.9 1.9 0 0 0 3.4 0"],
  bulb: ["M9 18h6", "M10 22h4", "M12 2a7 7 0 0 0-4 12.7c.6.5 1 1.3 1 2.3h6c0-1 .4-1.8 1-2.3A7 7 0 0 0 12 2z"],
  search: [{ c: [11, 11, 7] }, "M21 21l-4.3-4.3"],
  more: [{ c: [5, 12, 1.1] }, { c: [12, 12, 1.1] }, { c: [19, 12, 1.1] }],
  "chevron-up": ["M6 15l6-6 6 6"],
  "chevron-down": ["M6 9l6 6 6-6"],
  hand: ["M8 13V5.5a1.5 1.5 0 0 1 3 0V11", "M11 10.500v-6a1.500 1.500 0 0 1 3 0V11", "M14 6.500a1.500 1.500 0 0 1 3 0V12", "M17 9a1.500 1.500 0 0 1 3 0v6a7 7 0 0 1-7 7h-1.500a6 6 0 0 1-4.700-2.300L3.500 15.400a1.600 1.600 0 0 1 2.400-2.100L8 15"],
};

export function icon(name, size = 18) {
  const svg = document.createElementNS(SVG_NS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("width", size);
  svg.setAttribute("height", size);
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "1.75");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  svg.setAttribute("focusable", "false");
  svg.classList.add("icon");
  for (const shape of ICONS[name] || []) {
    let node;
    if (typeof shape === "string") {
      node = document.createElementNS(SVG_NS, "path");
      node.setAttribute("d", shape);
    } else if (shape.c) {
      node = document.createElementNS(SVG_NS, "circle");
      node.setAttribute("cx", shape.c[0]);
      node.setAttribute("cy", shape.c[1]);
      node.setAttribute("r", shape.c[2]);
    } else if (shape.r) {
      node = document.createElementNS(SVG_NS, "rect");
      const [x, y, w, hh, rx] = shape.r;
      node.setAttribute("x", x);
      node.setAttribute("y", y);
      node.setAttribute("width", w);
      node.setAttribute("height", hh);
      node.setAttribute("rx", rx);
    } else if (shape.d) {
      node = document.createElementNS(SVG_NS, "path");
      node.setAttribute("d", shape.d);
      if (shape.fill) {
        node.setAttribute("fill", "currentColor");
        node.setAttribute("stroke", "none");
      }
    }
    if (node) svg.append(node);
  }
  return svg;
}

/** The TrumanBox mark. It is a file (/mark.svg) so a rebrand replaces one file: logo and favicon. */
export function mark(size = 28) {
  return h("img", { class: "mark", src: "/mark.svg", alt: "", width: size, height: size, decoding: "async" });
}

/** An illustration shipped next to the mark: "mascot" or "mascot-handoff". Decorative. */
export function mascot(name = "mascot", cls = "") {
  return h("img", { class: `mascot ${cls}`.trim(), src: `/${name}.svg`, alt: "", width: 480, height: 296, decoding: "async" });
}

export function logo() {
  return h("span", { class: "brand" }, mark(28), "TrumanBox");
}

/** 312 → "312 MB", 1434 → "1.4 GB". */
export function formatMemory(mb) {
  if (mb == null) return "";
  if (mb < 1000) return `${Math.round(mb)} MB`;
  const gb = mb / 1024;
  return `${gb >= 10 ? Math.round(gb) : gb.toFixed(1)} GB`;
}

// ---------- theme ----------

export function effectiveTheme() {
  const forced = document.documentElement.getAttribute("data-theme");
  if (forced === "light" || forced === "dark") return forced;
  return window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

export function toggleTheme() {
  const next = effectiveTheme() === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try {
    window.localStorage.setItem("trumanbox.theme", next);
  } catch {
    /* storage blocked: the choice lasts for this page only */
  }
  return next;
}

/** Language (EN | ES) and theme controls; they keep their own labels up to date. */
export function prefsControls() {
  const langBtns = languages.map((code) =>
    h("button", { type: "button", lang: code, onclick: () => setLang(code) }, code.toUpperCase()),
  );
  const langGroup = h("div", { class: "lang", role: "group" }, langBtns);
  const themeBtn = h("button", { class: "btn outline small icon-only", type: "button", onclick: () => { toggleTheme(); paint(); } });
  function paint() {
    langGroup.setAttribute("aria-label", t("nav.lang"));
    for (const btn of langBtns) {
      btn.setAttribute("aria-pressed", String(btn.lang === getLang()));
      btn.setAttribute("aria-label", t(`nav.lang.${btn.lang}`));
    }
    const dark = effectiveTheme() === "dark";
    const label = t(dark ? "nav.theme.toLight" : "nav.theme.toDark");
    clear(themeBtn).append(icon(dark ? "sun" : "moon", 17));
    themeBtn.setAttribute("aria-label", label);
    themeBtn.title = label;
  }
  paint();
  onLangChange(paint);
  window.matchMedia("(prefers-color-scheme: light)").addEventListener("change", paint);
  return [langGroup, themeBtn];
}

// ---------- feedback ----------

export function toast(message, kind = "info") {
  const host = document.getElementById("toasts");
  if (!host) return;
  const el = h("div", { class: `toast ${kind}` }, icon(kind === "error" ? "alert" : "check", 16), h("span", null, message));
  host.append(el);
  window.setTimeout(() => el.classList.add("leaving"), 3600);
  window.setTimeout(() => el.remove(), 4000);
}

export async function copyText(text) {
  try {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    /* fall through to the legacy path */
  }
  const area = h("textarea", { class: "offscreen", value: text, readOnly: true, "aria-hidden": "true", tabIndex: -1 });
  document.body.append(area);
  area.select();
  let ok = false;
  try {
    ok = document.execCommand("copy");
  } catch {
    ok = false;
  }
  area.remove();
  return ok;
}

/** Icon button that copies getText() and confirms in place. */
export function copyButton(getText, what) {
  const label = what ? `${t("common.copy")}: ${what}` : t("common.copy");
  const btn = h("button", { class: "btn ghost icon-only", type: "button", "aria-label": label, title: t("common.copy") }, icon("copy", 16));
  let timer = 0;
  btn.addEventListener("click", async () => {
    const ok = await copyText(String(getText() ?? ""));
    if (!ok) {
      toast(t("common.copyFailed"), "error");
      return;
    }
    clear(btn).append(icon("check", 16));
    btn.classList.add("done");
    announce(t("common.copied"));
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      clear(btn).append(icon("copy", 16));
      btn.classList.remove("done");
    }, 1600);
  });
  return btn;
}

function announce(message) {
  let live = document.getElementById("sr-live");
  if (!live) {
    live = h("div", { id: "sr-live", class: "sr-only", "aria-live": "polite" });
    document.body.append(live);
  }
  live.textContent = "";
  window.setTimeout(() => (live.textContent = message), 30);
}

const MASK = "••••••••";

/**
 * One labelled value with a copy button. options.secret hides it until revealed.
 * options.mask is a substring (a token inside a command) to hide instead of the whole value.
 * options.block renders a code block; with options.shell each line gets a "$" prompt (not copied).
 */
export function field(label, value, options = {}) {
  const { secret = false, mask = "", block = false, shell = false, showLabel = true } = options;
  value = String(value ?? "");
  const hidden = secret || Boolean(mask && value.includes(mask));
  let revealed = !hidden;
  const shown = () => {
    if (revealed) return value;
    if (mask) return value.split(mask).join(MASK);
    return MASK;
  };
  const code = h(block ? "pre" : "code", { class: "field-value", tabIndex: block ? 0 : undefined });
  if (block) code.setAttribute("aria-label", label);
  const write = () => {
    const text = shown();
    if (block && shell) clear(code).append(...text.split("\n").map((line) => h("span", { class: "pl" }, line)));
    else code.textContent = text;
  };
  write();
  const actions = h("div", { class: "field-actions" });
  if (hidden) {
    const toggle = h("button", { class: "btn ghost icon-only", type: "button" });
    const paint = () => {
      clear(toggle).append(icon(revealed ? "eye-off" : "eye", 16));
      const text = `${t(revealed ? "common.hide" : "common.show")}: ${label}`;
      toggle.setAttribute("aria-label", text);
      toggle.title = t(revealed ? "common.hide" : "common.show");
      toggle.setAttribute("aria-pressed", String(revealed));
      write();
    };
    toggle.addEventListener("click", () => {
      revealed = !revealed;
      paint();
    });
    paint();
    actions.append(toggle);
  }
  actions.append(copyButton(() => value, label));
  return h(
    "div",
    { class: `field${block ? " block" : ""}` },
    showLabel ? h("div", { class: "field-label" }, label) : null,
    h("div", { class: "field-box" }, code, actions),
  );
}

let uid = 0;
export function nextId(prefix) {
  uid += 1;
  return `${prefix}-${uid}`;
}

/**
 * Tabs (WAI-ARIA pattern: arrows move, Home/End jump). items: [{id, label, render() -> Node|Node[]}].
 * Panels are built when first shown. onSelect(id) lets the caller remember the choice.
 */
export function tabs(items, { label, selected, onSelect } = {}) {
  const base = nextId("tabs");
  const list = h("div", { class: "tablist", role: "tablist", "aria-label": label });
  const panel = h("div", { class: "tabpanel", role: "tabpanel", tabIndex: 0 });
  let current = items.find((item) => item.id === selected) || items[0];
  const buttons = items.map((item) =>
    h("button", { type: "button", role: "tab", id: `${base}-${item.id}`, onclick: () => select(item, false) }, item.label),
  );
  function select(item, focus) {
    current = item;
    items.forEach((it, i) => {
      const on = it === item;
      buttons[i].setAttribute("aria-selected", String(on));
      buttons[i].tabIndex = on ? 0 : -1;
      if (on && focus) buttons[i].focus();
    });
    panel.setAttribute("aria-labelledby", `${base}-${item.id}`);
    append(clear(panel), [item.render()]);
    if (onSelect) onSelect(item.id);
  }
  list.addEventListener("keydown", (event) => {
    const i = items.indexOf(current);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1, Home: 0, End: items.length - 1 }[event.key];
    if (to === undefined) return;
    event.preventDefault();
    select(items[(to + items.length) % items.length], true);
  });
  list.append(...buttons);
  if (current) select(current, false);
  return h("div", { class: "tabs" }, list, panel);
}

/**
 * A choice between a few options, as radios. options: [{value, label, hint}].
 * Returns {el, get value()}.
 */
export function segmented({ legend, name, value, options, compact = false, onChange }) {
  const group = name || nextId("seg");
  let current = value;
  const el = h(
    "fieldset",
    { class: "seg-set" },
    h("legend", { class: compact ? "sr-only" : "label" }, legend),
    h(
      "div",
      { class: `seg${compact ? " compact" : ""}` },
      options.map((opt) =>
        h(
          "label",
          { title: compact ? opt.hint : undefined },
          h("input", {
            type: "radio",
            name: group,
            value: opt.value,
            checked: opt.value === value,
            onchange: () => {
              current = opt.value;
              if (onChange) onChange(current);
            },
          }),
          h("strong", null, opt.label),
          compact ? h("span", { class: "sr-only" }, `: ${opt.hint}`) : h("span", null, opt.hint),
        ),
      ),
    ),
  );
  return {
    el,
    get value() {
      return current;
    },
  };
}

// ---------- dialogs ----------

/**
 * Modal built on <dialog>: focus trap, Esc and focus return come from the browser.
 * variant "sheet" slides in from the side (bottom on phones).
 */
export function openDialog({ title, variant = "modal", body, onClose }) {
  const titleId = `dlg-${Math.random().toString(36).slice(2, 8)}`;
  const content = h("div", { class: "dialog-body" });
  const closeBtn = h("button", { class: "btn ghost icon-only", type: "button", "aria-label": t("common.close"), title: t("common.close") }, icon("x"));
  const dialog = h(
    "dialog",
    { class: `dialog ${variant}`, "aria-labelledby": titleId },
    h("header", { class: "dialog-head" }, h("h2", { id: titleId }, title), closeBtn),
    content,
  );
  const close = () => dialog.close();
  closeBtn.addEventListener("click", close);
  dialog.addEventListener("click", (event) => {
    if (event.target === dialog) close(); // click on the backdrop
  });
  dialog.addEventListener("close", () => {
    dialog.remove();
    if (onClose) onClose();
  });
  append(content, [typeof body === "function" ? body({ close, content }) : body]);
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, content, close };
}

export function spinner() {
  return h("span", { class: "spinner", "aria-hidden": "true" });
}

/** "3 min ago" for a millisecond timestamp. */
export function ago(ms) {
  if (!ms) return "";
  const minutes = Math.floor((Date.now() - ms) / 60000);
  if (minutes < 1) return t("time.now");
  if (minutes < 60) return t("time.min", { n: minutes });
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return t("time.hour", { n: hours });
  return t("time.day", { n: Math.floor(hours / 24) });
}

/** Password input with a show/hide button. Returns {el, input}. */
export function passwordInput(props) {
  const input = h("input", { type: "password", class: "input", spellcheck: false, autocapitalize: "off", ...props });
  const toggle = h("button", { class: "btn ghost icon-only input-addon", type: "button" });
  const paint = () => {
    const visible = input.type === "text";
    clear(toggle).append(icon(visible ? "eye-off" : "eye", 16));
    toggle.setAttribute("aria-label", t(visible ? "common.hide" : "common.show"));
    toggle.setAttribute("aria-pressed", String(visible));
  };
  toggle.addEventListener("click", () => {
    input.type = input.type === "password" ? "text" : "password";
    paint();
  });
  paint();
  return { el: h("div", { class: "input-wrap" }, input, toggle), input };
}
