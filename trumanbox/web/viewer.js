// Full-window viewer: noVNC on one box's screen, served at /viewer/<box>.

import { api, ApiError, NAME_RE, isWorking } from "./api.js";
import { t, onLangChange } from "./i18n.js";
import { h, clear, icon, mark, prefsControls, spinner, toast, openDialog, field } from "./ui.js";
import { alertText } from "./vault.js";

const NOVNC_RFB = "/novnc/core/rfb.js";
const MAX_RETRY_S = 10;
const AGENTS_EVERY_MS = 3000;
const ALERT_SHOW_MS = 12000;
const ZOOMS = [75, 100, 125, 150, 175, 200];
const KEY_CONTROL_L = 0xffe3;
const KEY_V = 0x0076;

const bar = document.getElementById("bar");
const screen = document.getElementById("screen");
const scroll = document.getElementById("scroll");
const overlay = document.getElementById("overlay");

function boxFromLocation() {
  const match = /^\/viewer\/([^/]+)\/?$/.exec(window.location.pathname);
  const name = match ? decodeURIComponent(match[1]) : new URLSearchParams(window.location.search).get("box") || "";
  return NAME_RE.test(name) ? name : "";
}

/** "fit" (scale to the window) or a percentage of the box's real pixels, remembered in this browser. */
function readZoom() {
  try {
    const saved = Number(window.localStorage.getItem("trumanbox.viewer.zoom"));
    if (ZOOMS.includes(saved)) return saved;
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
  paintState();
}

function paintState() {
  const map = {
    connecting: ["busy", "viewer.state.connecting"],
    connected: ["running", "viewer.state.connected"],
    reconnecting: ["busy", "viewer.state.reconnecting"],
    stopped: ["stopped", "viewer.state.stopped"],
    failed: ["degraded", "viewer.state.disconnected"],
  };
  const [cls, key] = map[v.phase];
  stateEl.className = `pill ${cls}`;
  clear(stateEl).append(cls === "busy" ? spinner() : h("i", { "aria-hidden": "true" }), t(key, { n: v.countdown }));
  pasteBtn.disabled = v.phase !== "connected";
  youEl.hidden = v.phase !== "connected";
  clear(youEl).append(icon("hand", 13), h("span", null, t("viewer.you")));
  youEl.title = t("viewer.you.hint");
  screen.classList.toggle("dim", v.phase !== "connected");
  paintOverlay();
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
  }
  card.append(h("a", { class: "btn ghost", href: "/" }, icon("arrow-left", 16), t("viewer.back")));
  clear(overlay).append(card);
  if (focused) card.querySelector("button, a")?.focus();
}

function setPhase(phase, problem = "") {
  v.phase = phase;
  v.problem = problem;
  paintState();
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
  pctBtn.textContent = `${v.zoom === "fit" ? currentZoom() || 100 : v.zoom}%`;
  const now = v.zoom === "fit" ? currentZoom() || 100 : v.zoom;
  outBtn.disabled = now <= ZOOMS[0];
  inBtn.disabled = now >= ZOOMS[ZOOMS.length - 1];
}

// noVNC always scales the picture to the element it lives in, so it also maps the pointer. Zooming is
// giving that element the size we want and letting the page scroll around it.
function applyZoom() {
  const canvas = screen.querySelector("canvas");
  const fit = v.zoom === "fit" || !canvas || !canvas.width;
  if (v.rfb) {
    v.rfb.clipViewport = false;
    v.rfb.scaleViewport = true;
  }
  scroll.classList.toggle("zoomed", !fit);
  screen.style.width = fit ? "" : `${Math.round((canvas.width * v.zoom) / 100)}px`;
  screen.style.height = fit ? "" : `${Math.round((canvas.height * v.zoom) / 100)}px`;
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

function stepZoom(direction) {
  const now = v.zoom === "fit" ? currentZoom() || 100 : v.zoom;
  const next = direction > 0 ? ZOOMS.find((z) => z > now) : [...ZOOMS].reverse().find((z) => z < now);
  if (next) setZoom(next);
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

async function connect() {
  dropRfb();
  if (!box) return setPhase("failed", "viewer.overlay.nobox");
  setPhase("connecting");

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

  if (!v.RFB) {
    try {
      v.RFB = (await import(NOVNC_RFB)).default;
    } catch {
      return setPhase("failed", "viewer.overlay.novnc");
    }
  }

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
  applyZoom();

  rfb.addEventListener("connect", () => {
    if (v.rfb !== rfb) return;
    v.attempts = 0;
    setPhase("connected");
    applyZoom(); // the size of the box's screen is known now
    rfb.focus();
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
              rfb.sendKey(KEY_CONTROL_L, "ControlLeft", true);
              rfb.sendKey(KEY_V, "KeyV", true);
              rfb.sendKey(KEY_V, "KeyV", false);
              rfb.sendKey(KEY_CONTROL_L, "ControlLeft", false);
            }, 120);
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

// ----- start -----

clear(bar).append(
  backLink,
  h("span", { class: "viewer-name mono" }, box || "?"),
  stateEl,
  youEl,
  h("span", { class: "bar-spacer" }),
  h("div", { class: "viewer-tools" }, fitBtn, outBtn, pctBtn, inBtn, pasteBtn, fullBtn, h("span", { class: "viewer-prefs" }, prefsControls())),
);
paintBar();
onLangChange(paintBar);
connect();
document.getElementById("stage").append(elsewhereEl, alertsEl);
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
