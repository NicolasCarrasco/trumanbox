// First-run setup: admin password, first boxes, connection details.

import { api, ApiError, NAME_RE } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, icon, spinner, passwordInput, mark, segmented } from "./ui.js";
import { rdpRows, clientTabs } from "./connect.js";
import { autonomyOptions } from "./bay.js";

const PRESETS = ["work", "personal", "qa"];
export function mountWizard(main, { minPassword = 8, onDone, onAlreadySetUp }) {
  let seq = 0;
  const s = {
    step: 1,
    password: "",
    boxes: [preset("work"), preset("qa")],
    busy: false,
    error: "",
    rowErrors: {},
    results: [],
    partial: false,
    advanced: false,
    settingsFailed: false,
  };

  function preset(name) {
    return { id: ++seq, name, purpose: null, preset: name, autonomy: "ask" };
  }

  function purposeOf(row) {
    return row.purpose ?? (row.preset ? t(`preset.${row.preset}`) : "");
  }

  function go(step) {
    s.step = step;
    s.error = "";
    render(true);
  }

  // ----- step 1 -----

  function stepPassword() {
    const pw = passwordInput({
      id: "setup-pw",
      name: "new-password",
      autocomplete: "new-password",
      required: true,
      minLength: minPassword,
      value: s.password,
      "aria-describedby": "setup-pw-hint",
      oninput: (e) => (s.password = e.target.value),
    });
    const form = h(
      "form",
      {
        class: "stack",
        novalidate: true,
        onsubmit: (e) => {
          e.preventDefault();
          if (s.password.length < minPassword) {
            s.error = t("setup.pw.tooShort", { n: minPassword });
            render();
            document.getElementById("setup-pw")?.focus();
            return;
          }
          go(2);
        },
      },
      h("h2", { tabIndex: -1 }, t("setup.pw.title")),
      h("p", { class: "muted" }, t("setup.pw.body")),
      h("label", { class: "label", for: "setup-pw" }, t("setup.pw.label")),
      pw.el,
      s.error
        ? h("p", { class: "field-error", id: "setup-pw-hint", role: "alert" }, s.error)
        : h("p", { class: "hint", id: "setup-pw-hint" }, t("setup.pw.hint", { n: minPassword })),
      h("div", { class: "actions" }, h("button", { class: "btn primary", type: "submit" }, t("common.continue"), icon("arrow-right", 16))),
    );
    return { node: form, focus: pw.input };
  }

  // ----- step 2 -----

  function validate() {
    const errors = {};
    const seen = new Set();
    for (const row of s.boxes) {
      if (!NAME_RE.test(row.name)) errors[row.id] = t("box.name.invalid");
      else if (seen.has(row.name)) errors[row.id] = t("box.name.taken");
      seen.add(row.name);
    }
    s.rowErrors = errors;
    return Object.keys(errors).length === 0;
  }

  async function ensureSecrets(names) {
    const load = () => Promise.all(names.map((n) => api.secrets(n)));
    try {
      return await load();
    } catch (err) {
      if (!(err instanceof ApiError) || err.status !== 401) throw err;
      await api.login(s.password); // setup did not open a session: open it now
      return load();
    }
  }

  async function submit() {
    if (s.busy) return;
    if (!s.boxes.length) {
      s.error = t("setup.boxes.none");
      return render();
    }
    if (!validate()) return render();
    s.busy = true;
    s.error = "";
    render();
    const boxes = s.boxes.map((row) => ({ name: row.name, purpose: purposeOf(row).trim() }));
    let results;
    try {
      results = await api.setup(s.password, boxes);
    } catch (err) {
      s.busy = false;
      if (err instanceof ApiError && err.status === 409) {
        onAlreadySetUp();
        return;
      }
      s.error = (err instanceof ApiError && err.message !== "network" && err.message) || t("common.error");
      return render();
    }
    try {
      s.results = results.length === boxes.length ? results : await ensureSecrets(boxes.map((x) => x.name));
    } catch {
      s.results = [];
      s.partial = true;
    }
    // Boxes are born asking first; the ones set to "full" in Advanced get it as a setting of their own.
    const full = s.boxes.filter((row) => row.autonomy === "full");
    const patched = await Promise.allSettled(full.map((row) => api.updateBox(row.name, { autonomy: "full" })));
    s.settingsFailed = patched.some((p) => p.status === "rejected");
    // One MCP server reaches every box: its commands are shown once, above the boxes.
    s.agent = await api.agent().catch(() => null);
    s.password = "";
    s.busy = false;
    go(3);
  }

  function boxRow(row) {
    const error = s.rowErrors[row.id];
    const nameId = `box-name-${row.id}`;
    const purposeId = `box-purpose-${row.id}`;
    return h(
      "li",
      { class: "box-row" },
      h(
        "div",
        { class: "box-row-name" },
        h("label", { class: "label", for: nameId }, t("box.name")),
        h("input", {
          id: nameId,
          class: `input mono${error ? " invalid" : ""}`,
          value: row.name,
          maxLength: 24,
          spellcheck: false,
          autocapitalize: "off",
          autocomplete: "off",
          "aria-invalid": error ? "true" : undefined,
          "aria-describedby": error ? `${nameId}-err` : undefined,
          oninput: (e) => {
            row.name = e.target.value.toLowerCase();
            if (e.target.value !== row.name) e.target.value = row.name;
            const label = main.querySelector(`[data-auto-name="${row.id}"]`);
            if (label) label.textContent = row.name || t("setup.boxes.custom");
            paintSubmit();
          },
        }),
      ),
      h(
        "div",
        { class: "box-row-purpose" },
        h("label", { class: "label", for: purposeId }, t("box.purpose")),
        h("input", {
          id: purposeId,
          class: "input",
          value: purposeOf(row),
          maxLength: 80,
          placeholder: t("box.purpose.placeholder"),
          autocomplete: "off",
          oninput: (e) => (row.purpose = e.target.value),
        }),
      ),
      h(
        "button",
        {
          class: "btn ghost icon-only box-row-remove",
          type: "button",
          "aria-label": `${t("common.remove")}: ${row.name || t("setup.boxes.custom")}`,
          title: t("common.remove"),
          onclick: () => {
            s.boxes = s.boxes.filter((r) => r !== row);
            render();
          },
        },
        icon("x", 16),
      ),
      error ? h("p", { class: "field-error", id: `${nameId}-err`, role: "alert" }, error) : null,
    );
  }

  /** Optional: how much each box's agent does on its own. Closed by default; "ask" unless changed. */
  function advanced() {
    return h(
      "details",
      { class: "advanced", open: s.advanced, ontoggle: (e) => (s.advanced = e.target.open) },
      h("summary", null, t("common.advanced")),
      h(
        "div",
        { class: "advanced-body" },
        h("p", { class: "muted small" }, h("b", null, t("autonomy.ask")), `: ${t("autonomy.ask.hint")}. `, h("b", null, t("autonomy.full")), `: ${t("autonomy.full.hint")}.`),
        h(
          "div",
          { class: "auto-rows" },
          s.boxes.map((row) =>
            h(
              "div",
              { class: "auto-row" },
              h("span", { class: "mono", dataset: { autoName: String(row.id) } }, row.name || t("setup.boxes.custom")),
              segmented({
                legend: `${t("settings.autonomy")}: ${row.name || t("setup.boxes.custom")}`,
                name: `autonomy-${row.id}`,
                value: row.autonomy,
                options: autonomyOptions(),
                compact: true,
                onChange: (value) => (row.autonomy = value),
              }).el,
            ),
          ),
        ),
      ),
    );
  }

  let submitBtn = null;
  function paintSubmit() {
    if (!submitBtn) return;
    clear(submitBtn);
    if (s.busy) submitBtn.append(spinner(), t("setup.boxes.creating"));
    else submitBtn.append(t("setup.boxes.create", { n: s.boxes.length }), icon("arrow-right", 16));
    submitBtn.disabled = s.busy || s.boxes.length === 0;
  }

  function stepBoxes() {
    const used = new Set(s.boxes.map((r) => r.preset).filter(Boolean));
    const chips = PRESETS.map((name) => {
      const on = used.has(name);
      return h(
        "button",
        {
          class: `chip${on ? " on" : ""}`,
          type: "button",
          "aria-pressed": String(on),
          disabled: s.busy,
          onclick: () => {
            if (on) s.boxes = s.boxes.filter((r) => r.preset !== name);
            else s.boxes.push(preset(name));
            render();
          },
        },
        icon(on ? "check" : "plus", 14),
        h("span", { class: "mono" }, name),
      );
    });
    const custom = h(
      "button",
      {
        class: "chip dashed",
        type: "button",
        disabled: s.busy,
        onclick: () => {
          const row = { id: ++seq, name: "", purpose: "", preset: null, autonomy: "ask" };
          s.boxes.push(row);
          render();
          document.getElementById(`box-name-${row.id}`)?.focus();
        },
      },
      icon("plus", 14),
      t("setup.boxes.custom"),
    );
    submitBtn = h("button", { class: "btn primary", type: "submit" });
    paintSubmit();
    const form = h(
      "form",
      {
        class: "stack",
        novalidate: true,
        onsubmit: (e) => {
          e.preventDefault();
          submit();
        },
      },
      h("h2", { tabIndex: -1 }, t("setup.boxes.title")),
      h("p", { class: "muted" }, t("setup.boxes.body")),
      h("div", { class: "chips", role: "group", "aria-label": t("setup.boxes.presets") }, chips, custom),
      s.boxes.length ? h("ul", { class: "box-rows" }, s.boxes.map(boxRow)) : null,
      s.boxes.length ? advanced() : null,
      s.error ? h("p", { class: "notice error", role: "alert" }, icon("alert", 16), s.error) : null,
      h(
        "div",
        { class: "actions split" },
        h("button", { class: "btn ghost", type: "button", disabled: s.busy, onclick: () => go(1) }, icon("arrow-left", 16), t("common.back")),
        submitBtn,
      ),
    );
    if (s.busy) form.setAttribute("aria-busy", "true");
    return { node: form };
  }

  // ----- step 3 -----

  function stepReady() {
    const node = h(
      "div",
      { class: "stack" },
      h("h2", { tabIndex: -1 }, h("span", { class: "ready-check" }, icon("check", 18)), t("setup.ready.title")),
      h("p", { class: "muted" }, t(s.partial ? "setup.ready.partial" : "setup.ready.body")),
      s.settingsFailed ? h("p", { class: "notice error", role: "alert" }, icon("alert", 16), t("setup.ready.settingsFailed")) : null,
      s.agent
        ? h(
            "section",
            { class: "ready-box" },
            h("header", null, h("h3", null, t("connect.mcp"))),
            h("p", { class: "muted small" }, t("agent.body")),
            clientTabs(s.agent.commands, s.agent.agentToken),
          )
        : null,
      s.results.map((sec, i) =>
        h(
          "section",
          { class: "ready-box" },
          h(
            "header",
            null,
            h("h3", { class: "mono" }, h("span", { class: "ready-no" }, String(i + 1).padStart(2, "0")), sec.name),
            h("a", { class: "btn small", href: api.viewerPath(sec.name) }, icon("open", 14), t("card.viewer")),
          ),
          h("p", { class: "ready-sub" }, t("connect.rdp")),
          rdpRows(sec),
        ),
      ),
      h(
        "div",
        { class: "actions" },
        h("button", { class: "btn primary", type: "button", onclick: onDone }, t("setup.ready.go"), icon("arrow-right", 16)),
      ),
    );
    return { node };
  }

  // ----- frame -----

  function stepper() {
    const labels = ["setup.steps.password", "setup.steps.boxes", "setup.steps.ready"];
    return h(
      "ol",
      { class: "stepper", "aria-label": t("setup.step", { n: s.step }) },
      labels.map((key, i) => {
        const n = i + 1;
        const cls = n < s.step ? "done" : n === s.step ? "current" : "";
        return h(
          "li",
          { class: cls, "aria-current": n === s.step ? "step" : undefined },
          h("span", { class: "stepper-n" }, n < s.step ? icon("check", 12) : String(n)),
          h("span", null, t(key)),
        );
      }),
    );
  }

  function render(moveFocus = false) {
    const step = s.step === 1 ? stepPassword() : s.step === 2 ? stepBoxes() : stepReady();
    clear(main).append(
      h(
        "div",
        { class: `wizard step-${s.step}` },
        h(
          "div",
          { class: "wizard-hero" },
          mark(64),
          h("p", { class: "eyebrow" }, t("setup.kicker")),
          h("h1", null, t("app.tagline")),
        ),
        stepper(),
        h("div", { class: "card wizard-card" }, step.node),
      ),
    );
    if (moveFocus) (step.focus || step.node.querySelector("h2"))?.focus();
  }

  render();
  document.getElementById("setup-pw")?.focus();
  return { rerender: () => render(), destroy() {} };
}
