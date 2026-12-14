// The page an agent's handoff link opens (/h/<id>), made for a phone: approve or deny, type a one-time
// code, or take the box's screen for a step. The request is in trumanbox/handoff.py; the agent reads the
// answer with box_handoff_status. Only the panel session gets here (the daemon sends anyone else to sign in).

import { api, ApiError } from "./api.js";
import { t, onLangChange } from "./i18n.js";
import { h, clear, icon, mark, prefsControls, spinner, toast, ago } from "./ui.js";

const POLL_MS = 3000;
const SHOT_MS = 3000;
const root = document.getElementById("handoff");
const id = (/^\/h\/([a-z2-9]{10})\/?$/.exec(window.location.pathname) || [])[1] || "";

let item = null;
let note = "";
let enter = true;
let busy = false;
let shotTimer = 0;
let shotUrl = "";

function kindTitle(kind) {
  return t(`handoff.kind.${kind}`);
}

async function load() {
  try {
    item = await api.handoff(id);
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return window.location.replace(`/?next=/h/${id}`);
    item = { missing: true };
  }
  paint();
}

/** A small live picture of the box's screen, so the person sees where a code or a click goes. */
function preview() {
  const img = h("img", { class: "handoff-shot", alt: t("handoff.shot.alt", { box: item.box }) });
  const refresh = async () => {
    if (!img.isConnected) return;
    try {
      const blob = await api.screenshot(item.box, Math.min(1280, Math.round(window.innerWidth * (window.devicePixelRatio || 1))));
      if (shotUrl) URL.revokeObjectURL(shotUrl);
      shotUrl = URL.createObjectURL(blob);
      img.src = shotUrl;
    } catch {
      /* the box may be waking up: the next round tries again */
    }
    shotTimer = window.setTimeout(refresh, SHOT_MS);
  };
  window.clearTimeout(shotTimer);
  window.setTimeout(refresh, 0);
  return h("a", { class: "handoff-shot-link", href: viewerHref(), title: t("handoff.open") }, img);
}

function viewerHref() {
  return `/viewer/${encodeURIComponent(item.box)}?handoff=${id}`;
}

async function send(fn, okKey) {
  if (busy) return;
  busy = true;
  paint();
  try {
    item = await fn();
    if (navigator.vibrate) navigator.vibrate(20);
    toast(t(okKey));
  } catch (err) {
    toast(err instanceof ApiError && err.message ? err.message : t("handoff.error"), "error");
    await load();
  } finally {
    busy = false;
    paint();
  }
}

function noteField() {
  const area = h("textarea", { class: "handoff-note", rows: 2, maxlength: 200, placeholder: t("handoff.note.ph"), "aria-label": t("handoff.note") });
  area.value = note;
  area.addEventListener("input", () => (note = area.value));
  return area;
}

function approveBody() {
  return [
    noteField(),
    h(
      "div",
      { class: "handoff-actions two" },
      h("button", { class: "btn outline handoff-big", type: "button", disabled: busy, onclick: () => send(() => api.answerHandoff(id, "deny", note), "handoff.sent.denied") }, icon("x", 20), t("handoff.deny")),
      h("button", { class: "btn primary handoff-big", type: "button", disabled: busy, onclick: () => send(() => api.answerHandoff(id, "approve", note), "handoff.sent.approved") }, icon("check", 20), t("handoff.approve")),
    ),
  ];
}

function codeBody() {
  const input = h("input", {
    class: "handoff-code",
    type: "text",
    inputmode: "numeric",
    autocomplete: "one-time-code",
    autocapitalize: "off",
    autocorrect: "off",
    spellcheck: "false",
    maxlength: 32,
    enterkeyhint: "send",
    "aria-label": item.text || t("handoff.code.label"),
    placeholder: "••••••",
  });
  const box = h("input", { type: "checkbox", checked: enter });
  box.addEventListener("change", () => (enter = box.checked));
  const submit = () => {
    const code = input.value.trim();
    if (!code) return input.focus();
    input.value = ""; // the code leaves the page as soon as it is sent
    send(() => api.handoffCode(id, code, enter), "handoff.sent.code");
  };
  input.addEventListener("keydown", (e) => e.key === "Enter" && (e.preventDefault(), submit()));
  window.setTimeout(() => input.focus(), 50);
  return [
    h("p", { class: "handoff-help" }, t("handoff.code.help")),
    input,
    h("label", { class: "handoff-check" }, box, h("span", null, t("handoff.code.enter"))),
    h("div", { class: "handoff-actions" }, h("button", { class: "btn primary handoff-big", type: "button", disabled: busy, onclick: submit }, icon("key", 20), t("handoff.code.send"))),
  ];
}

function takeoverBody() {
  // The step happens on the screen, not on this page: opening it is the main action, and "I did it" only
  // reports a step already made (a person once tapped Done first and the check was still on the screen).
  return [
    h("ol", { class: "handoff-steps" }, h("li", null, t("handoff.takeover.step1")), h("li", null, t("handoff.takeover.step2"))),
    h("a", { class: "btn primary handoff-big", href: viewerHref() }, icon("hand", 20), t("handoff.open")),
    h(
      "div",
      { class: "handoff-actions" },
      h("button", { class: "btn outline", type: "button", disabled: busy, onclick: () => send(() => api.answerHandoff(id, "done", note), "handoff.sent.done") }, icon("check", 16), t("handoff.done")),
    ),
  ];
}

function answered() {
  const good = item.status === "approved" || item.status === "done";
  return h(
    "section",
    { class: `handoff-card answered ${good ? "good" : item.status}` },
    h("span", { class: "handoff-badge" }, icon(good ? "check" : item.status === "denied" ? "x" : "alert", 28)),
    h("h1", null, t(`handoff.status.${item.status}`)),
    h("p", { class: "muted" }, t("handoff.status.after")),
    item.note ? h("p", { class: "handoff-quote" }, item.note) : null,
    h("a", { class: "btn ghost", href: "/" }, t("handoff.panel")),
  );
}

function paint() {
  clear(root);
  const top = h("header", { class: "handoff-top" }, h("a", { href: "/", class: "handoff-brand", "aria-label": "TrumanBox" }, mark(22)), h("span", { class: "bar-spacer" }), prefsControls());
  if (!item) return root.append(top, h("div", { class: "handoff-card" }, spinner()));
  if (item.missing) {
    return root.append(top, h("section", { class: "handoff-card answered expired" }, h("h1", null, t("handoff.missing")), h("p", { class: "muted" }, t("handoff.missing.help")), h("a", { class: "btn ghost", href: "/" }, t("handoff.panel"))));
  }
  document.title = `${item.status === "pending" ? "● " : ""}${kindTitle(item.kind)} · TrumanBox`;
  if (item.status !== "pending") return root.append(top, answered());
  // A step on the screen is done on the screen: go straight there. The viewer shows the request on top.
  if (item.kind === "takeover") return window.location.replace(viewerHref());
  const body = item.kind === "approve" ? approveBody() : item.kind === "code" ? codeBody() : takeoverBody();
  root.append(
    top,
    h(
      "section",
      { class: `handoff-card ${item.kind}` },
      h("p", { class: "handoff-kind" }, icon(item.kind === "code" ? "key" : item.kind === "approve" ? "user" : "hand", 16), kindTitle(item.kind)),
      h("h1", { class: "handoff-text" }, item.text || t(`handoff.default.${item.kind}`)),
      h(
        "p",
        { class: "handoff-meta" },
        h("span", { class: "mono" }, item.box),
        item.site ? h("span", null, " · ", item.site.replace(/^https?:\/\//, "")) : null,
        item.who ? h("span", null, " · ", item.who) : null,
        item.at ? h("span", null, " · ", ago(item.at)) : null,
      ),
      preview(),
      ...body,
      busy ? h("div", { class: "handoff-busy" }, spinner()) : null,
    ),
  );
}

async function poll() {
  // Also after an answer: an agent may reopen the same request for the next part of a step.
  if (item && !item.missing && item.status !== "expired" && !busy && !document.querySelector(".handoff-code:focus, .handoff-note:focus")) {
    try {
      const fresh = await api.handoff(id);
      if (fresh.status !== item.status || fresh.at !== item.at) {
        const more = item.status !== "pending" && fresh.status === "pending";
        item = fresh;
        paint();
        if (more) {
          toast(t("handoff.more"));
          if (navigator.vibrate) navigator.vibrate([60, 60, 60]);
        }
      }
    } catch {
      /* keep what is shown */
    }
  }
  window.setTimeout(poll, POLL_MS);
}

onLangChange(paint);
load();
window.setTimeout(poll, POLL_MS);
