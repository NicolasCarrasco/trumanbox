// How to reach TrumanBox: the one MCP server for agents (clientTabs), and for people the web viewer and RDP of a box.
// Used by the setup wizard, the Connect sheet and the "Connect your agent" section.

import { api } from "./api.js";
import { t } from "./i18n.js";
import { h, icon, field, openDialog, spinner, clear, tabs } from "./ui.js";

// Keys of `commands` (GET /api/agent) that are MCP clients, in display order: Claude Code, Codex, and the
// JSON every other client reads. Any other key the daemon sends is shown after these, under its own name.
// `plugin` (the lines that install the Claude Code plugin) is shown inside the Claude Code tab.
const CLIENTS = ["claude", "codex", "mcp_json"];
const SHELL = ["claude", "plugin"];
const DEEPLINK = /^(cursor:\/\/|vscode(-insiders)?:|https:\/\/)\S+$/i;

let lastClient = "";

function known(key) {
  const text = t(key);
  return text === key ? "" : text;
}

/** A translated sentence with a <code> in the place of {cmd}. */
function withCode(key, cmd) {
  const [before, after = ""] = t(key).split("{cmd}");
  return [before, h("code", null, cmd), after];
}

/** `<client>_env` goes with `<client>` (Codex reads the token from the environment): same tab. */
function envOf(commands, key) {
  return commands[`${key}_env`] || "";
}

// Keys that belong to another key's tab: `<client>_env`, and `<client>_headless` (what an unattended run
// of that client needs to call the tools without asking).
const COMPANIONS = ["_env", "_headless"];

function isCompanion(all, key) {
  return COMPANIONS.some((suffix) => key.endsWith(suffix) && all.includes(key.slice(0, -suffix.length)));
}

/** One muted line under a client's snippet, when the daemon sent the piece and the panel has words for it. */
function hintLine(key, cmd) {
  return cmd && known(key) ? h("p", { class: "muted small" }, withCode(key, cmd)) : null;
}

export function clientKeys(commands) {
  const all = Object.keys(commands || {});
  const keys = all.filter((key) => !key.startsWith("rdp_") && key !== "plugin" && !isCompanion(all, key));
  return [...CLIENTS.filter((key) => keys.includes(key)), ...keys.filter((key) => !CLIENTS.includes(key))];
}

function isShell(key, value) {
  if (SHELL.includes(key)) return true;
  return !CLIENTS.includes(key) && !/^\s*[{[]/.test(value);
}

/** One tab per MCP client the daemon knows a command for. Returns null when there is none. */
export function clientTabs(commands, token) {
  const keys = clientKeys(commands);
  if (!keys.length) return null;
  return tabs(
    keys.map((key) => {
      const label = known(`client.${key}`) || key;
      return {
        id: key,
        label,
        render() {
          const value = commands[key];
          const env = envOf(commands, key);
          const link = DEEPLINK.test(value);
          return [
            h("p", { class: "muted small" }, known(`client.${key}.hint`) || t("client.other.hint", { name: label })),
            link
              ? h("a", { class: "btn primary small", href: value, rel: "noreferrer" }, icon("open", 14), t("client.open", { name: label }))
              : null,
            field(label, value, { block: true, shell: !link && isShell(key, value), mask: token, showLabel: false }),
            env ? h("p", { class: "muted small" }, t("client.env.hint")) : null,
            env ? field(t("client.env"), env, { block: true, shell: true, mask: token, showLabel: false }) : null,
            hintLine(`client.${key}.headless`, commands[`${key}_headless`]),
            key === "claude" && commands.plugin ? h("p", { class: "muted small" }, t("client.plugin.hint")) : null,
            key === "claude" && commands.plugin
              ? field(t("client.plugin"), commands.plugin, { block: true, shell: true, showLabel: false })
              : null,
          ];
        },
      };
    }),
    { label: t("connect.clients"), selected: lastClient, onSelect: (id) => (lastClient = id) },
  );
}

/** Address, username and password, one full row each: nothing gets cut off. */
export function rdpRows(sec) {
  return h(
    "div",
    { class: "rows" },
    sec.rdpAddress ? field(t("connect.rdp.address"), sec.rdpAddress) : null,
    sec.rdpUser ? field(t("connect.rdp.user"), sec.rdpUser) : null,
    sec.password ? field(t("connect.rdp.password"), sec.password, { secret: true }) : null,
  );
}

function rdpHowto(sec) {
  const windows = sec.commands.rdp_windows || `mstsc /v:${sec.rdpAddress}`;
  // The daemon's own line, with the password as a placeholder: the real one is in the row above, hidden.
  const fallback = `xfreerdp /v:${sec.rdpAddress} /u:${sec.rdpUser} /p:<password> /cert:tofu`;
  const linux = sec.commands.rdp_freerdp && sec.password
    ? sec.commands.rdp_freerdp.split(`/p:${sec.password}`).join("/p:<password>")
    : fallback;
  return h(
    "ul",
    { class: "howto" },
    h("li", null, h("b", null, "Windows"), h("span", null, withCode("connect.rdp.windows", windows))),
    h("li", null, h("b", null, "macOS"), h("span", null, withCode("connect.rdp.macos", sec.rdpAddress))),
    h("li", null, h("b", null, "Linux"), h("span", null, withCode("connect.rdp.linux", linux))),
  );
}

function group(n, kicker, title, body, human, ...rows) {
  return h(
    "section",
    { class: `conn-group${human ? " human" : ""}` },
    h("p", { class: "conn-n" }, h("b", null, n), kicker),
    h("h3", null, title),
    body ? h("p", { class: "muted small" }, body) : null,
    rows,
  );
}

/** Full connection details for one box (agent, viewer, RDP). */
export function connectionDetails(sec) {
  return h(
    "div",
    { class: "conn" },
    h("p", { class: "muted small conn-note" }, t("connect.mcp.single")),
    group(
      "01",
      t("connect.door.people"),
      t("connect.viewer"),
      t("connect.viewer.body"),
      true,
      h("a", { class: "btn human", href: api.viewerPath(sec.name) }, icon("open", 16), t("card.viewer")),
    ),
    group("02", t("connect.door.people"), t("connect.rdp"), t("connect.rdp.body"), true, rdpRows(sec), rdpHowto(sec)),
    h("p", { class: "muted small conn-note" }, t("connect.secretNote")),
  );
}

/** Side sheet with the connection details of a box. `known` skips the fetch. */
export function openConnectSheet(name, knownSecrets) {
  return openDialog({
    title: t("connect.title", { name }),
    variant: "sheet",
    body: ({ content }) => {
      if (knownSecrets) return connectionDetails(knownSecrets);
      const holder = h("div", { class: "conn-loading", role: "status" }, spinner(), t("connect.loading"));
      api.secrets(name).then(
        (sec) => {
          if (content.isConnected) clear(content).append(connectionDetails(sec));
        },
        () => {
          if (content.isConnected) {
            clear(content).append(h("p", { class: "notice error", role: "alert" }, icon("alert", 16), t("connect.failed")));
          }
        },
      );
      return holder;
    },
  });
}
