// Entry point of the panel: decides between setup wizard, login and the bay.

import { api, ApiError, NAME_RE } from "./api.js";
import { SECRET_NAME_RE } from "./vault.js";
import { t, onLangChange, applyDefaultLang } from "./i18n.js";
import { h, clear, icon, mark, mascot, prefsControls, spinner, passwordInput, toast, openDialog, field } from "./ui.js";
import { mountWizard } from "./wizard.js";
import { mountBay } from "./bay.js";
import { mountWall } from "./wall.js";
import { mountSettings } from "./settings.js";
import { mountActivity } from "./activity.js";
import { openPasswordDialog } from "./password.js";
import { feedbackMenu, starLink } from "./feedback.js";

const top = document.getElementById("top");
const main = document.getElementById("main");
const foot = document.getElementById("foot");

let view = null; // {name, rerender, destroy}
const PANEL_VIEWS = ["bay", "wall", "settings", "activity"]; // the views of a signed-in person

function hashRoute() {
  const hash = window.location.hash;
  if (hash === "#wall") return { name: "wall" };
  if (hash === "#settings") return { name: "settings" };
  const m = /^#activity(?:=([a-z][a-z0-9-]{0,23}))?$/.exec(hash);
  if (m) return { name: "activity", box: m[1] || "" };
  return { name: "bay" };
}
let version = "";
let retryTimer = 0;
let minPassword = 8;
let typedPassword = ""; // what the person signed in with, kept in memory only until the bay is shown
let passwordOffered = false; // "choose your own password" is offered once per page load at most

function toLogin() {
  show("login", () => mountLogin(""));
}

const logoutBtn = h("button", { class: "btn outline small", type: "button", hidden: true, onclick: logout });
const passwordBtn = h("button", {
  class: "btn outline small",
  type: "button",
  hidden: true,
  onclick: () => openPasswordDialog({ minLength: minPassword, onUnauthed: toLogin }),
});
const localTag = h("span", { class: "brand-tag" });
const feedback = feedbackMenu(() => version);
feedback.hidden = true;
const star = starLink();
star.hidden = true;

function paintChrome() {
  document.querySelector(".skip").textContent = t("app.skip");
  clear(logoutBtn).append(icon("logout", 15), h("span", { class: "bar-label" }, t("nav.logout")));
  logoutBtn.setAttribute("aria-label", t("nav.logout"));
  logoutBtn.hidden = !view || !PANEL_VIEWS.includes(view.name);
  clear(passwordBtn).append(icon("key", 15), h("span", { class: "bar-label" }, t("nav.password")));
  passwordBtn.setAttribute("aria-label", t("nav.password"));
  passwordBtn.title = t("nav.password");
  passwordBtn.hidden = logoutBtn.hidden;
  feedback.hidden = !view; // not while the first answer is loading
  star.hidden = feedback.hidden;
  localTag.textContent = window.location.host;
  clear(foot).append(
    h(
      "div",
      { class: "foot-in" },
      h(
        "span",
        { class: "foot-brand" },
        mark(20),
        h("b", null, "TrumanBox"),
        version ? h("span", { class: "mono" }, t("app.version", { version })) : null,
        version && view && PANEL_VIEWS.includes(view.name) ? h("button", { class: "link-btn", type: "button", onclick: checkForUpdates }, t("update.check")) : null,
      ),
      h("span", { class: "foot-tagline" }, t("app.tagline")),
      h("span", null, t("app.chromium")),
    ),
  );
  document.title = view && view.name === "bay" ? `${t("bay.title")} · TrumanBox` : "TrumanBox";
}

// The server never calls out. The person's browser asks GitHub: on the "Check for updates" click, and (unless
// settings.json "update_check" is false) by itself at most once a day, without cookies or referrer. What it
// learns is handed to the server (PUT /api/update-seen), which tells agents once per session.
const RELEASES = "https://api.github.com/repos/NicolasCarrasco/trumanbox/releases/latest";
const INSTALL_UNIX = "curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh";
const INSTALL_WINDOWS = "irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex";
const UPDATE_KEY = "trumanbox.update"; // {at, version, name, url}: the last answer, and when it came
const SNOOZE_KEY = "trumanbox.update.snooze"; // {"<version>": until-ms}: "Remind me later"
const DAY = 24 * 60 * 60 * 1000;

/** Is version a newer than b? Both like "0.2.1". */
function newer(a, b) {
  const [x, y] = [a, b].map((v) => v.split(".").map((n) => parseInt(n, 10) || 0));
  for (let i = 0; i < 3; i += 1) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}

function readJson(key) {
  try {
    const value = JSON.parse(window.localStorage.getItem(key) || "null");
    return value && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function writeJson(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode, or storage full: the check just runs again next time */
  }
}

/** The latest release, as {version, name, url}, or null. Remembered in this browser with the time it was asked. */
async function fetchLatest() {
  let latest = null;
  try {
    const res = await fetch(RELEASES, { headers: { Accept: "application/vnd.github+json" }, credentials: "omit", referrerPolicy: "no-referrer" });
    if (res.ok) {
      const data = await res.json();
      const tag = String(data.tag_name || "").replace(/^v/, "");
      const url = String(data.html_url || "");
      if (/^\d+\.\d+\.\d+/.test(tag)) {
        latest = { version: tag, name: String(data.name || "").slice(0, 120), url: /^https:\/\/github\.com\//.test(url) ? url : "" };
      }
    }
  } catch {
    /* offline, or GitHub did not answer */
  }
  writeJson(UPDATE_KEY, { at: Date.now(), ...(latest || {}) }); // a failure also waits a day
  // Tell the server what was seen, so agents mention it too; it keeps nothing when "update_check" is false.
  if (latest && latest.url.startsWith("https://github.com/NicolasCarrasco/trumanbox/")) api.updateSeen(latest.version, latest.url).catch(() => {});
  return latest;
}

let updateAvailable = null; // {version, name, url} when a newer release is known and not snoozed
const updateBtn = h("button", { class: "btn outline small update-pill", type: "button", hidden: true, onclick: () => updateAvailable && openUpdate(updateAvailable) });

function paintUpdate() {
  updateBtn.hidden = !updateAvailable || !view || !PANEL_VIEWS.includes(view.name);
  if (!updateAvailable) return;
  const text = t("update.pill", { version: updateAvailable.version });
  clear(updateBtn).append(h("span", { class: "update-dot", "aria-hidden": "true" }), icon("download", 15), h("span", { class: "bar-label" }, text));
  updateBtn.setAttribute("aria-label", text);
  updateBtn.title = text;
}

function snoozed(v) {
  const until = Number((readJson(SNOOZE_KEY) || {})[v]) || 0;
  return until > Date.now();
}

function noteLatest(latest) {
  updateAvailable = latest && version && newer(latest.version, version) && !snoozed(latest.version) ? latest : null;
  paintUpdate();
}

/** Once the panel is shown: the day's answer from this browser, or a new question to GitHub. Silent on failure. */
async function autoCheck(enabled) {
  if (!enabled || !version) return;
  const cached = readJson(UPDATE_KEY);
  const fresh = cached && Number(cached.at) > Date.now() - DAY && Number(cached.at) <= Date.now();
  noteLatest(fresh ? (cached.version ? cached : null) : await fetchLatest());
}

function openUpdate(latest) {
  openDialog({
    title: t("update.available", { version: latest.version }),
    body: ({ close }) =>
      h(
        "div",
        { class: "stack" },
        latest.name && latest.name.replace(/^v/, "") !== latest.version ? h("p", null, h("strong", null, latest.name)) : null,
        h("p", null, t("update.how", { current: version })),
        field(t("update.command"), /Win/i.test(navigator.platform || navigator.userAgent) ? INSTALL_WINDOWS : INSTALL_UNIX, { block: true }),
        h("p", { class: "muted" }, t("update.agent")),
        h(
          "div",
          { class: "actions split" },
          h(
            "button",
            {
              class: "btn ghost",
              type: "button",
              onclick: () => {
                const snooze = readJson(SNOOZE_KEY) || {};
                for (const [v, until] of Object.entries(snooze)) if (!(Number(until) > Date.now())) delete snooze[v];
                writeJson(SNOOZE_KEY, { ...snooze, [latest.version]: Date.now() + 7 * DAY });
                noteLatest(latest);
                close();
              },
            },
            t("update.later"),
          ),
          latest.url
            ? h("a", { class: "btn outline", href: latest.url, target: "_blank", rel: "noopener noreferrer" }, t("update.notes"), icon("open", 14))
            : null,
        ),
      ),
  });
}

async function checkForUpdates() {
  const latest = await fetchLatest();
  if (!latest) return toast(t("update.failed"), "error");
  if (!newer(latest.version, version)) {
    noteLatest(null);
    return toast(t("update.none", { version }));
  }
  updateAvailable = latest; // asked for by hand: shown even if it was snoozed
  paintUpdate();
  openUpdate(latest);
}

function show(name, mount) {
  window.clearTimeout(retryTimer);
  if (view) view.destroy();
  view = { name, rerender() {}, destroy() {} };
  Object.assign(view, mount() || {});
  paintChrome();
  paintUpdate();
}

/** An agent's box_request_secret link: /?secrets=<box>&name=<secret>&site=<origin>. Carries no value. */
function secretLink() {
  const q = new URLSearchParams(window.location.search);
  const box = q.get("secrets") || "";
  if (!NAME_RE.test(box)) return null;
  const name = (q.get("name") || "").toLowerCase();
  return { box, name: SECRET_NAME_RE.test(name) ? name : "", site: (q.get("site") || "").slice(0, 300) };
}

/** Where to go after signing in: only our own viewer pages are accepted. */
function nextPath() {
  const next = new URLSearchParams(window.location.search).get("next") || "";
  return /^\/(viewer\/[a-z][a-z0-9-]{0,23}|h\/[a-z2-9]{10})$/.test(next) ? next : "";
}

async function boot() {
  let result;
  try {
    result = await api.boot();
  } catch {
    return show("unreachable", mountUnreachable);
  }
  version = result.state.version || version;
  minPassword = result.state.minAdminPassword || minPassword;
  if (!result.state.setupDone) {
    return show("wizard", () =>
      mountWizard(main, { minPassword: result.state.minAdminPassword, onDone: boot, onAlreadySetUp: () => show("login", () => mountLogin(t("setup.already"))) }),
    );
  }
  if (!result.authed) return toLogin();
  const next = nextPath();
  if (next) return window.location.replace(next);
  applyDefaultLang(result.state.locale); // settings.json "locale", when this browser has no saved choice
  autoCheck(result.state.updateCheck); // settings.json "update_check": GitHub, from this browser, once a day
  const route = hashRoute();
  if (route.name === "wall") return show("wall", () => mountWall(main, { state: result.state, onUnauthed: toLogin }));
  if (route.name === "settings") return show("settings", () => mountSettings(main, { state: result.state, onUnauthed: toLogin }));
  if (route.name === "activity") return show("activity", () => mountActivity(main, { state: result.state, box: route.box, onUnauthed: toLogin }));
  show("bay", () => mountBay(main, { state: result.state, onUnauthed: toLogin }));
  const current = typedPassword;
  typedPassword = "";
  const asked = secretLink();
  if (new URLSearchParams(window.location.search).get("unlock") === "1") {
    window.history.replaceState(null, "", "/");
    view.openUnlock(); // an agent found the box secrets locked (box_fill_secret: vault_locked)
    return;
  }
  if (asked) {
    window.history.replaceState(null, "", "/"); // a reload, or the next sign-in, does not open it again
    view.openSecrets(asked.box, asked.name ? { name: asked.name, site: asked.site } : null);
    return; // the offer to choose a password waits for the next visit
  }
  // The password was made up by whoever installed TrumanBox: offer, once, to choose one.
  if (result.state.passwordGenerated && !passwordOffered) {
    passwordOffered = true;
    openPasswordDialog({ current, minLength: minPassword, first: true, onUnauthed: toLogin });
  }
}

async function logout() {
  logoutBtn.disabled = true;
  try {
    await api.logout(); // ends the session on the server; the cookie stops working everywhere
  } catch (err) {
    // 401: the session was already gone. Anything else: we are still signed in, so say so.
    if (!(err instanceof ApiError) || (err.status !== 401 && err.status !== 403)) {
      logoutBtn.disabled = false;
      return toast(t("nav.logout.failed"), "error");
    }
  }
  logoutBtn.disabled = false;
  show("login", () => mountLogin(t("login.signedOut")));
}

function mountLoading() {
  clear(main).append(h("div", { class: "center-state", role: "status" }, spinner(), h("span", { class: "sr-only" }, t("app.loading"))));
}

function mountUnreachable() {
  function render() {
    clear(main).append(
      h(
        "div",
        { class: "center-state" },
        mascot("mascot", "dim"),
        h("h1", null, t("app.unreachable.title")),
        h("p", { class: "muted" }, t("app.unreachable.body")),
        h("button", { class: "btn primary", type: "button", onclick: boot }, icon("revive", 16), t("app.retry")),
      ),
    );
  }
  render();
  retryTimer = window.setTimeout(function again() {
    if (document.hidden) retryTimer = window.setTimeout(again, 5000);
    else boot();
  }, 5000);
  return { rerender: render };
}

function mountLogin(note) {
  const s = { error: "", busy: false, value: "" };
  function render() {
    const pw = passwordInput({
      id: "login-pw",
      name: "password",
      autocomplete: "current-password",
      required: true,
      value: s.value,
      "aria-describedby": s.error ? "login-error" : undefined,
      "aria-invalid": s.error ? "true" : undefined,
      oninput: (e) => (s.value = e.target.value),
    });
    const submit = h("button", { class: "btn primary wide", type: "submit", disabled: s.busy }, s.busy ? spinner() : null, t("login.submit"));
    clear(main).append(
      h(
        "div",
        { class: "login" },
        h(
          "form",
          {
            class: "card stack login-card",
            novalidate: true,
            onsubmit: async (e) => {
              e.preventDefault();
              if (s.busy || !s.value) return pw.input.focus();
              s.busy = true;
              s.error = "";
              render();
              try {
                await api.login(s.value);
              } catch (err) {
                s.busy = false;
                const wrong = err instanceof ApiError && (err.status === 401 || err.status === 403);
                s.error = wrong ? t("login.wrong") : err instanceof ApiError && err.status === 0 ? t("app.unreachable.title") : t("common.error");
                s.errorKey = wrong ? "login.wrong" : "";
                render();
                document.getElementById("login-pw")?.select();
                return;
              }
              typedPassword = s.value;
              s.value = "";
              boot();
            },
          },
          mark(44),
          h("h1", null, t("login.title")),
          h("p", { class: "muted" }, note || t("login.body")),
          h("label", { class: "label", for: "login-pw" }, t("login.password")),
          pw.el,
          s.error ? h("p", { class: "field-error", id: "login-error", role: "alert" }, s.error) : null,
          submit,
        ),
        h("p", { class: "login-forgot muted" }, t("login.forgot"), " ", h("code", null, "docker exec -it trumanbox trumanbox passwd"), h("br"), t("login.forgot.windows")),
        h("p", { class: "login-tagline muted" }, t("app.tagline")),
      ),
    );
  }
  render();
  document.getElementById("login-pw")?.focus();
  return {
    rerender() {
      if (s.errorKey) s.error = t(s.errorKey);
      render();
    },
  };
}

clear(top).append(
  h(
    "div",
    { class: "top-in" },
    h("a", { class: "brand", href: "/", "aria-label": "TrumanBox" }, mark(28), h("span", { class: "brand-name" }, "TrumanBox"), localTag),
    h("div", { class: "top-actions" }, updateBtn, star, feedback, prefsControls(), passwordBtn, logoutBtn),
  ),
);
onLangChange(() => {
  if (view) view.rerender();
  paintChrome();
  paintUpdate();
});
paintChrome();
mountLoading();
boot();
// "#wall" is the wall, "#settings" the settings, "#activity" (or "#activity=<box>") the activity log;
// anything else is the bay.
window.addEventListener("hashchange", () => {
  const wanted = hashRoute();
  if (view && PANEL_VIEWS.includes(view.name) && (view.name !== wanted.name || wanted.name === "activity")) boot();
});
