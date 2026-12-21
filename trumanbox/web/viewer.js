// Full-window viewer: noVNC on one box's screen, served at /viewer/<box>.

import { api, ApiError, NAME_RE, isWorking } from "./api.js";
import { t, onLangChange } from "./i18n.js";
import { h, clear, icon, mark, prefsControls, spinner, toast, openDialog, field } from "./ui.js";
import { alertText } from "./vault.js";
import { Gestures, pinchView, transformPoint, scrollFor, fitZoom, wheelDelta, charKeysym, textDiff, isTextCursor, steps, zoomAround, zoomFloor, nextZoom, ZOOM_MAX, ZOOM_STEPS, LONG_MS } from "./touch.js";

const NOVNC_RFB = "/novnc/core/rfb.js";
const MAX_RETRY_S = 10;
const CONNECT_LIMIT_MS = 12000; // "connecting" for longer than this is stuck: try again, then say so
const AGENTS_EVERY_MS = 3000;
const ALERT_SHOW_MS = 12000;
const KEY_CONTROL_L = 0xffe3;
const KEY_V = 0x0076;
const DOUBLE_GAP_MS = 60; // between the two clicks of a long press
const KEYS = { Enter: 0xff0d, Backspace: 0xff08, Tab: 0xff09, Escape: 0xff1b, Delete: 0xffff, ArrowLeft: 0xff51, ArrowUp: 0xff52, ArrowRight: 0xff53, ArrowDown: 0xff54, Home: 0xff50, End: 0xff57 };
const KEY_CODES = { Enter: "Enter", Backspace: "Backspace", Tab: "Tab", Escape: "Escape" };

const bar = document.getElementById("bar");
const screen = document.getElementById("screen");
const scroll = document.getElementById("scroll");
const overlay = document.getElementById("overlay");
const stage = document.getElementById("stage");

function boxFromLocation() {
  const match = /^\/viewer\/([^/]+)\/?$/.exec(window.location.pathname);
  const name = match ? decodeURIComponent(match[1]) : new URLSearchParams(window.location.search).get("box") || "";
  return NAME_RE.test(name) ? name : "";
}

/** "fit" (scale to the window) or a percentage of the box's real pixels, remembered in this browser. */
function readZoom() {
  try {
    const saved = Number(window.localStorage.getItem("trumanbox.viewer.zoom"));
    if (ZOOM_STEPS.includes(saved)) return saved;
    if (window.localStorage.getItem("trumanbox.viewer.fit") === "0") return 100; // the older setting
  } catch {
    /* storage blocked */
  }
  return "fit";
}

const box = boxFromLocation();
const v = {
  RFB: null,
  rfb: null,
  phase: "connecting", // connecting | connected | reconnecting | stopped | failed
  problem: "", // i18n key shown in the overlay when phase is "failed"
  zoom: readZoom(),
  attempts: 0,
  countdown: 0,
  timer: 0,
  sentPassword: false,
  watchdog: 0, // timer that ends a "connecting" that never ends
  stage: "", // what connect() was waiting for: state | novnc | screen
  stalls: 0, // connections in a row that never came up
  remoteClipboard: "",
  starting: false,
};

// ----- top bar -----

const stateEl = h("span", { class: "pill", role: "status" });
const youEl = h("span", { class: "viewer-you", hidden: true }); // a person in the viewer holds the screen
const fitBtn = h("button", { class: "btn ghost small", type: "button", onclick: () => setZoom("fit") });
const outBtn = h("button", { class: "btn ghost small viewer-zoom", type: "button", onclick: () => stepZoom(-1) }, "\u2212");
const pctBtn = h("button", { class: "btn ghost small viewer-zoom mono", type: "button", onclick: () => setZoom(100) });
const inBtn = h("button", { class: "btn ghost small viewer-zoom", type: "button", onclick: () => stepZoom(1) }, "+");
const pasteBtn = h("button", { class: "btn ghost small", type: "button", onclick: openPaste });
const fullBtn = h("button", { class: "btn ghost small", type: "button", onclick: toggleFullscreen });
const backLink = h("a", { class: "btn ghost small viewer-back", href: "/" });

function paintBar() {
  document.title = t("viewer.title", { name: box || "?" });
  clear(backLink).append(icon("arrow-left", 16), mark(22), h("span", { class: "bar-label" }, t("viewer.back")));
  backLink.setAttribute("aria-label", t("viewer.back"));
  const label = (btn, iconName, key) => {
    clear(btn).append(icon(iconName, 16), h("span", { class: "bar-label" }, t(key)));
    btn.setAttribute("aria-label", t(key));
    btn.title = t(key);
  };
  label(fitBtn, "fit", "viewer.fit");
  for (const [btn, key] of [[outBtn, "viewer.zoom.out"], [pctBtn, "viewer.zoom.actual"], [inBtn, "viewer.zoom.in"]]) {
    btn.setAttribute("aria-label", t(key));
    btn.title = t(key);
  }
  paintZoom();
  label(pasteBtn, "clipboard", "viewer.paste");
  label(fullBtn, "fullscreen", "viewer.fullscreen");
  pasteBtn.disabled = v.phase !== "connected";
  fullBtn.hidden = !document.documentElement.requestFullscreen;
  moreBtn.setAttribute("aria-label", t("viewer.more"));
  moreBtn.title = t("viewer.more");
  menuEl.setAttribute("aria-label", t("viewer.more"));
  paintState();
  paintAsk();
}

const PHASES = {
  connecting: ["busy", "viewer.state.connecting"],
  connected: ["running", "viewer.state.connected"],
  reconnecting: ["busy", "viewer.state.reconnecting"],
  stopped: ["stopped", "viewer.state.stopped"],
  failed: ["degraded", "viewer.state.disconnected"],
};

function paintState() {
  const [cls, key] = PHASES[v.phase];
  stateEl.className = `pill ${cls}`;
  clear(stateEl).append(cls === "busy" ? spinner() : h("i", { "aria-hidden": "true" }), h("span", { class: "pill-text" }, t(key, { n: v.countdown })));
  stateEl.title = t(key, { n: v.countdown }); // the compact bar shows only the dot
  pasteBtn.disabled = v.phase !== "connected";
  youEl.hidden = v.phase !== "connected";
  clear(youEl).append(icon("hand", 13), h("span", null, t("viewer.you")));
  youEl.title = t("viewer.you.hint");
  screen.classList.toggle("dim", v.phase !== "connected");
  paintTouchbar();
  paintOverlay();
  if (!menuEl.hidden) paintMenu();
}

function paintOverlay() {
  const show = v.phase === "stopped" || v.phase === "failed" || v.phase === "reconnecting";
  overlay.hidden = !show;
  if (!show) return;
  const focused = overlay.contains(document.activeElement);
  const card = h("div", { class: "card overlay-card" });
  if (v.phase === "stopped") {
    card.append(
      mark(56),
      h("p", null, t("viewer.overlay.stopped")),
      h("button", { class: "btn primary", type: "button", disabled: v.starting, onclick: startBox }, v.starting ? spinner() : icon("play", 16), t(v.starting ? "status.starting" : "viewer.overlay.start")),
    );
  } else if (v.phase === "reconnecting") {
    card.append(
      h("span", { class: "empty-icon" }, icon("revive", 28)),
      h("p", null, t("viewer.overlay.lost")),
      h("button", { class: "btn primary", type: "button", onclick: () => connect() }, t("viewer.overlay.retry")),
    );
  } else {
    card.append(h("span", { class: "empty-icon bad" }, icon("alert", 28)), h("p", null, t(v.problem || "viewer.overlay.lost")));
    if (v.problem !== "viewer.overlay.nobox") {
      card.append(h("button", { class: "btn primary", type: "button", onclick: () => connect() }, t("viewer.overlay.retry")));
    }
    if (v.problem === "viewer.overlay.stuck") {
      const link = browserLink();
      if (link) card.append(h("a", { class: "btn", href: link }, t("viewer.overlay.browser")));
      card.append(
        h("button", { class: "btn ghost", type: "button", onclick: () => navigator.clipboard?.writeText(window.location.href).then(() => toast(t("viewer.overlay.copied")), () => {}) }, t("viewer.overlay.copy")),
      );
    }
  }
  card.append(h("a", { class: "btn ghost", href: "/" }, icon("arrow-left", 16), t("viewer.back")));
  clear(overlay).append(card);
  if (focused) card.querySelector("button, a")?.focus();
}

function setPhase(phase, problem = "") {
  v.phase = phase;
  v.problem = problem;
  if (phase !== "connecting") window.clearTimeout(v.watchdog);
  paintState();
}

/**
 * A connection can hang without failing (a request or the websocket that never answers): nothing would
 * ever change on the page. Try once more on its own; the second time say so and tell the server where
 * it stopped, since the browser cannot be asked later.
 */
function stalled() {
  const stage = v.stage;
  v.stalls += 1;
  dropRfb();
  api.viewerStuck(box, { stage, attempt: v.stalls }).catch(() => {});
  if (v.stalls < 2) return connect();
  setPhase("failed", "viewer.overlay.stuck");
}

/** The address of this page as a link Android hands to the default browser (out of an app's built-in one). */
function browserLink() {
  if (!/Android/i.test(navigator.userAgent)) return "";
  const scheme = window.location.protocol.replace(":", "");
  return `intent://${window.location.host}${window.location.pathname}${window.location.search}#Intent;scheme=${scheme};action=android.intent.action.VIEW;end`;
}

// ----- connection -----

function dropRfb() {
  window.clearInterval(v.timer);
  if (!v.rfb) return;
  const old = v.rfb;
  v.rfb = null;
  try {
    old.disconnect();
  } catch {
    /* already closed */
  }
  clear(screen);
}

/** The scale on screen now, in percent of the box's real pixels (0 before the first picture). */
function currentZoom() {
  const canvas = screen.querySelector("canvas");
  return canvas && canvas.width ? Math.round((canvas.getBoundingClientRect().width / canvas.width) * 100) : 0;
}

function paintZoom() {
  fitBtn.setAttribute("aria-pressed", String(v.zoom === "fit"));
  pctBtn.textContent = `${v.zoom === "fit" ? currentZoom() || 100 : Math.round(v.zoom)}%`;
  const now = v.zoom === "fit" ? currentZoom() || 100 : v.zoom;
  const fit = fitNow();
  outBtn.disabled = nextZoom(now, -1, fit) === null;
  inBtn.disabled = nextZoom(now, 1, fit) === null;
  if (!menuEl.hidden) paintMenu();
}

// noVNC always scales the picture to the element it lives in, so it also maps the pointer. Zooming is
// giving that element the size we want and letting the page scroll around it.
function applyZoom() {
  const canvas = screen.querySelector("canvas");
  const fit = v.zoom === "fit" || !canvas || !canvas.width;
  scroll.classList.toggle("zoomed", !fit);
  screen.style.width = fit ? "" : `${Math.round((canvas.width * v.zoom) / 100)}px`;
  screen.style.height = fit ? "" : `${Math.round((canvas.height * v.zoom) / 100)}px`;
  if (v.rfb) {
    v.rfb.clipViewport = false;
    v.rfb.scaleViewport = true; // rescales now, against the size just set
  }
  window.requestAnimationFrame(paintZoom);
  window.setTimeout(paintZoom, 600); // noVNC rescales a moment after its element changes size
}

function setZoom(zoom) {
  v.zoom = zoom;
  try {
    window.localStorage.setItem("trumanbox.viewer.zoom", String(zoom));
  } catch {
    /* storage blocked */
  }
  applyZoom();
  if (v.rfb) v.rfb.focus();
}

// The steps go down past fitting the window (a phone shows a desktop screen at about 30%), and fitting
// is one of the stops on the way.
function stepZoom(direction) {
  const now = v.zoom === "fit" ? currentZoom() || 100 : v.zoom;
  const next = nextZoom(now, direction, fitNow());
  if (next !== null) setZoom(next);
}

function scheduleReconnect() {
  v.attempts += 1;
  v.countdown = Math.min(MAX_RETRY_S, 2 ** (v.attempts - 1));
  setPhase("reconnecting");
  window.clearInterval(v.timer);
  v.timer = window.setInterval(() => {
    v.countdown -= 1;
    if (v.countdown <= 0) connect();
    else paintState();
  }, 1000);
}

/**
 * noVNC tests the device's H.264 decoder while it loads (a top-level await in its core/util/browser.js),
 * and on some phones that test never answers: the import never ends and the screen stays black. A box's
 * screen never sends H.264, so the decoder is hidden while noVNC loads and the test is skipped.
 */
async function loadNovnc() {
  const decoder = Object.getOwnPropertyDescriptor(window, "VideoDecoder");
  let hidden = false;
  try {
    hidden = Boolean(decoder) && delete window.VideoDecoder;
  } catch {
    /* it stays: noVNC runs its test as before */
  }
  try {
    return (await import(NOVNC_RFB)).default;
  } finally {
    if (hidden) Object.defineProperty(window, "VideoDecoder", decoder);
  }
}

async function connect() {
  dropRfb();
  if (!box) return setPhase("failed", "viewer.overlay.nobox");
  setPhase("connecting");
  v.stage = "state";
  window.clearTimeout(v.watchdog);
  v.watchdog = window.setTimeout(stalled, CONNECT_LIMIT_MS);

  // The websocket cannot tell us why it failed, so ask the API first.
  let state;
  try {
    state = await api.state();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 401 || err.status === 403)) {
      window.location.replace(`/?next=${encodeURIComponent(api.viewerPath(box))}`);
      return;
    }
    return scheduleReconnect();
  }
  const info = state.boxes.find((s) => s.name === box);
  if (!info) return setPhase("failed", "viewer.overlay.nobox");
  if (info.health === "stopped") return setPhase("stopped");

  if (v.phase !== "connecting") return; // the watchdog gave up on this attempt meanwhile
  v.stage = "novnc";
  if (!v.RFB) {
    try {
      v.RFB = await loadNovnc();
    } catch {
      return setPhase("failed", "viewer.overlay.novnc");
    }
  }

  if (v.phase !== "connecting") return;
  v.stage = "screen";
  v.sentPassword = false;
  let rfb;
  try {
    rfb = new v.RFB(screen, api.vncUrl(box), { shared: true });
  } catch {
    return scheduleReconnect();
  }
  v.rfb = rfb;
  rfb.resizeSession = false;
  rfb.focusOnClick = true;
  rfb.background = "transparent";
  watchCursor(rfb);
  applyZoom();

  rfb.addEventListener("connect", () => {
    if (v.rfb !== rfb) return;
    v.attempts = 0;
    v.stalls = 0;
    setPhase("connected");
    applyZoom(); // the size of the box's screen is known now
    if (!kbdOpen()) rfb.focus();
  });
  rfb.addEventListener("disconnect", () => {
    if (v.rfb !== rfb) return;
    v.rfb = null;
    clear(screen);
    if (v.phase === "failed") return; // a security failure already explained it
    scheduleReconnect();
  });
  rfb.addEventListener("credentialsrequired", async () => {
    if (v.rfb !== rfb) return;
    if (v.sentPassword) return setPhase("failed", "viewer.overlay.auth");
    v.sentPassword = true;
    try {
      const sec = await api.secrets(box);
      if (v.rfb === rfb) rfb.sendCredentials({ password: sec.password });
    } catch {
      if (v.rfb === rfb) {
        setPhase("failed", "viewer.overlay.auth");
        dropRfb();
      }
    }
  });
  rfb.addEventListener("securityfailure", () => {
    if (v.rfb === rfb) setPhase("failed", "viewer.overlay.auth");
  });
  rfb.addEventListener("clipboard", (event) => {
    v.remoteClipboard = String(event.detail?.text || "");
  });
}

async function startBox() {
  v.starting = true;
  paintOverlay();
  try {
    await api.lifecycle(box, "start");
  } catch {
    toast(t("card.failed.start", { name: box }), "error");
  }
  v.starting = false;
  connect();
}

// ----- tools -----

function toggleFullscreen() {
  if (document.fullscreenElement) document.exitFullscreen();
  else document.documentElement.requestFullscreen().catch(() => {});
}

function openPaste() {
  const area = h("textarea", { id: "paste-text", class: "input area", rows: 5, spellcheck: false });
  openDialog({
    title: t("viewer.paste.title"),
    onClose: () => v.rfb && v.rfb.focus(),
    body: ({ close }) =>
      h(
        "form",
        {
          class: "stack",
          onsubmit: (e) => {
            e.preventDefault();
            const text = area.value;
            if (!text || !v.rfb) return area.focus();
            v.rfb.clipboardPasteFrom(text);
            // Give the box a moment to take the clipboard, then press Ctrl+V there.
            const rfb = v.rfb;
            window.setTimeout(() => {
              if (v.rfb !== rfb) return;
              pressCtrlV(rfb);
            }, PASTE_SETTLE_MS);
            close();
            toast(t("viewer.paste.sent"));
          },
        },
        h("p", { class: "muted" }, t("viewer.paste.body")),
        h("div", null, h("label", { class: "label", for: "paste-text" }, t("viewer.paste.label")), area),
        v.remoteClipboard ? field(t("viewer.paste.remote"), v.remoteClipboard, { block: true }) : null,
        h(
          "div",
          { class: "actions split" },
          h("button", { class: "btn ghost", type: "button", onclick: close }, t("common.cancel")),
          h("button", { class: "btn primary", type: "submit" }, icon("clipboard", 16), t("viewer.paste.send")),
        ),
      ),
  });
  area.focus();
}

// ----- the compact bar: phones, and any window too narrow for the whole bar -----

// One row: back, the box's name with its state as a dot, and during a handoff the request and Done; the
// rest goes in a menu. The request opens over the top of the screen (the picture does not move or shrink)
// and folds away as soon as the person touches the screen; the hand button brings it back. Done stays in
// the bar: one tap, always in the same place.
const compactMq = window.matchMedia("(max-width: 640px), (pointer: coarse) and (max-height: 520px)");
const askBtn = h("button", { class: "btn small viewer-ask", type: "button", hidden: true, "aria-expanded": "false", onclick: () => setSheet(!sheetOpen) });
const doneBtn = h("button", { class: "btn primary small viewer-done", type: "button", hidden: true, onclick: () => answerDone(doneBtn) });
doneBtn.addEventListener("pointerdown", (e) => e.preventDefault()); // keeps the on-screen keyboard open
const moreBtn = h("button", {
  class: "btn ghost small icon-only viewer-more",
  type: "button",
  "aria-haspopup": "menu",
  "aria-expanded": "false",
  "aria-controls": "viewer-menu",
  onclick: () => (menuEl.hidden ? openMenu() : closeMenu()),
});
const menuEl = h("div", { class: "viewer-menu", id: "viewer-menu", role: "menu", hidden: true });
let sheetOpen = false;
let handoffPending = false;

const menuItem = (onclick, role = "menuitem") => h("button", { class: "viewer-menu-item", type: "button", role, tabindex: "-1", onclick });
const menuHead = h("div", { class: "viewer-menu-head" });
const mFit = menuItem(() => (setZoom("fit"), closeMenu(false)), "menuitemcheckbox");
const mOut = h("button", { class: "btn ghost small viewer-menu-step", type: "button", role: "menuitem", tabindex: "-1", onclick: () => stepZoom(-1) }, "−");
const mPct = h("button", { class: "btn ghost small viewer-menu-step mono", type: "button", role: "menuitem", tabindex: "-1", onclick: () => setZoom(100) });
const mIn = h("button", { class: "btn ghost small viewer-menu-step", type: "button", role: "menuitem", tabindex: "-1", onclick: () => stepZoom(1) }, "+");
const mZoomLabel = h("span", { class: "viewer-menu-label" });
const mPaste = menuItem(() => (closeMenu(false), openPaste()));
const mFull = menuItem(() => (closeMenu(false), toggleFullscreen()));
const mBack = h("a", { class: "viewer-menu-item", href: "/", role: "menuitem", tabindex: "-1" });
menuEl.append(
  menuHead,
  mFit,
  h("div", { class: "viewer-menu-zoom" }, icon("search", 16), mZoomLabel, h("span", { class: "bar-spacer" }), mOut, mPct, mIn),
  mPaste,
  mFull,
  h("div", { class: "fb-sep", role: "separator" }),
  mBack,
  h("div", { class: "viewer-menu-prefs" }, prefsControls()),
);

function paintMenu() {
  const [, key] = PHASES[v.phase];
  const state = t(key, { n: v.countdown }) + (v.phase === "connected" ? ` · ${t("viewer.you")}` : "");
  clear(menuHead).append(h("span", { class: "viewer-menu-name mono" }, box || "?"), h("span", { class: "viewer-menu-state" }, state));
  const item = (btn, iconName, labelKey) => clear(btn).append(icon(iconName, 16), h("span", null, t(labelKey)));
  item(mFit, "fit", "viewer.fit");
  mFit.setAttribute("aria-checked", String(v.zoom === "fit"));
  mZoomLabel.textContent = t("viewer.zoom");
  mPct.textContent = pctBtn.textContent;
  for (const [btn, twin, labelKey] of [[mOut, outBtn, "viewer.zoom.out"], [mPct, pctBtn, "viewer.zoom.actual"], [mIn, inBtn, "viewer.zoom.in"]]) {
    btn.disabled = twin.disabled;
    btn.setAttribute("aria-label", t(labelKey));
    btn.title = t(labelKey);
  }
  item(mPaste, "clipboard", "viewer.paste");
  mPaste.disabled = v.phase !== "connected";
  item(mFull, "fullscreen", "viewer.fullscreen");
  mFull.hidden = !document.documentElement.requestFullscreen;
  item(mBack, "arrow-left", "viewer.back");
}

function menuItems() {
  return [...menuEl.querySelectorAll('[role^="menuitem"]')].filter((el) => !el.disabled && el.getClientRects().length > 0);
}

function openMenu() {
  paintMenu();
  menuEl.hidden = false;
  moreBtn.setAttribute("aria-expanded", "true");
  document.addEventListener("pointerdown", outsideMenu, true);
  menuItems()[0]?.focus();
}

function closeMenu(refocus = true) {
  if (menuEl.hidden) return;
  menuEl.hidden = true;
  moreBtn.setAttribute("aria-expanded", "false");
  document.removeEventListener("pointerdown", outsideMenu, true);
  if (refocus) moreBtn.focus();
  else if (v.rfb && !kbdOpen()) v.rfb.focus();
}

function outsideMenu(e) {
  if (!menuEl.contains(e.target) && !moreBtn.contains(e.target)) closeMenu(false);
}

menuEl.addEventListener("keydown", (e) => {
  const list = menuItems();
  const at = list.indexOf(document.activeElement);
  if (e.key === "Escape") {
    e.preventDefault();
    closeMenu();
  } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
    e.preventDefault();
    list[(at + (e.key === "ArrowDown" ? 1 : -1) + list.length) % list.length]?.focus();
  } else if (e.key === "Tab") {
    closeMenu(false);
  }
});

/** The request over the screen, on the compact bar: open when it arrives, folded while the person works. */
function setSheet(open) {
  sheetOpen = open;
  handoffEl.classList.toggle("open", open);
  paintAsk();
}

function paintAsk() {
  askBtn.hidden = !handoffPending;
  doneBtn.hidden = !handoffPending;
  document.body.classList.toggle("asking", handoffPending);
  const askKey = sheetOpen ? "viewer.handoff.hide" : "viewer.handoff.show";
  clear(askBtn).append(icon("hand", 18), icon(sheetOpen ? "chevron-up" : "chevron-down", 14));
  askBtn.setAttribute("aria-expanded", String(sheetOpen));
  askBtn.setAttribute("aria-label", t(askKey));
  askBtn.title = t(askKey);
  clear(doneBtn).append(icon("check", 16), h("span", null, t("viewer.handoff.done.short")));
  doneBtn.setAttribute("aria-label", t("viewer.handoff.done"));
  doneBtn.title = t("viewer.handoff.done");
}

function layout() {
  const compact = compactMq.matches;
  document.body.classList.toggle("compact", compact);
  // On the compact bar the request lies over the screen; on the full one it is a strip above it.
  if (compact && handoffEl.parentNode !== stage) stage.append(handoffEl);
  if (!compact && handoffEl.nextSibling !== stage) document.body.insertBefore(handoffEl, stage);
  if (!compact) closeMenu(false);
}

// Touching the screen (or clicking it) folds the request away: the person has read it and is at work.
stage.addEventListener(
  "pointerdown",
  (e) => {
    if (sheetOpen && compactMq.matches && !handoffEl.contains(e.target)) setSheet(false);
  },
  true,
);

// ----- an agent is working in another box -----

// Somebody watching this box while the agent works in another one sees nothing move: point them there.
const elsewhereEl = h("div", { class: "viewer-elsewhere", role: "status", hidden: true });
const dismissed = new Set();
let elsewhere = "";

function paintElsewhere() {
  elsewhereEl.hidden = !elsewhere || dismissed.has(elsewhere);
  if (elsewhereEl.hidden) return;
  const name = elsewhere;
  clear(elsewhereEl).append(
    icon("bot", 16),
    h("span", null, t("viewer.elsewhere", { name })),
    h("a", { href: api.viewerPath(name) }, t("viewer.elsewhere.open")),
    h("button", { class: "btn ghost icon-only", type: "button", "aria-label": t("common.close"), title: t("common.close"), onclick: () => (dismissed.add(name), paintElsewhere()) }, icon("x", 14)),
  );
}

// ----- sensitive actions in this box (alerts.py): shown over the screen, never blocking -----

const alertsEl = h("div", { class: "viewer-alerts", role: "status", "aria-live": "polite" });
let seenAlert = null; // newest event time already known; null until the first poll (older ones are not news)

function showAlert(e) {
  const item = h(
    "div",
    { class: "viewer-alert" },
    icon("alert", 16),
    h("span", null, h("b", null, t("alert.title")), " ", alertText(e)),
    h("button", { class: "btn ghost icon-only", type: "button", "aria-label": t("common.close"), title: t("common.close"), onclick: () => item.remove() }, icon("x", 14)),
  );
  alertsEl.append(item);
  while (alertsEl.children.length > 3) alertsEl.firstChild.remove();
  window.setTimeout(() => item.remove(), ALERT_SHOW_MS);
}

function watchAlerts(boxes) {
  const mine = boxes.find((b) => b.name === box);
  if (!mine) return;
  const newest = Math.max(0, ...mine.alerts.map((e) => e.at || 0));
  if (seenAlert !== null) mine.alerts.filter((e) => e.at > seenAlert).reverse().forEach(showAlert);
  seenAlert = Math.max(seenAlert || 0, newest);
}

async function watchAgents() {
  if (document.hidden || !box) return;
  let boxes;
  try {
    boxes = (await api.state()).boxes;
  } catch {
    return;
  }
  watchAlerts(boxes);
  const latest = (b) => Math.max(0, ...b.sessions.map((s) => s.lastUsed || 0));
  const working = boxes.filter((b) => b.sessions.some(isWorking)).sort((a, b) => latest(b) - latest(a));
  const next = working.some((b) => b.name === box) ? "" : working[0]?.name || "";
  if (next === elsewhere) return;
  elsewhere = next;
  paintElsewhere();
}

// ----- touch: phones and tablets (the gestures are in touch.js) -----

const canvasEl = () => screen.querySelector("canvas");
const touch = {
  drag: false, // one finger drags (select text, move things) instead of scrolling
  right: false, // the next tap or long press is a right click
  pinch: null,
  frame: 0,
  last: null, // previous point of a one-finger scroll
  lock: false, // two fingers do nothing: a drag on a slider is not taken for a pinch
  held: null, // the point of a press-hold-move drag (drag mode), while the button is down
  at: null, // the last point a finger touched: where 2x zooms
};

/** Move the pointer from `a` to `b` in small steps, button held: what a slider or a drop target expects. */
function smoothMove(a, b) {
  for (const p of steps(a, b)) mouse("mousemove", p, 0, 1);
}

// While the person drags, noVNC lays a full-window element over the page and listens on it for the
// release (util/events.js setCapture). Our events have to go where a real mouse's would.
function mouseTarget() {
  const capture = document.getElementById("noVNC_mouse_capture_elem");
  return capture && capture.style.display !== "none" ? capture : canvasEl();
}

function mouse(type, p, button = 0, buttons = 0) {
  const target = type === "mousedown" ? canvasEl() : mouseTarget();
  if (!target || !v.rfb) return;
  v.rfb.focusOnClick = !kbdOpen(); // tapping the screen must not close the on-screen keyboard
  target.dispatchEvent(new MouseEvent(type, { clientX: p.x, clientY: p.y, button, buttons, bubbles: true, cancelable: true, view: window }));
  v.rfb.focusOnClick = true;
}

function click(p, right = false) {
  const [button, buttons] = right ? [2, 2] : [0, 1];
  mouse("mousemove", p);
  mouse("mousedown", p, button, buttons);
  mouse("mouseup", p, button, 0);
}

function wheel(p, dx, dy) {
  const canvas = canvasEl();
  if (!canvas || !v.rfb) return;
  canvas.dispatchEvent(new WheelEvent("wheel", { clientX: p.x, clientY: p.y, deltaX: dx, deltaY: dy, deltaMode: 0, bubbles: true, cancelable: true, view: window }));
}

function useRight() {
  const right = touch.right;
  touch.right = false;
  paintTouchbar();
  return right;
}

// The ring under a finger held down: it fills in LONG_MS, then the double click goes.
const ring = h("div", { class: "viewer-ring", "aria-hidden": "true", hidden: true });
ring.style.setProperty("--long", `${LONG_MS}ms`);

function showRing(p) {
  const r = stage.getBoundingClientRect();
  ring.style.left = `${p.x - r.left}px`;
  ring.style.top = `${p.y - r.top}px`;
  ring.className = "viewer-ring";
  ring.hidden = false;
  void ring.offsetWidth; // restart the animation
  ring.classList.add("arming");
}

function hideRing() {
  if (!ring.classList.contains("fired")) ring.hidden = true;
}

function fitNow() {
  const canvas = canvasEl();
  return canvas ? fitZoom(canvas.width, canvas.height, scroll.clientWidth, scroll.clientHeight) : 100;
}

/** Leave the view at zoom z with the canvas's top-left corner at `want` (client pixels). */
function commitView(z, want) {
  const fit = fitNow();
  if (Math.abs(z - fit) <= fit * 0.03) {
    v.zoom = "fit";
    applyZoom();
    return;
  }
  v.zoom = Math.round(z * 10) / 10; // not remembered: the buttons' zoom is the one this browser keeps
  applyZoom();
  const c = canvasEl().getBoundingClientRect();
  const to = scrollFor(want, { x: c.left, y: c.top }, { left: scroll.scrollLeft, top: scroll.scrollTop });
  scroll.scrollLeft = to.left;
  scroll.scrollTop = to.top;
}

const gestures = new Gestures({
  pressStart: (p) => ((touch.at = p), showRing(p)),
  pressCancel: hideRing,
  tap: (p) => {
    click(p, useRight());
    offerKeyboard();
  },
  longPress: (p) => {
    ring.classList.add("fired");
    window.setTimeout(() => ((ring.hidden = true), ring.classList.remove("fired")), 250);
    if (navigator.vibrate) navigator.vibrate(25);
    if (useRight()) return click(p, true);
    if (touch.drag) {
      // Drag mode: holding is grabbing. The button stays down until the finger lifts (longMove, longEnd).
      mouse("mousemove", p);
      mouse("mousedown", p, 0, 1);
      touch.held = p;
      return;
    }
    click(p);
    // Chromium does not count two clicks with the same timestamp as a double click: let the clock move.
    const rfb = v.rfb;
    window.setTimeout(() => v.rfb === rfb && click(p), DOUBLE_GAP_MS);
  },
  dragStart: (p) => {
    touch.last = p;
    if (touch.drag) {
      mouse("mousemove", p);
      mouse("mousedown", p, 0, 1);
    }
  },
  longMove: (p) => {
    if (!touch.held) return;
    smoothMove(touch.held, p);
    touch.held = p;
  },
  longEnd: (p) => {
    if (!touch.held) return;
    smoothMove(touch.held, p);
    mouse("mouseup", p, 0, 0);
    touch.held = null;
  },
  dragMove: (p, start) => {
    if (touch.drag) {
      smoothMove(touch.last, p);
      touch.last = p;
      return;
    }
    const canvas = canvasEl();
    const scale = canvas && canvas.width ? canvas.getBoundingClientRect().width / canvas.width : 1;
    const d = wheelDelta(p.x - touch.last.x, p.y - touch.last.y, scale);
    touch.last = p;
    wheel(start, d.dx, d.dy); // at the spot the finger went down: that is the part of the page it holds
  },
  dragEnd: (p) => {
    if (touch.drag) mouse("mouseup", p, 0, 0);
  },
  pinchStart: (m0, d0) => {
    if (touch.lock) return;
    const canvas = canvasEl();
    if (!canvas || !canvas.width) return;
    const r = scroll.getBoundingClientRect();
    const c0 = canvas.getBoundingClientRect();
    touch.pinch = { o: { x: r.left, y: r.top }, m0, d0, z0: (c0.width / canvas.width) * 100, zMin: zoomFloor(fitNow()), c0, view: null };
    scroll.classList.add("pinching");
  },
  pinchMove: (m, d) => {
    const pin = touch.pinch;
    if (!pin) return;
    pin.view = pinchView({ ...pin, m, d, zMax: ZOOM_MAX });
    if (touch.frame) return;
    touch.frame = window.requestAnimationFrame(() => {
      touch.frame = 0;
      const view = touch.pinch?.view;
      if (view) scroll.style.transform = `translate(${view.tx}px, ${view.ty}px) scale(${view.s})`;
    });
  },
  pinchEnd: () => {
    const pin = touch.pinch;
    touch.pinch = null;
    window.cancelAnimationFrame(touch.frame);
    touch.frame = 0;
    scroll.style.transform = "";
    scroll.classList.remove("pinching");
    if (!pin || !pin.view) return;
    commitView(pin.view.z, transformPoint(pin.view, pin.o, { x: pin.c0.left, y: pin.c0.top }));
    paintZoom();
  },
  doubleTwoTap: () => !touch.lock && setZoom("fit"),
});

/** 2x around the last touch (or the middle of the view), or back to fit when already zoomed in. */
function zoomTwice() {
  const canvas = canvasEl();
  if (!canvas || !canvas.width) return;
  const fit = fitNow();
  const c = canvas.getBoundingClientRect();
  const now = (c.width / canvas.width) * 100;
  if (now > fit * 1.5) return setZoom("fit");
  const r = scroll.getBoundingClientRect();
  const p = touch.at || { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  const z = Math.min(ZOOM_MAX, fit * 2);
  commitView(z, zoomAround({ x: c.left, y: c.top }, p, z / now));
  paintZoom();
}

function onTouch(e) {
  // Ours, not noVNC's (its handler would turn a pinch into Ctrl+wheel inside the box) nor the page's.
  e.preventDefault();
  e.stopPropagation();
  document.body.classList.add("touch");
  const now = e.timeStamp || performance.now();
  for (const tp of e.changedTouches) {
    if (e.type === "touchstart") {
      if (v.phase === "connected") gestures.start(tp.identifier, tp.clientX, tp.clientY, now);
    } else if (e.type === "touchmove") gestures.move(tp.identifier, tp.clientX, tp.clientY, now);
    else gestures.end(tp.identifier, tp.clientX, tp.clientY, now, e.type === "touchcancel");
  }
}

for (const type of ["touchstart", "touchmove", "touchend", "touchcancel"]) {
  scroll.addEventListener(type, onTouch, { capture: true, passive: false });
}
// Safari ignores user-scalable=no and zooms the page on a pinch anywhere: its own gesture events say no.
for (const type of ["gesturestart", "gesturechange"]) document.addEventListener(type, (e) => e.preventDefault(), { passive: false });

// ----- touch: the on-screen keyboard and the keys it lacks -----

// A field the keyboard types into. What changes in it is sent to the box as keystrokes; it always keeps
// one character so a backspace on an "empty" field still shows up as a change.
const KEEP = " ";
const kbd = h("input", {
  class: "viewer-kbd",
  type: "text",
  autocomplete: "off",
  autocorrect: "off",
  autocapitalize: "off",
  spellcheck: "false",
  enterkeyhint: "send",
  "aria-hidden": "true",
  tabindex: "-1",
});
let kbdBefore = KEEP;
let composing = false;

function kbdOpen() {
  return document.activeElement === kbd;
}

function kbdReset() {
  kbd.value = KEEP;
  kbdBefore = KEEP;
  kbd.setSelectionRange(KEEP.length, KEEP.length);
}

// Keys and pastes go out in order through one queue. Plain ASCII is typed as keys. Anything else (ñ, á, €)
// is pasted: the box's X server has no key for it, borrows a spare one, and Chromium does not follow that
// change, so such letters came out wrong or not at all (runtime.screen_type does the same for agents).
const keyQueue = [];
let keyTimer = 0;
const PASTE_SETTLE_MS = 120; // the box takes the clipboard before Ctrl+V reaches it (as in openPaste)

function pressCtrlV(rfb) {
  rfb.sendKey(KEY_CONTROL_L, "ControlLeft", true);
  rfb.sendKey(KEY_V, "KeyV", true);
  rfb.sendKey(KEY_V, "KeyV", false);
  rfb.sendKey(KEY_CONTROL_L, "ControlLeft", false);
}

function pumpKeys() {
  keyTimer = 0;
  while (keyQueue.length) {
    const item = keyQueue.shift();
    const rfb = v.phase === "connected" ? v.rfb : null;
    if (!rfb) continue;
    if (item.paste === undefined) {
      rfb.sendKey(item.keysym, item.code);
      continue;
    }
    rfb.clipboardPasteFrom(item.paste);
    keyTimer = window.setTimeout(() => {
      if (v.rfb === rfb) pressCtrlV(rfb);
      keyTimer = window.setTimeout(pumpKeys, PASTE_SETTLE_MS / 2);
    }, PASTE_SETTLE_MS);
    return;
  }
}

function sendKeysym(keysym, code = null) {
  keyQueue.push({ keysym, code });
  if (!keyTimer) pumpKeys();
}

function typeText(text) {
  for (const part of text.match(/[\x20-\x7e\n\t]+|[^\x20-\x7e\n\t]+/g) || []) {
    if (/^[\x20-\x7e\n\t]+$/.test(part)) {
      for (const ch of part) keyQueue.push({ keysym: charKeysym(ch), code: null });
    } else {
      keyQueue.push({ paste: part });
    }
  }
  if (!keyTimer) pumpKeys();
}

kbd.addEventListener("input", () => {
  const { back, text } = textDiff(kbdBefore, kbd.value);
  kbdBefore = kbd.value;
  for (let i = 0; i < back; i += 1) sendKeysym(KEYS.Backspace, "Backspace");
  typeText(text);
  if (!composing && (kbd.value.length > 40 || !kbd.value.startsWith(KEEP))) kbdReset();
});
kbd.addEventListener("compositionstart", () => (composing = true));
kbd.addEventListener("compositionend", () => {
  composing = false;
  window.setTimeout(() => !composing && kbdReset(), 0);
});
kbd.addEventListener("keydown", (e) => {
  // Keys that change nothing in a text field arrive only here (a hardware keyboard sends them all).
  const keysym = KEYS[e.key];
  if (!keysym) return;
  // Android keyboards with suggestions (Gboard, Samsung) keep the word being typed "composing" until a space,
  // and their Enter arrives in the middle of that: a real Enter (keyCode 13), unlike a desktop IME's Enter
  // that only confirms the text (keyCode 229). The letters already went out with the input events.
  const enterNow = e.key === "Enter" && e.keyCode === 13;
  if ((e.isComposing || composing) && !enterNow) return;
  e.preventDefault();
  sendKeysym(keysym, KEY_CODES[e.key] || null);
  if (e.key === "Enter" && !composing) kbdReset(); // while composing, compositionend resets the field
});
kbd.addEventListener("blur", () => window.setTimeout(paintTouchbar, 0));
kbd.addEventListener("focus", () => (kbdReset(), hideOffer(), paintTouchbar()));

const touchBtn = (onclick) => {
  const btn = h("button", { class: "btn ghost small", type: "button", onclick });
  // Pressing a button must not take the focus from the keyboard field: that would close the keyboard.
  btn.addEventListener("pointerdown", (e) => e.preventDefault());
  return btn;
};
const kbdBtn = touchBtn(() => (kbdOpen() ? kbd.blur() : openKbd()));
kbdBtn.classList.add("viewer-kbd-btn");

function openKbd() {
  hideOffer();
  kbd.focus();
}

// The box's pointer turns into an I-beam over a text field. Right after a tap there, a button offers the
// phone's keyboard (the page cannot open it by itself: the phone wants a tap on a field of ours).
const cursorState = { text: false };
const OFFER_WAIT_MS = 700; // the box answers a tap with the new pointer shape within this
const OFFER_SHOW_MS = 6000;
const offerBtn = h("button", { class: "btn primary small viewer-kbd-offer", type: "button", hidden: true, onclick: openKbd });
offerBtn.addEventListener("pointerdown", (e) => e.preventDefault());
let offerTimer = 0;

function watchCursor(rfb) {
  const update = rfb._updateCursor; // noVNC 1.6: every new pointer shape from the box goes through here
  if (typeof update !== "function") return;
  rfb._updateCursor = function (rgba, hotx, hoty, w, h) {
    try {
      cursorState.text = isTextCursor(rgba, w, h);
    } catch {
      cursorState.text = false;
    }
    return update.call(this, rgba, hotx, hoty, w, h);
  };
}

function offerKeyboard() {
  if (!document.body.classList.contains("touch")) return;
  window.setTimeout(() => {
    if (kbdOpen() || v.phase !== "connected" || !cursorState.text) return hideOffer();
    clear(offerBtn).append(icon("keyboard", 18), h("span", null, t("viewer.touch.type")));
    offerBtn.title = t("viewer.touch.type.hint");
    offerBtn.hidden = false;
    window.clearTimeout(offerTimer);
    offerTimer = window.setTimeout(hideOffer, OFFER_SHOW_MS);
  }, OFFER_WAIT_MS);
}

function hideOffer() {
  window.clearTimeout(offerTimer);
  offerBtn.hidden = true;
}
const keyBtns = ["Enter", "Backspace", "Tab", "Escape"].map((k) => [k, touchBtn(() => sendKeysym(KEYS[k], KEY_CODES[k]))]);
const dragBtn = touchBtn(() => ((touch.drag = !touch.drag), paintTouchbar()));
const lockBtn = touchBtn(() => ((touch.lock = !touch.lock), paintTouchbar()));
const zoom2Btn = touchBtn(zoomTwice);
const rightBtn = touchBtn(() => ((touch.right = !touch.right), paintTouchbar()));
const touchbar = h("nav", { class: "viewer-touchbar" }, kbdBtn, ...keyBtns.map(([, b]) => b), h("span", { class: "bar-spacer" }), zoom2Btn, lockBtn, dragBtn, rightBtn, kbd);

function paintTouchbar() {
  touchbar.setAttribute("aria-label", t("viewer.touch.bar"));
  const label = (btn, text, key, pressed) => {
    btn.textContent = text;
    btn.setAttribute("aria-label", t(key));
    btn.title = t(key);
    if (pressed !== undefined) btn.setAttribute("aria-pressed", String(pressed));
  };
  clear(kbdBtn).append(icon("keyboard", 18), h("span", { class: "viewer-kbd-label" }, t("viewer.touch.keyboard")));
  kbdBtn.setAttribute("aria-label", t("viewer.touch.keyboard"));
  kbdBtn.title = t("viewer.touch.keyboard");
  kbdBtn.setAttribute("aria-pressed", String(kbdOpen()));
  const glyph = { Enter: "↵", Backspace: "⌫", Tab: "⇥", Escape: "Esc" };
  for (const [k, btn] of keyBtns) label(btn, glyph[k], `viewer.touch.key.${k.toLowerCase()}`);
  label(dragBtn, t(touch.drag ? "viewer.touch.select" : "viewer.touch.scroll"), "viewer.touch.drag.hint", touch.drag);
  label(rightBtn, t("viewer.touch.right"), "viewer.touch.right.hint", touch.right);
  label(lockBtn, t("viewer.touch.lock"), "viewer.touch.lock.hint", touch.lock);
  label(zoom2Btn, t("viewer.touch.zoom2"), "viewer.touch.zoom2.hint");
  for (const b of [kbdBtn, dragBtn, rightBtn, lockBtn, zoom2Btn, ...keyBtns.map(([, b]) => b)]) b.disabled = v.phase !== "connected";
}

function touchHint() {
  try {
    if (window.localStorage.getItem("trumanbox.viewer.touchhint")) return;
    window.localStorage.setItem("trumanbox.viewer.touchhint", "1");
  } catch {
    return;
  }
  toast(t("viewer.touch.hint"));
}

// ----- a handoff: the person came from an agent's request (/h/<id>) to do a step here -----

const handoffId = (/^[a-z2-9]{10}$/.exec(new URLSearchParams(window.location.search).get("handoff") || "") || [])[0] || "";
const handoffEl = h("div", { class: "viewer-handoff", role: "region", hidden: true });

// A takeover link opens here directly. The banner says what the agent asked; Done answers it and the person
// stays on the screen. If the agent reopens the same request for the next part (a password after a check), the
// banner comes back with the new line: one link for the whole step.
let handoffShown = ""; // status + time of the request the banner shows

let handoffItem = null; // the pending request on show, repainted when the language changes

function endHandoff() {
  handoffEl.hidden = true;
  handoffPending = false;
  handoffItem = null;
  setSheet(false);
}

/** Done, from the strip or from the compact bar: answers the request; the person stays on the screen. */
async function answerDone(btn) {
  btn.disabled = true;
  try {
    const answered = await api.answerHandoff(handoffId, "done");
    if (navigator.vibrate) navigator.vibrate(20);
    toast(t("handoff.sent.done"));
    handoffShown = `${answered.status}:${answered.at}`;
    endHandoff();
  } catch {
    window.location.assign(`/h/${handoffId}`); // answered elsewhere, or expired: the request page says which
  } finally {
    btn.disabled = false;
  }
}

function paintHandoff(item, open = false) {
  if (item.box !== box || item.status !== "pending") return endHandoff();
  handoffItem = item;
  const done = h("button", { class: "btn primary small viewer-handoff-done", type: "button" }, icon("check", 16), t("viewer.handoff.done"));
  done.addEventListener("pointerdown", (e) => e.preventDefault());
  done.addEventListener("click", () => answerDone(done));
  const hide = h("button", { class: "btn ghost small icon-only viewer-handoff-hide", type: "button", "aria-label": t("viewer.handoff.hide"), title: t("viewer.handoff.hide"), onclick: () => setSheet(false) }, icon("chevron-up", 18));
  handoffEl.setAttribute("aria-label", t("viewer.handoff.label"));
  clear(handoffEl).append(icon("hand", 16), h("span", { class: "viewer-handoff-text" }, item.text || t(`handoff.default.${item.kind}`)), done, hide);
  handoffEl.hidden = false;
  handoffPending = true;
  if (open) setSheet(true);
  else paintAsk();
}

async function showHandoff() {
  if (!handoffId) return;
  try {
    const item = await api.handoff(handoffId);
    const seen = `${item.status}:${item.at}`;
    if (seen !== handoffShown) {
      const more = handoffShown !== "" && item.status === "pending";
      handoffShown = seen;
      paintHandoff(item, true); // a new request, or the next part of one: show it whole
      if (more) {
        toast(t("handoff.more"));
        if (navigator.vibrate) navigator.vibrate([60, 60, 60]);
      }
    }
    if (item.status === "expired") return;
  } catch {
    /* the next round tries again */
  }
  window.setTimeout(showHandoff, 3000);
}

// ----- start -----

clear(bar).append(
  backLink,
  h("span", { class: "viewer-name mono" }, box || "?"),
  stateEl,
  youEl,
  h("span", { class: "bar-spacer" }),
  h("div", { class: "viewer-tools" }, fitBtn, outBtn, pctBtn, inBtn, pasteBtn, fullBtn, h("span", { class: "viewer-prefs" }, prefsControls())),
  askBtn,
  doneBtn,
  moreBtn,
  menuEl,
);
clear(moreBtn).append(icon("more", 20));
paintBar();
onLangChange(paintBar);
onLangChange(() => handoffItem && paintHandoff(handoffItem));
connect();
stage.append(elsewhereEl, alertsEl, ring, offerBtn);
document.body.insertBefore(handoffEl, stage);
layout();
compactMq.addEventListener("change", layout);
showHandoff();
document.body.insertBefore(touchbar, document.getElementById("toasts"));
paintTouchbar();
onLangChange(paintTouchbar);
scroll.addEventListener("touchstart", touchHint, { once: true, passive: true });
onLangChange(paintElsewhere);
watchAgents();
window.setInterval(watchAgents, AGENTS_EVERY_MS);
window.addEventListener("resize", () => window.requestAnimationFrame(paintZoom));

// Leaving the page must close the screen connection at once: the daemon gives the screen back to the
// agents when the last viewer disconnects, and a page kept in the back/forward cache would hold it.
window.addEventListener("pagehide", () => dropRfb());
window.addEventListener("pageshow", (event) => {
  if (event.persisted) connect();
});
