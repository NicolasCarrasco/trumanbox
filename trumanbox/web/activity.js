// The activity view (#activity, or #activity=<box>): one row per agent tool call, newest first.
// Rows hold only what trumanbox/activity.py keeps (time, box, agent, tool, site origin, result, duration,
// estimated tokens): never what was typed, read or seen. Refreshed every few seconds while visible.

import { api, ApiError } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, append, icon, spinner, toast, openDialog } from "./ui.js";

/** Like Element.append, but null and false children are skipped. */
const put = (el, ...children) => append(el, children);

const EVERY_MS = 5000;

function fmtTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso || "";
  const sameDay = new Date().toDateString() === d.toDateString();
  return sameDay ? d.toLocaleTimeString() : d.toLocaleString();
}

function fmtBytes(n) {
  if (!n) return "0 KB";
  return n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / 1024 / 1024).toFixed(1)} MB`;
}

export function mountActivity(main, { state, box, onUnauthed }) {
  const f = { box: box || "", agent: "", tool: "", errors: false, limit: 300 };
  let data = null;
  let destroyed = false;
  let timer = 0;
  let loading = false;
  const boxes = state.boxes.map((b) => b.name);

  const root = h("div", { class: "activity" });
  const table = h("div", { class: "activity-table-wrap" });
  const status = h("p", { class: "muted small", role: "status" });
  const filters = h("div", { class: "activity-filters" });

  async function load() {
    if (loading) return;
    loading = true;
    try {
      data = await api.activity(f);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      data = data || { entries: [], agents: [], tools: [] };
    } finally {
      loading = false;
    }
    if (!destroyed) paintData();
  }

  function schedule() {
    window.clearTimeout(timer);
    timer = window.setTimeout(async function tick() {
      if (destroyed) return;
      if (!document.hidden) await load();
      timer = window.setTimeout(tick, EVERY_MS);
    }, EVERY_MS);
  }

  function select(id, labelText, value, options, onChange) {
    return h(
      "div",
      { class: "activity-filter" },
      h("label", { class: "label", for: id }, labelText),
      h(
        "select",
        { id, class: "input select", onchange: (e) => onChange(e.target.value) },
        h("option", { value: "", selected: !value }, t("activity.all")),
        options.map((o) => h("option", { value: o, selected: o === value }, o)),
      ),
    );
  }

  function paintFilters() {
    const agents = data ? data.agents : [];
    const tools = data ? data.tools : [];
    put(clear(filters), 
      select("act-box", t("activity.box"), f.box, boxes, (v) => {
        f.box = v;
        window.history.replaceState(null, "", v ? `#activity=${v}` : "#activity");
        load();
      }),
      select("act-agent", t("activity.agent"), f.agent, f.agent && !agents.includes(f.agent) ? [...agents, f.agent] : agents, (v) => {
        f.agent = v;
        load();
      }),
      select("act-tool", t("activity.tool"), f.tool, f.tool && !tools.includes(f.tool) ? [...tools, f.tool] : tools, (v) => {
        f.tool = v;
        load();
      }),
      h(
        "label",
        { class: "activity-errors" },
        h("input", {
          type: "checkbox",
          checked: f.errors,
          onchange: (e) => {
            f.errors = e.target.checked;
            load();
          },
        }),
        t("activity.errors"),
      ),
    );
  }

  function paintData() {
    paintFilters();
    const rows = data ? data.entries : [];
    put(clear(status), 
      t("activity.status", { n: rows.length, size: fmtBytes(data && data.size_bytes), max: `${data ? data.max_mb : "?"} MB`, days: data ? data.max_days : "?" }),
      data && data.enabled === false ? h("strong", null, " · ", t("activity.off")) : null,
    );
    if (!rows.length) {
      put(clear(table), h("p", { class: "muted activity-empty" }, t("activity.empty")));
      return;
    }
    put(clear(table), 
      h(
        "table",
        { class: "activity-table" },
        h(
          "thead",
          null,
          h(
            "tr",
            null,
            ["time", "box", "agent", "tool", "site", "result", "ms", "tokens"].map((c) => h("th", { scope: "col" }, t(`activity.col.${c}`))),
          ),
        ),
        h(
          "tbody",
          null,
          rows.map((r) => {
            const extra = ["role", "secret", "files", "action", "pace"].filter((k) => r[k] !== undefined).map((k) => `${k}: ${r[k]}`).join(" · ");
            return h(
              "tr",
              { class: r.result === "error" ? "is-error" : "" },
              h("td", { class: "mono", title: r.time }, fmtTime(r.time)),
              h("td", { class: "mono" }, r.box || "–"),
              h("td", { title: r.session ? `session ${r.session}` : "" }, r.client || ""),
              h("td", { class: "mono" }, r.tool, extra ? h("span", { class: "muted small activity-extra" }, extra) : null),
              h("td", { class: "mono" }, r.origin || "–"),
              h("td", null, r.result === "error" ? h("span", { class: "pill bad-pill" }, r.code || "error") : h("span", { class: "muted" }, "ok")),
              h("td", { class: "mono num" }, String(r.ms ?? "")),
              h("td", { class: "mono num" }, r.tokens ? `~${r.tokens}` : ""),
            );
          }),
        ),
      ),
    );
  }

  function confirmClear() {
    openDialog({
      title: f.box ? t("activity.clear.box", { name: f.box }) : t("activity.clear.all"),
      body: ({ close }) =>
        h(
          "div",
          { class: "stack" },
          h("p", null, t("activity.clear.body")),
          h(
            "div",
            { class: "conf-actions" },
            h("button", { class: "btn", type: "button", onclick: close }, t("common.cancel")),
            h(
              "button",
              {
                class: "btn danger-solid",
                type: "button",
                onclick: async () => {
                  try {
                    await api.clearActivity(f.box);
                    toast(t("activity.cleared"));
                  } catch (err) {
                    if (err instanceof ApiError && err.status === 401) return onUnauthed();
                    toast(t("common.error"), "error");
                  }
                  close();
                  load();
                },
              },
              icon("trash", 16),
              t("activity.clear"),
            ),
          ),
        ),
    });
  }

  function render() {
    const download = h("a", { class: "btn outline small", href: api.activityDownloadPath(f), download: "" }, icon("download", 16), t("activity.download"));
    download.addEventListener("click", () => (download.href = api.activityDownloadPath(f)));
    put(clear(root), 
      h(
        "div",
        { class: "wall-head" },
        h("a", { class: "btn ghost small", href: "#" }, icon("arrow-left", 16), h("span", { class: "bar-label" }, t("bay.title"))),
        h("h1", null, t("activity.title")),
        h("span", { class: "bar-spacer" }),
        h("button", { class: "btn ghost small", type: "button", onclick: load }, icon("revive", 16), t("activity.refresh")),
        download,
        h("button", { class: "btn ghost small danger", type: "button", onclick: confirmClear }, icon("trash", 16), t("activity.clear")),
      ),
      h("p", { class: "muted" }, t("activity.intro")),
      filters,
      status,
      table,
    );
    if (data) paintData();
    else put(clear(table), h("div", { class: "center-state", role: "status" }, spinner()));
  }

  main.replaceChildren(root);
  render();
  load();
  schedule();
  return {
    rerender: render,
    destroy() {
      destroyed = true;
      window.clearTimeout(timer);
    },
  };
}
