// Box secrets in the panel: GET/PUT/DELETE /api/boxes/<box>/vault (docs/secrets.md).
// The person stores values here; agents fill them by name and never see them. A value goes out in the PUT body
// only: it is never shown, kept in memory after the request, or put in a URL. Linked secrets (a command that
// reads the person's own vault) are made with `trumanbox secret link` and only listed here.
// An agent that needs a secret calls box_request_secret: its link opens this dialog with the form filled in.

import { api, ApiError } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, icon, openDialog, passwordInput, spinner, toast, ago } from "./ui.js";

export const SECRET_NAME_RE = /^[a-z0-9][a-z0-9_.-]{0,39}$/;

let openOne = null;
let unlockOpen = null;

const AUTO_LOCK_CHOICES = [0, 15, 60, 240, 1440];

/**
 * Unlock box secrets protected by a passphrase: POST /api/vault/unlock. The passphrase is the vault's own,
 * never the panel's password; it is sent once and not kept.
 * options.status     the vault status as known ({autoLockMinutes}), to preselect the auto-lock
 * options.onUnlocked called with the new status
 */
export function openUnlockDialog({ status = null, onUnauthed, onUnlocked } = {}) {
  if (unlockOpen) unlockOpen.close();
  const phrase = passwordInput({ id: "unlock-pw", name: "vault-passphrase", autocomplete: "off", required: true });
  const current = status ? status.autoLockMinutes : 0;
  const choices = AUTO_LOCK_CHOICES.includes(current) ? AUTO_LOCK_CHOICES : [...AUTO_LOCK_CHOICES, current].sort((a, b) => a - b);
  const auto = h(
    "select",
    { id: "unlock-auto", class: "input" },
    choices.map((m) => h("option", { value: String(m), selected: m === current }, m ? t("vault.lock.after", { n: m }) : t("vault.lock.never"))),
  );
  const error = h("p", { class: "notice error", role: "alert", hidden: true });
  const submit = h("button", { class: "btn primary", type: "submit" }, icon("key", 16), t("vault.unlock.submit"));
  function fail(message) {
    clear(error).append(icon("alert", 16), message);
    error.hidden = false;
    submit.disabled = false;
    clear(submit).append(icon("key", 16), t("vault.unlock.submit"));
    phrase.input.select();
    phrase.input.focus();
  }
  const dlg = openDialog({
    title: t("vault.unlock.title"),
    onClose: () => {
      phrase.input.value = "";
      if (unlockOpen === dlg) unlockOpen = null;
    },
    body: ({ close }) =>
      h(
        "form",
        {
          class: "stack",
          novalidate: true,
          autocomplete: "off",
          onsubmit: async (e) => {
            e.preventDefault();
            if (!phrase.input.value) return fail(t("vault.unlock.missing"));
            error.hidden = true;
            submit.disabled = true;
            clear(submit).append(spinner(), t("vault.unlock.busy"));
            let got;
            try {
              got = await api.unlockVault(phrase.input.value, Number(auto.value));
            } catch (err) {
              phrase.input.value = "";
              const status = err instanceof ApiError ? err.status : -1;
              if (status === 401) {
                close();
                return onUnauthed && onUnauthed();
              }
              if (status === 403) return fail(t("vault.unlock.wrong"));
              if (status === 429) return fail(t("vault.unlock.slow"));
              return fail(err instanceof ApiError && err.message && err.message !== "network" ? err.message : t("common.error"));
            }
            phrase.input.value = "";
            close();
            toast(t("vault.unlock.done"));
            if (onUnlocked) onUnlocked(got);
          },
        },
        h("p", { class: "muted small" }, t("vault.unlock.body")),
        h("div", null, h("label", { class: "label", for: "unlock-pw" }, t("vault.unlock.passphrase")), phrase.el),
        h("div", null, h("label", { class: "label", for: "unlock-auto" }, t("vault.lock.auto")), auto, h("p", { class: "hint" }, t("vault.lock.auto.hint"))),
        error,
        h("div", { class: "actions split" }, h("button", { class: "btn ghost", type: "button", onclick: close }, t("common.cancel")), submit),
      ),
  });
  unlockOpen = dlg;
  phrase.input.focus();
  return dlg;
}

/**
 * options.box        the box's name
 * options.prefill    {name, site, note}: the form starts filled in (an agent's request)
 * options.onUnauthed called when the session is gone
 * options.onChange   called after a secret is stored or removed, or a request dismissed
 */
export function openVaultDialog({ box, prefill = null, onUnauthed, onChange } = {}) {
  if (openOne) openOne.close();
  const s = { secrets: null, requests: [], loadError: "", replacing: "", status: null };
  const lockBar = h("div", { class: "vault-lock" });

  const list = h("div", { class: "vault-list", "aria-live": "polite" });
  const asks = h("div", { class: "vault-requests" });
  const formTitle = h("h3", { class: "label vault-form-title" });
  const name = h("input", {
    id: "vault-name",
    class: "input mono",
    maxLength: 40,
    required: true,
    spellcheck: false,
    autocapitalize: "off",
    autocomplete: "off",
    placeholder: "shop-password",
    "aria-describedby": "vault-name-hint",
  });
  const sites = h("input", {
    id: "vault-sites",
    class: "input mono",
    spellcheck: false,
    autocapitalize: "off",
    autocomplete: "off",
    placeholder: "https://app.example.com",
    "aria-describedby": "vault-sites-hint",
  });
  const anySite = h("input", { id: "vault-any", type: "checkbox" });
  // autocomplete off: the browser's own password manager should not offer to keep a box's secret
  const value = passwordInput({ id: "vault-value", name: "vault-value", autocomplete: "off", required: true, "aria-describedby": "vault-value-hint" });
  const error = h("p", { class: "notice error", role: "alert", hidden: true });
  const submit = h("button", { class: "btn primary", type: "submit" });
  const cancelReplace = h("button", { class: "btn ghost", type: "button", hidden: true }, t("vault.form.new"));

  function paintForm() {
    formTitle.textContent = s.replacing ? t("vault.form.replace", { name: s.replacing }) : t("vault.form.add");
    name.readOnly = Boolean(s.replacing);
    cancelReplace.hidden = !s.replacing;
    sites.disabled = anySite.checked;
    clear(submit).append(icon("key", 16), t(s.replacing ? "vault.replace.submit" : "vault.add.submit"));
  }

  function fail(message, input) {
    clear(error).append(icon("alert", 16), message);
    error.hidden = false;
    submit.disabled = false;
    paintForm();
    if (input) input.focus();
  }

  function useEntry(entry) {
    s.replacing = entry.name;
    name.value = entry.name;
    anySite.checked = entry.any_site === true;
    sites.value = (entry.sites || []).join(", ");
    value.input.value = "";
    error.hidden = true;
    paintForm();
    value.input.focus();
  }

  function useRequest(req) {
    s.replacing = (s.secrets || []).some((x) => x.name === req.name && x.kind !== "linked") ? req.name : "";
    name.value = req.name;
    anySite.checked = false;
    sites.value = req.site || "";
    value.input.value = "";
    error.hidden = true;
    paintForm();
    value.input.focus();
  }

  function resetForm() {
    s.replacing = "";
    name.value = "";
    sites.value = "";
    anySite.checked = false;
    value.input.value = "";
    error.hidden = true;
    paintForm();
  }

  function where(entry) {
    if (entry.any_site) return t("vault.anySite.short");
    return entry.sites && entry.sites.length ? entry.sites.join(", ") : t("vault.noSite");
  }

  function unauthed(err) {
    if (err instanceof ApiError && err.status === 401) {
      dlg.close();
      if (onUnauthed) onUnauthed();
      return true;
    }
    return false;
  }

  async function remove(entry, button) {
    // Two steps: the first click asks, the second removes.
    if (!button.dataset.armed) {
      button.dataset.armed = "1";
      clear(button).append(icon("alert", 14), t("vault.delete.confirm"));
      return;
    }
    button.disabled = true;
    try {
      await api.deleteSecret(box, entry.name);
    } catch (err) {
      if (unauthed(err)) return;
      button.disabled = false;
      return toast(t("vault.delete.failed", { name: entry.name }), "error");
    }
    toast(t("vault.delete.done", { name: entry.name }));
    if (s.replacing === entry.name) resetForm();
    if (onChange) onChange();
    load();
  }

  async function dismiss(req, button) {
    button.disabled = true;
    try {
      await api.dismissSecretRequest(box, req.name);
    } catch (err) {
      if (unauthed(err)) return;
      button.disabled = false;
      return toast(t("common.error"), "error");
    }
    if (onChange) onChange();
    load();
  }

  function paintLock() {
    clear(lockBar);
    const st = s.status;
    lockBar.hidden = !st || !st.passphrase;
    if (lockBar.hidden) return dlg && dlg.dialog.querySelector(".vault-form")?.removeAttribute("inert");
    const formBox = dlg && dlg.dialog.querySelector(".vault-form");
    if (formBox) formBox.toggleAttribute("inert", st.locked);
    if (st.locked) {
      lockBar.className = "vault-lock notice locked";
      lockBar.append(
        icon("key", 16),
        h("div", null, h("strong", null, t("vault.locked")), h("p", { class: "small" }, t("vault.locked.body"))),
        h("button", { class: "btn human small", type: "button", onclick: () => openUnlockDialog({ status: st, onUnauthed: () => { dlg.close(); onUnauthed && onUnauthed(); }, onUnlocked: () => { if (onChange) onChange(); load(); } }) }, t("vault.unlock.go")),
      );
    } else {
      lockBar.className = "vault-lock notice";
      lockBar.append(
        icon("key", 16),
        h(
          "div",
          null,
          h("strong", null, t("vault.unlocked")),
          h("p", { class: "small muted" }, st.autoLockMinutes ? t("vault.unlocked.auto", { n: st.autoLockMinutes }) : t("vault.unlocked.manual")),
        ),
        h(
          "button",
          {
            class: "btn small",
            type: "button",
            onclick: async () => {
              try {
                await api.lockVault();
              } catch (err) {
                if (unauthed(err)) return;
                return toast(t("common.error"), "error");
              }
              toast(t("vault.lock.done"));
              if (onChange) onChange();
              load();
            },
          },
          t("vault.lock.now"),
        ),
      );
    }
  }

  function paintList() {
    paintLock();
    clear(asks);
    if (s.requests.length) {
      asks.append(
        h("p", { class: "label" }, t("vault.requests")),
        h(
          "ul",
          { class: "vault-items" },
          s.requests.map((req) =>
            h(
              "li",
              { class: "vault-item is-request" },
              h(
                "div",
                { class: "vault-item-main" },
                h("span", { class: "mono vault-item-name" }, req.name),
                h("span", { class: "muted small mono" }, req.site),
                req.note ? h("span", { class: "small vault-note" }, t("vault.requests.note", { note: req.note })) : null,
                req.created ? h("span", { class: "muted small" }, ago(req.created * 1000)) : null,
              ),
              h(
                "div",
                { class: "vault-item-actions" },
                h("button", { class: "btn human small", type: "button", onclick: () => useRequest(req) }, t("vault.requests.fill")),
                h("button", { class: "btn ghost small", type: "button", onclick: (e) => dismiss(req, e.currentTarget) }, t("vault.requests.dismiss")),
              ),
            ),
          ),
        ),
      );
    }
    clear(list);
    if (s.loadError) return list.append(h("p", { class: "notice error" }, icon("alert", 16), s.loadError));
    if (s.secrets === null) return list.append(h("div", { class: "center-state small" }, spinner()));
    if (!s.secrets.length) return list.append(h("p", { class: "muted small" }, t("vault.empty")));
    list.append(
      h(
        "ul",
        { class: "vault-items", "aria-label": t("vault.list") },
        s.secrets.map((entry) =>
          h(
            "li",
            { class: "vault-item" },
            h(
              "div",
              { class: "vault-item-main" },
              h("span", { class: "vault-item-head" }, h("span", { class: "mono vault-item-name" }, entry.name), h("span", { class: `vault-kind ${entry.kind}` }, t(`vault.kind.${entry.kind}`))),
              h("span", { class: `muted small${entry.any_site ? " vault-any" : ""} mono` }, where(entry)),
              entry.kind === "linked" ? h("span", { class: "muted small" }, t("vault.linked.hint")) : null,
              entry.updated ? h("span", { class: "muted small" }, t("vault.updated", { when: ago(entry.updated * 1000) })) : null,
            ),
            h(
              "div",
              { class: "vault-item-actions" },
              entry.kind === "linked" ? null : h("button", { class: "btn small", type: "button", onclick: () => useEntry(entry) }, t("vault.replace")),
              h(
                "button",
                { class: "btn ghost small danger", type: "button", "aria-label": `${t("vault.delete")}: ${entry.name}`, onclick: (e) => remove(entry, e.currentTarget) },
                icon("trash", 14),
                t("vault.delete"),
              ),
            ),
          ),
        ),
      ),
    );
  }

  async function load() {
    try {
      const got = await api.vault(box);
      s.secrets = got.secrets;
      s.requests = got.requests;
      s.status = got.status;
      s.loadError = "";
    } catch (err) {
      if (unauthed(err)) return;
      s.loadError = err instanceof ApiError && err.status === 404 ? t("vault.noBox", { box }) : t("common.error");
    }
    paintList();
  }

  async function save(e) {
    e.preventDefault();
    const wanted = name.value.trim().toLowerCase();
    if (!SECRET_NAME_RE.test(wanted)) return fail(t("vault.name.invalid"), name);
    const origins = sites.value.split(/[\s,]+/).filter(Boolean);
    if (!anySite.checked && !origins.length) return fail(t("vault.sites.missing"), sites);
    if (!value.input.value) return fail(t("vault.value.missing"), value.input);
    error.hidden = true;
    submit.disabled = true;
    clear(submit).append(spinner(), t("vault.saving"));
    try {
      await api.putSecret(box, wanted, value.input.value, anySite.checked ? [] : origins, anySite.checked);
    } catch (err) {
      value.input.value = "";
      if (unauthed(err)) return;
      if (err instanceof ApiError && err.status === 423) {
        load();
        return fail(t("vault.locked.body"));
      }
      return fail(err instanceof ApiError && err.status !== 0 && err.message && err.message !== "network" ? err.message : t("common.error"), value.input);
    }
    submit.disabled = false;
    toast(t("vault.saved", { name: wanted, box }));
    resetForm();
    if (onChange) onChange();
    load();
  }

  anySite.addEventListener("change", paintForm);
  cancelReplace.addEventListener("click", resetForm);

  const dlg = openDialog({
    title: t("vault.title", { box }),
    variant: "sheet",
    onClose: () => {
      value.input.value = "";
      if (openOne === dlg) openOne = null;
    },
    body: () =>
      h(
        "div",
        { class: "stack vault" },
        h("p", { class: "muted small" }, t("vault.intro")),
        lockBar,
        asks,
        list,
        h(
          "form",
          { class: "stack vault-form", novalidate: true, autocomplete: "off", onsubmit: save },
          formTitle,
          h("div", null, h("label", { class: "label", for: "vault-name" }, t("vault.name")), name, h("p", { class: "hint", id: "vault-name-hint" }, t("vault.name.hint"))),
          h("div", null, h("label", { class: "label", for: "vault-sites" }, t("vault.sites")), sites, h("p", { class: "hint", id: "vault-sites-hint" }, t("vault.sites.hint"))),
          h("label", { class: "check", for: "vault-any" }, anySite, h("span", null, t("vault.anySite"))),
          h("div", null, h("label", { class: "label", for: "vault-value" }, t("vault.value")), value.el, h("p", { class: "hint", id: "vault-value-hint" }, t("vault.value.hint"))),
          error,
          h("div", { class: "actions split" }, cancelReplace, submit),
          h("p", { class: "muted small" }, t("vault.cli"), " ", h("code", null, `trumanbox secret link ${box} <name> --site … --from "…"`)),
        ),
      ),
  });
  openOne = dlg;
  paintForm();
  paintList();
  load().then(() => {
    // The request's secret may be stored already (its value was wrong): then the form replaces it.
    if (prefill && prefill.name && name.value === prefill.name && !s.replacing) {
      s.replacing = (s.secrets || []).some((x) => x.name === prefill.name && x.kind !== "linked") ? prefill.name : "";
      paintForm();
    }
  });
  if (prefill && prefill.name) {
    name.value = prefill.name;
    sites.value = prefill.site || "";
    value.input.focus();
  } else {
    name.focus();
  }
  return dlg;
}

// ----- sensitive actions (alerts.py): shown, never blocked -----

/** "Claude Code filled shop-password on https://shop.example.com" */
export function alertText(e) {
  const who = e.who.replace(/\s*\(session [^)]*\)\s*$/, "") || t("card.agent");
  return t(`alert.${e.kind}`, { who, secret: e.secret, origin: e.origin || t("vault.noSite") });
}

/** The box's recent sensitive actions: GET /api/boxes/<box>/events. */
export function openEventsDialog({ box, onUnauthed } = {}) {
  const list = h("div", { "aria-live": "polite" }, h("div", { class: "center-state small" }, spinner()));
  const dlg = openDialog({
    title: t("alert.list", { name: box }),
    variant: "sheet",
    body: () => h("div", { class: "stack" }, h("p", { class: "muted small" }, t("alert.intro")), list),
  });
  api.events(box, 50).then(
    (events) => {
      clear(list).append(
        events.length
          ? h(
              "ul",
              { class: "vault-items" },
              events.map((e) =>
                h(
                  "li",
                  { class: "vault-item alert-item" },
                  h(
                    "div",
                    { class: "vault-item-main" },
                    h("span", null, alertText(e)),
                    h("span", { class: "muted small" }, [e.field ? `${e.field} · ` : "", e.at ? new Date(e.at).toLocaleString() : ""].join("")),
                  ),
                ),
              ),
            )
          : h("p", { class: "muted small" }, t("alert.none")),
      );
    },
    (err) => {
      if (err instanceof ApiError && err.status === 401) {
        dlg.close();
        return onUnauthed && onUnauthed();
      }
      clear(list).append(h("p", { class: "notice error" }, icon("alert", 16), t("common.error")));
    },
  );
  return dlg;
}
