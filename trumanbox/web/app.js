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
import { feedbackMenu } from "./feedback.js";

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

// The server never calls out. This asks GitHub from the person's browser, and only on this click.
const RELEASES = "https://api.github.com/repos/NicolasCarrasco/trumanbox/releases/latest";
const INSTALL_UNIX = "curl -fsSL https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.sh | sh";
const INSTALL_WINDOWS = "irm https://raw.githubusercontent.com/NicolasCarrasco/trumanbox/main/install.ps1 | iex";

/** Is version a newer than b? Both like "0.2.1". */
function newer(a, b) {
  const [x, y] = [a, b].map((v) => v.split(".").map((n) => parseInt(n, 10) || 0));
  for (let i = 0; i < 3; i += 1) if ((x[i] || 0) !== (y[i] || 0)) return (x[i] || 0) > (y[i] || 0);
  return false;
}

async function checkForUpdates() {
  let latest = "";
  try {
    const res = await fetch(RELEASES, { headers: { Accept: "application/vnd.github+json" }, credentials: "omit", referrerPolicy: "no-referrer" });
    if (res.ok) latest = String((await res.json()).tag_name || "").replace(/^v/, "");
  } catch {
    /* offline, or GitHub did not answer */
  }
  if (!/^\d+\.\d+\.\d+/.test(latest)) return toast(t("update.failed"), "error");
  if (!newer(latest, version)) return toast(t("update.none", { version }));
  openDialog({
    title: t("update.available", { version: latest }),
    body: () =>
      h(
        "div",
        { class: "stack" },
        h("p", null, t("update.how", { current: version })),
        field(t("update.command"), /Win/i.test(navigator.platform || navigator.userAgent) ? INSTALL_WINDOWS : INSTALL_UNIX, { block: true }),
        h("p", { class: "muted" }, t("update.agent")),
      ),
  });
}

function show(name, mount) {
  window.clearTimeout(retryTimer);
  if (view) view.destroy();
  view = { name, rerender() {}, destroy() {} };
  Object.assign(view, mount() || {});
  paintChrome();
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
    h("div", { class: "top-actions" }, feedback, prefsControls(), passwordBtn, logoutBtn),
  ),
);
onLangChange(() => {
  if (view) view.rerender();
  paintChrome();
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
