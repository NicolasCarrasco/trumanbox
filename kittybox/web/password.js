// Changing the admin password of the panel: POST /api/password.
// "first" is the one-time offer after signing in with a password an installer generated.

import { api, ApiError } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, icon, openDialog, passwordInput, spinner, toast } from "./ui.js";

let open = false;

/**
 * options.current    the password the person just typed to sign in, when known (never stored)
 * options.minLength  from the state document
 * options.first      true for the offer after a generated password: explains it and adds "keep it"
 * options.onUnauthed called when the session is gone
 */
export function openPasswordDialog({ current = "", minLength = 8, first = false, onUnauthed } = {}) {
  if (open) return null;
  open = true;
  let known = current;
  let settled = false; // saved, or kept: nothing more to tell the server when the dialog closes

  const now = passwordInput({ id: "pw-current", name: "current", autocomplete: "current-password", required: true });
  const next = passwordInput({ id: "pw-new", name: "new-password", autocomplete: "new-password", required: true, minLength, "aria-describedby": "pw-new-hint" });
  const again = passwordInput({ id: "pw-again", name: "new-password-again", autocomplete: "new-password", required: true });
  const nowRow = h("div", { hidden: Boolean(known) }, h("label", { class: "label", for: "pw-current" }, t("password.current")), now.el);
  const error = h("p", { class: "notice error", role: "alert", hidden: true });
  const submit = h("button", { class: "btn primary", type: "submit" }, t("password.save"));

  function fail(message, input) {
    clear(error).append(icon("alert", 16), message);
    error.hidden = false;
    submit.disabled = false;
    clear(submit).append(t("password.save"));
    if (input) input.focus();
  }

  const dlg = openDialog({
    title: t(first ? "password.first.title" : "password.title"),
    onClose: () => {
      open = false;
      // Closing the offer without choosing is choosing to keep it: it is made once.
      if (first && !settled) api.keepPassword().catch(() => {});
    },
    body: ({ close }) =>
      h(
        "form",
        {
          class: "stack",
          novalidate: true,
          onsubmit: async (e) => {
            e.preventDefault();
            const value = next.input.value;
            if (!known && !now.input.value) return fail(t("password.current.missing"), now.input);
            if (value.length < minLength) return fail(t("password.short", { n: minLength }), next.input);
            if (value !== again.input.value) return fail(t("password.mismatch"), again.input);
            error.hidden = true;
            submit.disabled = true;
            clear(submit).append(spinner(), t("password.saving"));
            try {
              await api.changePassword(known || now.input.value, value);
            } catch (err) {
              const status = err instanceof ApiError ? err.status : -1;
              if (status === 401) {
                settled = true;
                close();
                return onUnauthed && onUnauthed();
              }
              if (status === 403) {
                known = ""; // what we remembered (or what was typed) is not the password: ask for it
                nowRow.hidden = false;
                return fail(t("password.wrong"), now.input);
              }
              if (status === 404 || status === 405) return fail(t("password.unsupported"));
              if (status === 400) return fail((err.message && err.message !== "network" && err.message) || t("password.short", { n: minLength }), next.input);
              return fail(t(status === 0 ? "app.unreachable.title" : "common.error"));
            }
            settled = true;
            close();
            toast(t("password.saved"));
          },
        },
        first ? h("p", { class: "muted" }, t("password.first.body")) : null,
        nowRow,
        h(
          "div",
          null,
          h("label", { class: "label", for: "pw-new" }, t("password.new")),
          next.el,
          h("p", { class: "hint", id: "pw-new-hint" }, t("password.hint", { n: minLength })),
        ),
        h("div", null, h("label", { class: "label", for: "pw-again" }, t("password.again")), again.el),
        error,
        h(
          "div",
          { class: "actions split" },
          first
            ? h(
                "button",
                {
                  class: "btn ghost",
                  type: "button",
                  onclick: async () => {
                    settled = true;
                    await api.keepPassword().catch(() => {});
                    close();
                  },
                },
                t("password.keep"),
              )
            : h("button", { class: "btn ghost", type: "button", onclick: close }, t("common.cancel")),
          submit,
        ),
      ),
  });
  (known ? next.input : now.input).focus();
  return dlg;
}
