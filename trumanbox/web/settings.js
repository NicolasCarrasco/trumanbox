// The settings view (#settings): settings.json as a form for the common keys, and as raw JSON for all of them.
// The form is built from the table the daemon sends (trumanbox/settings.py, SPEC), so a new setting shows up
// here without touching this file; its label and help come from i18n ("conf.key.<key>", "conf.desc.<key>")
// or, when those are missing, from the table itself.

import { api, ApiError } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, append, icon, spinner, toast } from "./ui.js";

/** Like Element.append, but null and false children are skipped. */
const put = (el, ...children) => append(el, children);

function label(spec) {
  const key = `conf.key.${spec.key}`;
  const text = t(key);
  return text === key ? spec.key : text;
}

function help(spec) {
  const key = `conf.desc.${spec.key}`;
  const text = t(key);
  return text === key ? spec.description : text;
}

/** An enum value's label: "conf.opt.<key>.<value>" in i18n, else the value itself. */
function choice(spec, value) {
  const key = `conf.opt.${spec.key}.${value}`;
  const text = t(key);
  return text === key ? value : text;
}

function sourceText(item, spec) {
  if (!item) return "";
  if (item.source === "env") return t("conf.source.env", { env: spec.env || "" });
  return t(`conf.source.${item.source}`);
}

export function mountSettings(main, { state, onUnauthed }) {
  let doc = null; // GET /api/settings
  let scope = ""; // "" = every box (top level), else a box name
  let busy = false;
  let destroyed = false;
  let rawText = "";
  let rawProblems = null; // problems of the text in the editor, after Validate
  const edits = new Map(); // key -> value typed in the form, not saved yet

  const root = h("div", { class: "conf" });

  async function load() {
    try {
      doc = await api.settings();
      rawText = doc.text && doc.text.trim() ? doc.text : `{\n  "$schema": "${doc.schema_url}"\n}\n`;
      rawProblems = null;
      edits.clear();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      toast(t("common.error"), "error");
    }
    if (!destroyed) render();
  }

  function current(key) {
    const per = scope ? (doc.boxes[scope] || {})[key] : doc.effective[key];
    return per;
  }

  function control(spec) {
    const item = current(spec.key);
    const value = edits.has(spec.key) ? edits.get(spec.key) : item ? item.value : spec.default;
    const locked = item && item.source === "env";
    const id = `conf-${spec.key.replace(/\W/g, "-")}`;
    const set = (v) => {
      edits.set(spec.key, v);
      paintSave();
    };
    let input;
    if (spec.type === "bool") {
      input = h("input", { id, type: "checkbox", class: "conf-check", checked: value === true, disabled: locked, onchange: (e) => set(e.target.checked) });
    } else if (spec.type === "enum") {
      input = h(
        "select",
        { id, class: "input select", disabled: locked, onchange: (e) => set(e.target.value) },
        spec.choices.map((c) => h("option", { value: c, selected: c === value }, choice(spec, c))),
      );
    } else if (spec.type === "int" || spec.type === "number") {
      input = h("input", {
        id,
        class: "input short",
        type: "number",
        inputMode: "numeric",
        min: spec.minimum ?? undefined,
        max: spec.maximum ?? undefined,
        step: spec.type === "int" ? 1 : "any",
        value: value === null || value === undefined ? "" : String(value),
        placeholder: spec.nullable ? t("conf.unset") : "",
        disabled: locked,
        oninput: (e) => set(e.target.value === "" ? (spec.nullable ? null : spec.default) : Number(e.target.value)),
      });
    } else if (spec.type === "list") {
      input = h("input", {
        id,
        class: "input mono",
        value: Array.isArray(value) ? value.join(", ") : "",
        placeholder: t("conf.list"),
        disabled: locked,
        oninput: (e) => set(e.target.value.split(",").map((x) => x.trim()).filter(Boolean)),
      });
    } else {
      input = h("input", { id, class: "input mono", value: value ?? "", disabled: locked, oninput: (e) => set(e.target.value) });
    }
    const fromFile = item && (item.source === "file" || item.source === "box");
    return h(
      "div",
      { class: "conf-row" },
      h(
        "div",
        { class: "conf-what" },
        h("label", { class: "label", for: id }, label(spec), spec.security ? h("span", { class: "conf-tag" }, t("conf.security")) : null),
        h("p", { class: "muted small" }, help(spec)),
        h(
          "p",
          { class: "conf-source small" },
          sourceText(item, spec),
          spec.applies !== "now" ? h("span", { class: "muted" }, " · ", t(`conf.applies.${spec.applies}`)) : null,
          fromFile && !locked
            ? h("button", { class: "link-btn", type: "button", onclick: () => unset(spec.key) }, t("conf.reset"))
            : null,
        ),
      ),
      h("div", { class: "conf-input" }, input),
    );
  }

  const saveBtn = h("button", { class: "btn primary", type: "button", onclick: saveForm });

  function paintSave() {
    saveBtn.disabled = busy || edits.size === 0;
    clear(saveBtn).append(busy ? spinner() : icon("check", 16), t("conf.save"));
  }

  async function saveForm() {
    if (!edits.size) return;
    busy = true;
    paintSave();
    try {
      doc = await api.setSettings(Object.fromEntries(edits), [], scope || null);
      rawText = doc.text;
      edits.clear();
      toast(t("conf.saved"));
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      toast(err instanceof ApiError && err.message ? err.message : t("common.error"), "error");
    } finally {
      busy = false;
    }
    if (!destroyed) render();
  }

  async function unset(key) {
    try {
      doc = await api.setSettings({}, [key], scope || null);
      rawText = doc.text;
      edits.delete(key);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      toast(t("common.error"), "error");
    }
    if (!destroyed) render();
  }

  async function validateRaw() {
    try {
      const res = await api.validateSettings(rawText);
      rawProblems = res.problems || [];
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      toast(t("common.error"), "error");
    }
    paintRaw();
  }

  async function saveRaw() {
    try {
      doc = await api.saveSettingsText(rawText);
      rawText = doc.text;
      rawProblems = doc.problems;
      edits.clear();
      toast(t("conf.saved"));
      render();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      rawProblems = (err.body && err.body.problems) || [{ level: "error", key: "", message: err.message }];
      paintRaw();
    }
  }

  const rawArea = h("textarea", { class: "input area conf-raw", id: "conf-raw", spellcheck: false, autocomplete: "off", rows: 16, oninput: (e) => {
    rawText = e.target.value;
    rawProblems = null;
    paintRaw();
  } });
  const rawNotes = h("div", { class: "conf-problems", role: "status" });

  function problemList(problems) {
    if (!problems || !problems.length) return null;
    return h(
      "ul",
      { class: "conf-problem-list" },
      problems.map((p) => h("li", { class: p.level === "error" ? "bad" : "warn" }, icon("alert", 14), h("span", null, p.message))),
    );
  }

  function paintRaw() {
    clear(rawNotes);
    if (rawProblems === null) return;
    rawNotes.append(rawProblems.length ? problemList(rawProblems) : h("p", { class: "ok small" }, icon("check", 14), t("conf.raw.ok")));
  }

  function render() {
    if (!doc) {
      put(clear(root), h("div", { class: "center-state", role: "status" }, spinner()));
      return;
    }
    const boxes = Object.keys(doc.boxes || {});
    if (scope && !boxes.includes(scope)) scope = "";
    const specs = doc.spec.filter((s) => s.form && (!scope || s.per_box));
    const head = h(
      "div",
      { class: "wall-head" },
      h("a", { class: "btn ghost small", href: "#" }, icon("arrow-left", 16), h("span", { class: "bar-label" }, t("bay.title"))),
      h("h1", null, t("conf.title")),
    );
    const scopeSel = h(
      "select",
      {
        class: "input select",
        id: "conf-scope",
        onchange: (e) => {
          scope = e.target.value;
          edits.clear();
          render();
        },
      },
      h("option", { value: "", selected: !scope }, t("conf.scope.all")),
      boxes.map((b) => h("option", { value: b, selected: b === scope }, t("conf.scope.box", { name: b }))),
    );
    rawArea.value = rawText;
    paintSave();
    put(clear(root), 
      head,
      h(
        "p",
        { class: "muted" },
        t("conf.intro"),
        " ",
        h("code", null, doc.path),
        " · ",
        h("a", { href: "https://github.com/NicolasCarrasco/trumanbox/blob/main/docs/settings.md", target: "_blank", rel: "noopener" }, t("conf.docs")),
      ),
      doc.problems && doc.problems.length ? h("div", { class: "notice error" }, h("strong", null, t("conf.fileProblems")), problemList(doc.problems)) : null,
      h(
        "section",
        { class: "card conf-form", "aria-labelledby": "conf-form-title" },
        h("div", { class: "conf-form-head" }, h("h2", { id: "conf-form-title" }, t("conf.form")), h("label", { class: "sr-only", for: "conf-scope" }, t("conf.scope")), scopeSel),
        scope ? h("p", { class: "muted small" }, t("conf.scope.boxHint", { name: scope })) : null,
        specs.map(control),
        h("div", { class: "conf-actions" }, saveBtn),
      ),
      h(
        "section",
        { class: "card conf-raw-card", "aria-labelledby": "conf-raw-title" },
        h("h2", { id: "conf-raw-title" }, t("conf.raw")),
        h("p", { class: "muted small" }, t("conf.raw.hint")),
        h("label", { class: "sr-only", for: "conf-raw" }, t("conf.raw")),
        rawArea,
        rawNotes,
        h(
          "div",
          { class: "conf-actions" },
          h("button", { class: "btn", type: "button", onclick: validateRaw }, t("conf.raw.validate")),
          h("button", { class: "btn primary", type: "button", onclick: saveRaw }, icon("check", 16), t("conf.raw.save")),
        ),
      ),
    );
    paintRaw();
  }

  main.replaceChildren(root);
  render();
  load();
  void state;
  return {
    rerender: render,
    destroy() {
      destroyed = true;
    },
  };
}
