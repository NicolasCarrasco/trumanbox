// The bay: every box as a small live computer.

import { api, ApiError, NAME_RE, isWorking, profileLabel } from "./api.js";
import { t } from "./i18n.js";
import { h, append, clear, icon, spinner, toast, openDialog, field, ago, mascot, formatMemory, segmented } from "./ui.js";

/** A small (?) that opens one paragraph saying what a request on the card means. Tap or click, no hover. */
function askHelp(key) {
  return h("details", { class: "ask-help" }, h("summary", { "aria-label": t("card.whatIsThis"), title: t("card.whatIsThis") }, "?"), h("p", null, t(key)));
}
import { openConnectSheet, clientTabs } from "./connect.js";
import { openVaultDialog, openUnlockDialog, openEventsDialog, alertText } from "./vault.js";
import { starNudge } from "./feedback.js";
import { sessionStrip } from "./sessionshots.js";

const STATE_EVERY_MS = 3000;
const SHOT_EVERY_MS = 2000;
const SHOT_MIN = 240;
const SHOT_MAX = 1600;
const SWAP_MS = 300;
const PRESETS = ["work", "personal", "qa"];
const ALERT_FRESH_MS = 30 * 60 * 1000; // a sensitive action stays on the card this long

export function autonomyOptions() {
  return [
    { value: "ask", label: t("autonomy.ask"), hint: t("autonomy.ask.hint") },
    { value: "full", label: t("autonomy.full"), hint: t("autonomy.full.hint") },
  ];
}

export function paceOptions() {
  return [
    { value: "natural", label: t("pace.natural"), hint: t("pace.natural.hint") },
    { value: "fast", label: t("pace.fast"), hint: t("pace.fast.hint") },
  ];
}

export function qualityOptions() {
  return [
    { value: "low", label: t("quality.low"), hint: t("quality.low.hint") },
    { value: "normal", label: t("quality.normal"), hint: t("quality.normal.hint") },
    { value: "high", label: t("quality.high"), hint: t("quality.high.hint") },
  ];
}

/** Site notes as the settings form edits them: one "site: note" per line. */
function siteNotesText(notes) {
  return Object.entries(notes || {}).map(([site, text]) => `${site}: ${String(text).split("\n").join(" ")}`).join("\n");
}

function parseSiteNotes(text) {
  const out = {};
  for (const line of text.split("\n")) {
    const at = line.indexOf(":");
    if (!line.trim()) continue;
    if (at < 1) throw new Error(t("settings.siteNotes.invalid", { line: line.trim() }));
    out[line.slice(0, at).trim()] = line.slice(at + 1).trim();
  }
  return out;
}

function tokensShort(n) {
  return n >= 1000000 ? `${(n / 1000000).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n);
}

export function mountBay(main, { state: firstState, onUnauthed }) {
  let state = firstState;
  let online = true;
  let destroyed = false;
  let refreshing = false;
  const pending = {}; // box name -> "start" | "stop" | "revive"
  const cards = new Map(); // box name -> card
  const thumbs = new Map(); // box name -> object URL of the last screenshot
  const secretsCache = new Map(); // box name -> secrets, for the agent section
  let agentInfo = null; // GET /api/agent
  let agentLoading = null;
  let guideHidden = false; // dismissed here; the daemon remembers it for the next visit
  let guideKey = null;

  const count = h("p", { class: "eyebrow" });
  const stats = h("ul", { class: "bay-stats" });
  const addBtn = h("button", { class: "btn primary", type: "button", onclick: () => openAddDialog() });
  const wallBtn = h("a", { class: "btn outline", href: "#wall" });
  const activityBtn = h("a", { class: "btn outline", href: "#activity" });
  const settingsBtn = h("a", { class: "btn outline", href: "#settings" });
  const banner = h("div", { class: "notice error banner", role: "alert", hidden: true });
  const vaultNote = h("div", { class: "notice banner vault-lock locked", hidden: true });
  const grid = h("div", { class: "grid" });
  const guide = h("section", { class: "guide card", "aria-labelledby": "guide-title", hidden: true });
  const nudge = starNudge();
  const guideAtStart = Boolean(firstState.onboarding) && !firstState.onboarding.dismissed; // the nudge waits for a visit without it
  const agent = h("section", { class: "agent card", "aria-labelledby": "agent-title" });
  const title = h("h1");
  const root = h(
    "div",
    { class: "bay" },
    h("div", { class: "bay-head" }, h("div", null, count, title, stats), h("div", { class: "bay-actions" }, wallBtn, activityBtn, settingsBtn, addBtn)),
    banner,
    vaultNote,
    guide,
    nudge.el,
    grid,
    agent,
  );

  // ----- box card -----

  function createCard(name) {
    const off = h("div", { class: "screen-off" });
    const live = h("span", { class: "live", hidden: true }, h("i"), "LIVE");
    const badge = h("span", { class: "badge", hidden: true });
    const screen = h("a", { class: "screen", href: api.viewerPath(name) }, off, live, badge);
    const bar = h("header", { class: "card-bar" });
    const info = h("div", { class: "card-info" });
    // every agent of the box, not only the one whose window is on top of the screen
    const strip = sessionStrip({ name, onUnauthed });
    const el = h("article", { class: "box-card" }, bar, screen, strip.el, info);
    const card = { el, name, box: null, key: "", img: null, shotBusy: false, shotFailed: false, badgeKey: "", strip };

    /** Puts an already decoded image on the screen; the previous one stays under it until the fade ends. */
    function setThumb(next, fade) {
      const prev = card.img;
      next.className = `thumb${fade && prev ? " fresh" : ""}`;
      // The monitor takes the shape of the box's screen (within reason), so the picture maps pixel to pixel.
      const ratio = next.naturalWidth / next.naturalHeight;
      if (ratio > 0) screen.style.aspectRatio = String(Math.min(21 / 9, Math.max(4 / 3, ratio)));
      screen.insertBefore(next, off);
      card.img = next;
      if (prev) window.setTimeout(() => prev.remove(), fade ? SWAP_MS : 0);
    }

    if (thumbs.has(name)) {
      const img = new Image();
      img.alt = "";
      img.src = thumbs.get(name);
      setThumb(img, false);
    }

    function clientOf(focus) {
      const session = card.box.sessions.find((sess) => sess.id === focus.session);
      return session ? session.client : focus.who.replace(/\s*\(session [^)]*\)\s*$/, "") || t("card.agent");
    }

    function paintBadge(visible) {
      const box = card.box;
      const focus = box.focus;
      const working = box.sessions.find(isWorking);
      let kind = "";
      let text = "";
      let iconName = "bot";
      if (!visible) kind = "";
      else if (focus && focus.kind === "person") [kind, text, iconName] = ["by-person", t("card.badge.person"), "hand"];
      else if (focus && focus.needsPerson) [kind, text, iconName] = ["need", t("card.badge.need"), "hand"];
      else if (focus) [kind, text] = ["by-agent", t("card.badge.agent", { who: clientOf(focus) })];
      else if (working) [kind, text] = ["by-agent", t("card.badge.working", { who: working.client })];
      const key = `${kind}|${text}`;
      if (key === card.badgeKey) return;
      card.badgeKey = key;
      badge.hidden = !kind;
      if (!kind) return;
      badge.className = `badge ${kind}`;
      clear(badge).append(icon(iconName, 14), h("span", null, text));
    }

    function paintScreen() {
      const box = card.box;
      const on = box.status.display;
      const asleep = box.health === "asleep";
      const showImg = on && !asleep && Boolean(card.img) && !card.shotFailed;
      screen.classList.toggle("is-off", !showImg);
      if (card.img) card.img.alt = showImg ? t("card.thumbAlt", { name }) : "";
      live.hidden = !showImg || !online;
      off.hidden = showImg;
      screen.setAttribute("aria-label", t("card.screenOf", { name }));
      if (!showImg) {
        clear(off);
        off.classList.toggle("over", Boolean(card.img));
        if (pending[name] === "start" || pending[name] === "revive" || box.health === "starting") {
          off.append(spinner());
        } else if (asleep) {
          off.append(
            h("span", { class: "zzz", "aria-hidden": "true" }, h("i", null, "Z"), h("i", null, "z"), h("i", null, "z")),
            h("strong", null, t(box.fresh ? "card.fresh" : "card.asleep")),
            h("span", null, t(box.fresh ? "card.fresh.body" : "card.asleep.body")),
          );
          if (box.freedMb) off.append(h("span", { class: "freed" }, t("card.asleep.freed", { mem: formatMemory(box.freedMb) })));
        } else if (on && !card.shotFailed) {
          off.append(spinner());
        } else if (!on && box.health === "stopped") {
          off.append(icon("power", 26), h("strong", null, t("card.stopped")), h("span", null, t("card.stopped.body")));
        } else {
          off.append(icon("alert", 26), h("strong", null, t("card.noSignal")), h("span", null, t("card.noSignal.body")));
        }
      }
      paintBadge(showImg);
    }

    function statusDot(key, up) {
      return h(
        "li",
        { class: up ? "up" : "down", title: `${t(key)}: ${t(up ? "status.up" : "status.down")}` },
        h("i", { "aria-hidden": "true" }),
        t(key),
        h("span", { class: "sr-only" }, `: ${t(up ? "status.up" : "status.down")}`),
      );
    }

    function act(action, iconName, label, extra = {}) {
      return h(
        "button",
        {
          class: `btn ${extra.cls ?? "ghost icon-only"}`,
          type: "button",
          dataset: { act: action },
          disabled: Boolean(pending[name]),
          "aria-label": extra.text ? undefined : `${label}: ${name}`,
          title: extra.text ? undefined : label,
          onclick: extra.onclick || (() => lifecycle(name, action)),
        },
        icon(iconName, 16),
        extra.text ? label : null,
      );
    }

    function sessionRow(sess) {
      const working = isWorking(sess);
      return h(
        "li",
        { class: working ? "is-working" : "" },
        h("span", { class: "session-dot", "aria-hidden": "true" }),
        h(
          "span",
          { class: "session-main" },
          h("span", { class: "session-client" }, sess.client),
          h(
            "span",
            { class: "session-meta" },
            t("card.windows", { n: sess.windows }),
            " · ",
            h("span", { class: "session-state" }, working ? t("card.working") : sess.lastUsed ? ago(sess.lastUsed) : t("card.idle")),
          ),
        ),
        sess.hasFocus ? h("span", { class: "tag" }, t("card.hasFocus")) : null,
      );
    }

    // A box whose browser holds more than one Chrome profile says which one agents use, and lets the person
    // pick another (that restarts the browser; logins are kept).
    function chromeLine(box) {
      const current = box.chromeProfile ? box.chromeProfile.dir : "";
      const select = h(
        "select",
        {
          class: "input select small chrome-select",
          "aria-label": t("card.chrome.choose"),
          title: t("card.chrome.choose"),
          dataset: { act: "chrome-profile" },
          disabled: Boolean(pending[name]),
          onchange: async (e) => {
            const chosen = box.chromeProfiles.find((p) => p.dir === e.target.value);
            e.target.disabled = true;
            try {
              await api.updateBox(name, { chrome_profile: e.target.value });
              toast(t("card.chrome.changed", { name, who: profileLabel(chosen) }));
            } catch (err) {
              if (err instanceof ApiError && err.status === 401) return onUnauthed();
              toast(err instanceof ApiError && err.message ? err.message : t("card.chrome.failed"), "error");
            }
            refresh();
          },
        },
        box.chromeProfiles.map((p) => h("option", { value: p.dir, selected: p.dir === current }, p.account && p.account !== p.name ? `${p.name} (${p.account})` : p.name)),
      );
      return h(
        "p",
        { class: "small muted chrome-line" },
        h("span", null, t("card.chrome", { n: box.chromeProfiles.length, who: profileLabel(box.chromeProfile) })),
        " ",
        select,
      );
    }

    function paintInfo() {
      const box = card.box;
      const busy = pending[name];
      const focused = el.contains(document.activeElement) ? document.activeElement.dataset.act : null;
      const starting = !busy && box.health === "starting";
      const pillKey = busy ? `status.${busy === "start" ? "starting" : busy === "stop" ? "stopping" : "reviving"}` : `status.${box.health}`;
      const stopped = box.health === "stopped";
      const asleep = box.health === "asleep";
      const needs = !stopped && !asleep && box.focus && box.focus.needsPerson;

      clear(bar).append(
        h("span", { class: "bay-no", title: t("card.bay", { n: box.index }) }, String(box.index).padStart(2, "0")),
        h("h2", null, name),
        h("span", { class: `pill ${busy || starting ? "busy" : box.health}` }, busy || starting ? spinner() : h("i", { "aria-hidden": "true" }), t(pillKey)),
      );

      const sessions = box.sessions.length
        ? h("ul", { class: "sessions", "aria-label": t("card.sessions") }, box.sessions.map(sessionRow))
        : h("p", { class: "sessions-none muted" }, t(asleep ? "card.noSessions.asleep" : "card.noSessions"));

      // Only the box's registered sites warn: a seen site (one agents happened to open) is not a promise.
      const signIns = box.logins.filter((l) => !l.seen && (l.state === "signed_out" || l.state === "expiring"));
      const asks = requestsOf(name);
      const handoffs = (state.handoffs || []).filter((r) => r.box === name);
      const lastAlert = box.alerts[0] && box.alerts[0].at && Date.now() - box.alerts[0].at < ALERT_FRESH_MS ? box.alerts[0] : null;
      append(clear(info), [
        h("p", { class: "purpose" }, box.purpose || t("card.noPurpose")),
        box.tokens && box.tokens.total
          ? h("p", { class: "small muted tokens-line", title: t("card.tokens.title") }, t("card.tokens", { n: tokensShort(box.tokens.total), calls: box.tokens.calls, top: box.tokens.top.slice(0, 2).join(", ") }))
          : null,
        box.chromeProfiles.length > 1 ? chromeLine(box) : null,
        signIns.length
          ? h(
              "p",
              { class: "logins-warn small", title: signIns.map((l) => `${l.site}: ${l.why}`).join("\n") },
              icon("alert", 14),
              t("card.logins", { sites: signIns.map((l) => `${l.site} (${t(`login.${l.state}`)})`).join(", ") }),
            )
          : null,
        lastAlert
          ? h(
              "p",
              { class: "alert-line small", role: "status" },
              icon("alert", 14),
              h("span", null, h("b", null, t("alert.title")), " ", alertText(lastAlert), " · ", ago(lastAlert.at)),
              h("button", { class: "link-btn", type: "button", dataset: { act: "alerts" }, onclick: () => openEventsDialog({ box: name, onUnauthed }) }, t("alert.history")),
            )
          : box.alerts.length
            ? h("p", { class: "small" }, h("button", { class: "link-btn muted", type: "button", dataset: { act: "alerts" }, onclick: () => openEventsDialog({ box: name, onUnauthed }) }, t("alert.history.old")))
            : null,
        handoffs.length
          ? h(
              "div",
              { class: "secret-ask handoff-ask" },
              icon("hand", 16),
              h(
                "div",
                null,
                h("strong", null, t("card.handoff", { text: handoffs[0].text || t(`handoff.kind.${handoffs[0].kind}`) }), " ", askHelp("card.handoff.help")),
                h("a", { class: "btn human small", href: `/h/${handoffs[0].id}`, dataset: { act: "handoff" } }, icon("hand", 14), t("card.handoff.go")),
              ),
            )
          : null,
        asks.length
          ? h(
              "div",
              { class: "secret-ask" },
              icon("key", 16),
              h(
                "div",
                null,
                h("strong", null, t("card.secretAsk", { names: asks.map((r) => r.name).join(", ") }), " ", askHelp("card.secretAsk.help")),
                asks[0].note ? h("p", null, asks[0].note) : null,
                // When and for which site: a request with no context looks like something odd going on.
                h("p", { class: "secret-ask-meta mono" }, [asks[0].created ? ago(asks[0].created * 1000) : "", asks[0].site.replace(/^https?:\/\//, "")].filter(Boolean).join(" · ")),
                h(
                  "div",
                  { class: "secret-ask-actions" },
                  h(
                    "button",
                    { class: "btn human small", type: "button", dataset: { act: "secret-ask" }, onclick: () => openSecrets(name, asks[0]) },
                    icon("key", 14),
                    t("card.secretAsk.go"),
                  ),
                  h(
                    "button",
                    {
                      class: "btn ghost small",
                      type: "button",
                      dataset: { act: "secret-ask-dismiss" },
                      onclick: async () => {
                        try {
                          for (const r of asks) await api.dismissSecretRequest(name, r.name);
                          toast(t("card.secretAsk.dismissed"));
                        } catch (err) {
                          toast(err instanceof ApiError && err.message ? err.message : t("card.secretAsk.dismissFailed"), "error");
                        }
                        refresh();
                      },
                    },
                    t("card.secretAsk.dismiss"),
                  ),
                ),
              ),
            )
          : null,
        needs
          ? h(
              "div",
              { class: "handoff" },
              mascot("mascot-handoff"),
              h(
                "div",
                null,
                h("strong", null, t("card.handoff.title", { who: clientOf(box.focus) })),
                h("p", null, t("card.handoff.body")),
                h("a", { class: "btn human small", href: api.viewerPath(name), dataset: { act: "takeover" } }, icon("hand", 14), t("card.handoff.go")),
              ),
            )
          : null,
        sessions,
        h(
          "div",
          { class: "card-meta" },
          h(
            "ul",
            { class: "dots" },
            statusDot("status.display", box.status.display),
            statusDot("status.browser", box.status.browser),
            statusDot("status.rdp", box.status.rdp),
          ),
          h(
            "span",
            { class: "card-meta-end" },
            box.memoryMb !== null && !stopped ? h("span", { class: "mem", title: t("card.memory") }, formatMemory(box.memoryMb)) : null,
            box.autonomy
              ? h(
                  "button",
                  {
                    class: `auto-chip ${box.autonomy}`,
                    type: "button",
                    dataset: { act: "autonomy" },
                    title: t(`autonomy.${box.autonomy}.hint`),
                    "aria-label": `${t("settings.autonomy")}: ${t(`autonomy.${box.autonomy}`)}. ${t("card.settings")}: ${name}`,
                    onclick: () => openSettings(name),
                  },
                  t(`autonomy.${box.autonomy}.chip`),
                )
              : null,
          ),
        ),
        h(
          "div",
          { class: "card-actions" },
          stopped
            ? act("start", "play", t("card.start"), { cls: "primary", text: true })
            : asleep
              ? act("start", "sun", t("card.wake"), { cls: "primary", text: true })
              : h("a", { class: "btn primary", href: api.viewerPath(name), dataset: { act: "viewer" } }, icon("open", 16), t("card.viewer")),
          h("button", { class: "btn", type: "button", dataset: { act: "connect" }, disabled: Boolean(busy), onclick: () => openConnectSheet(name) }, t("card.connect")),
          h(
            "div",
            { class: "card-actions-end" },
            act("secrets", "key", t("card.secrets"), { onclick: () => openSecrets(name) }),
            act("settings", "settings", t("card.settings"), { onclick: () => openSettings(name) }),
            h("a", { class: "btn ghost icon-only", href: `#activity=${name}`, dataset: { act: "activity" }, "aria-label": `${t("activity.title")}: ${name}`, title: t("activity.title") }, icon("activity", 16)),
            stopped ? null : act("stop", "stop", t("card.stop")),
            stopped || asleep ? null : act("revive", "revive", t("card.revive")),
            act("delete", "trash", t("card.delete"), { cls: "ghost icon-only danger", onclick: () => openDeleteDialog(name) }),
          ),
        ),
      ]);
      if (focused) el.querySelector(`[data-act="${focused}"]`)?.focus();
    }

    card.update = (box, force) => {
      card.box = box;
      if (!box.status.display) card.shotFailed = false;
      const focus = box.focus;
      const live = box.health !== "stopped" && box.health !== "asleep";
      el.classList.toggle("is-stopped", box.health === "stopped");
      el.classList.toggle("is-asleep", box.health === "asleep");
      el.classList.toggle("is-degraded", box.health === "degraded");
      el.classList.toggle("is-person", live && Boolean(focus) && focus.kind === "person");
      el.classList.toggle("needs-person", live && Boolean(focus) && focus.needsPerson);
      el.classList.toggle("is-working", live && box.sessions.some(isWorking));
      paintScreen();
      strip.update(box);
      const key = JSON.stringify([box, requestsOf(name), (state.handoffs || []).filter((r) => r.box === name), pending[name] || "", box.sessions.map(isWorking), Math.floor(Date.now() / 60000)]);
      if (force || key !== card.key) {
        card.key = key;
        paintInfo();
      }
    };

    function shotWidth() {
      // Exactly the pixels the card shows: the daemon resizes once and the browser does not resample again.
      const wanted = Math.round((screen.clientWidth || 400) * (window.devicePixelRatio || 1));
      return Math.min(SHOT_MAX, Math.max(SHOT_MIN, wanted));
    }

    card.shot = async () => {
      strip.tick();
      const box = card.box;
      if (card.shotBusy || !box || !box.status.display || box.health === "asleep") return;
      card.shotBusy = true;
      let url = "";
      try {
        const blob = await api.screenshot(name, shotWidth());
        url = URL.createObjectURL(blob);
        const next = new Image();
        next.alt = "";
        next.decoding = "sync";
        next.src = url;
        await next.decode(); // swap only a picture that is ready to paint: no blank frame
        if (destroyed || cards.get(name) !== card) return URL.revokeObjectURL(url);
        const old = thumbs.get(name);
        thumbs.set(name, url);
        setThumb(next, true);
        if (old) window.setTimeout(() => URL.revokeObjectURL(old), SWAP_MS + 700);
        card.shotFailed = false;
      } catch (err) {
        if (url && thumbs.get(name) !== url) URL.revokeObjectURL(url);
        if (err instanceof ApiError && err.status === 401) return onUnauthed();
        // "No signal" is the box saying its screen is down (4xx). A daemon that does not answer is the
        // banner's business: the last picture stays.
        const daemonDown = err instanceof ApiError && (err.status === 0 || err.status >= 500);
        if (!daemonDown) card.shotFailed = true;
      } finally {
        card.shotBusy = false;
        if (!destroyed && cards.get(name) === card && card.box) paintScreen();
      }
    };

    return card;
  }

  function addCard() {
    return h(
      "button",
      { class: "add-card", type: "button", onclick: () => openAddDialog() },
      h("span", { class: "add-card-plus" }, icon("plus", 22)),
      h("strong", null, t("bay.add")),
      h("span", { class: "muted" }, t("bay.add.body")),
    );
  }

  function emptyState() {
    return h(
      "div",
      { class: "empty" },
      mascot("mascot"),
      h("h2", null, t("bay.empty.title")),
      h("p", null, t("bay.empty.body")),
      h("button", { class: "btn primary", type: "button", onclick: () => openAddDialog() }, icon("plus", 16), t("bay.empty.go")),
    );
  }

  // ----- painting -----

  function stat(cls, n, key) {
    return h("li", { class: cls }, h("b", null, String(n)), t(key));
  }

  function paintStats() {
    const by = (health) => state.boxes.filter((box) => box.health === health).length;
    const asleep = by("asleep");
    const stopped = by("stopped");
    const attention = by("degraded");
    clear(stats);
    if (!state.boxes.length) return;
    stats.append(stat("up", by("running"), "bay.stat.up"));
    if (attention) stats.append(stat("attention", attention, "bay.stat.attention"));
    if (asleep) stats.append(stat("asleep", asleep, "bay.stat.asleep"));
    if (stopped) stats.append(stat("stopped", stopped, "bay.stat.stopped"));
    if (state.memoryMb !== null) stats.append(h("li", { class: "mem" }, h("b", null, formatMemory(state.memoryMb)), t("bay.stat.memory")));
    // The whole container against its limit (or the machine's memory when it has none).
    const total = state.containerMemory;
    if (total) {
      const tight = total.pressurePercent > 0 && total.percent >= total.pressurePercent;
      stats.append(
        h(
          "li",
          { class: `mem total${tight ? " tight" : ""}`, title: t(tight ? "bay.stat.container.tight" : "bay.stat.container.hint", { n: total.pressurePercent }) },
          h("b", null, `${formatMemory(total.usedMb)} / ${formatMemory(total.limitMb)}`),
          t("bay.stat.container"),
        ),
      );
    }
  }

  let gridKey = null;
  function paint(force = false) {
    const names = state.boxes.map((s) => s.name);
    const key = names.join(",");
    if (force || key !== gridKey) {
      gridKey = key;
      for (const name of [...cards.keys()]) {
        if (!names.includes(name)) {
          cards.get(name)?.strip.destroy();
          cards.delete(name);
          delete pending[name];
          const url = thumbs.get(name);
          if (url) URL.revokeObjectURL(url);
          thumbs.delete(name);
          secretsCache.delete(name);
        }
      }
      if (force) {
        for (const card of cards.values()) card.strip.destroy();
        cards.clear();
      }
      for (const name of names) if (!cards.has(name)) cards.set(name, createCard(name));
      clear(grid);
      grid.classList.toggle("is-empty", names.length === 0);
      if (names.length) grid.append(...names.map((n) => cards.get(n).el), addCard());
      else grid.append(emptyState());
      paintAgent();
    }
    for (const box of state.boxes) cards.get(box.name).update(box, force);
    title.textContent = t("bay.title");
    count.textContent = t("bay.count", { n: state.boxes.length });
    paintStats();
    paintGuide(force);
    addBtn.hidden = names.length === 0; // the empty state has the one action
    clear(addBtn).append(icon("plus", 16), t("bay.add"));
    wallBtn.hidden = names.length < 2; // one box is watched in its viewer
    wallBtn.title = t("wall.hint");
    clear(wallBtn).append(icon("monitor", 16), t("wall.title"));
    clear(activityBtn).append(icon("activity", 16), t("activity.title"));
    activityBtn.title = t("activity.hint");
    clear(settingsBtn).append(icon("settings", 16), t("conf.title"));
    settingsBtn.title = t("conf.hint");
    const locked = Boolean(state.vault && state.vault.passphrase && state.vault.locked);
    if (locked !== !vaultNote.hidden || force) {
      vaultNote.hidden = !locked;
      clear(vaultNote);
      if (locked) {
        vaultNote.append(
          icon("key", 16),
          h("span", null, t("bay.vaultLocked")),
          h("button", { class: "btn human small", type: "button", onclick: () => openUnlock() }, t("vault.unlock.go")),
        );
      }
    }
    banner.hidden = online;
    if (!online) clear(banner).append(icon("alert", 16), t("app.unreachable.banner"));
    grid.classList.toggle("stale", !online);
  }

  // ----- "Connect your agent" -----

  /** GET /api/agent, once: the single server's commands. Resolves to null when it cannot be read. */
  function loadAgent() {
    if (agentInfo) return Promise.resolve(agentInfo);
    if (!agentLoading) {
      agentLoading = api.agent().then(
        (info) => {
          agentInfo = info;
          return info;
        },
        (err) => {
          agentLoading = null;
          if (err instanceof ApiError && err.status === 401) onUnauthed();
          return null;
        },
      );
    }
    return agentLoading;
  }

  function loadingLine() {
    return h("p", { class: "conn-loading", role: "status" }, spinner(), t("connect.loading"));
  }

  function failedLine() {
    return h("p", { class: "notice error", role: "alert" }, icon("alert", 16), t("connect.failed"));
  }

  function paintAgent() {
    const names = state.boxes.map((s) => s.name);
    const body = h("div", { class: "agent-body" });
    append(clear(agent), [
      h(
        "div",
        { class: "agent-head" },
        h("div", null, h("p", { class: "eyebrow" }, "MCP"), h("h2", { id: "agent-title" }, t("agent.title")), h("p", { class: "muted" }, t("agent.body"))),
      ),
      body,
    ]);

    async function fill() {
      if (!agentInfo) clear(body).append(loadingLine());
      const info = await loadAgent();
      if (!body.isConnected) return;
      if (!info) return void clear(body).append(failedLine());
      append(clear(body), [
        h(
          "div",
          { class: "agent-side" },
          field(t("agent.token"), info.agentToken, { secret: true }),
          info.mcpUrl ? field(t("connect.mcp.url"), info.mcpUrl) : null,
          h("p", { class: "muted small" }, t(names.length ? "agent.note" : "agent.none")),
        ),
        clientTabs(info.commands, info.agentToken),
      ]);
    }

    fill();
  }

  // ----- first steps -----

  /** The checklist a new installation shows until its three steps are done or it is dismissed. */
  function paintGuide(force) {
    const on = state.onboarding;
    const show = Boolean(on) && !on.dismissed && !guideHidden;
    guide.hidden = !show;
    // Once the three steps are done, and on a later visit than the checklist: never next to it.
    nudge.paint(Boolean(on) && on.viewer && on.agent && on.task && !show && !guideAtStart);
    if (!show) {
      guideKey = null;
      return void clear(guide);
    }
    const first = state.boxes[0] ? state.boxes[0].name : "";
    const key = JSON.stringify([on, first, Boolean(agentInfo)]);
    if (!force && key === guideKey) return; // repaint only on a change: a copy button keeps its focus
    guideKey = key;
    if (!on.agent && !agentInfo) loadAgent().then((info) => info && !destroyed && paintGuide(false));

    const done = on.viewer && on.agent && on.task;
    const prompt = t("guide.task.prompt", { name: first || "work" });

    function step(n, ticked, titleKey, ...rest) {
      return h(
        "li",
        { class: `guide-step${ticked ? " done" : ""}` },
        h("span", { class: "guide-mark", "aria-hidden": "true" }, ticked ? icon("check", 15) : String(n)),
        h(
          "div",
          { class: "guide-main" },
          h("strong", null, t(titleKey), h("span", { class: "sr-only" }, `: ${t(ticked ? "guide.state.done" : "guide.state.todo")}`)),
          ticked ? null : rest,
        ),
      );
    }

    const command = agentInfo ? agentInfo.commands.claude : "";
    append(clear(guide), [
      h(
        "header",
        { class: "guide-head" },
        h(
          "div",
          null,
          h("p", { class: "eyebrow" }, t("guide.eyebrow")),
          h("h2", { id: "guide-title" }, t(done ? "guide.done.title" : "guide.title")),
          h("p", { class: "muted" }, t(done ? "guide.done.body" : "guide.body")),
        ),
        h(
          "button",
          {
            class: "btn ghost icon-only",
            type: "button",
            "aria-label": t("guide.dismiss"),
            title: t("guide.dismiss"),
            onclick: () => {
              guideHidden = true;
              paintGuide(true);
              api.dismissOnboarding().catch((err) => {
                if (err instanceof ApiError && err.status === 401) onUnauthed();
              });
            },
          },
          icon("x", 16),
        ),
      ),
      h(
        "ol",
        { class: "guide-steps" },
        step(
          1,
          on.viewer,
          "guide.viewer.title",
          h("p", { class: "muted small" }, t("guide.viewer.body")),
          first
            ? h("a", { class: "btn human small", href: api.viewerPath(first) }, icon("open", 14), t("guide.viewer.go", { name: first }))
            : h("button", { class: "btn primary small", type: "button", onclick: () => openAddDialog() }, icon("plus", 14), t("bay.add")),
        ),
        step(
          2,
          on.agent,
          "guide.agent.title",
          h("p", { class: "muted small" }, t("guide.agent.body")),
          command ? field(t("client.claude"), command, { block: true, shell: true, mask: agentInfo.agentToken, showLabel: false }) : null,
          h("p", { class: "muted small" }, t("guide.agent.after")),
        ),
        step(
          3,
          on.task,
          "guide.task.title",
          h("p", { class: "muted small" }, t("guide.task.body")),
          field(t("guide.task.label"), prompt, { block: true, showLabel: false }),
        ),
      ),
    ]);
  }

  // ----- box secrets -----

  /** What agents asked the person to store in this box (box_request_secret). */
  function requestsOf(name) {
    return (state.secretRequests || []).filter((r) => r.box === name);
  }

  /** The box's secrets; with prefill ({name, site}) the form starts filled in, as an agent's link asks. */
  function openSecrets(name, prefill = null) {
    if (!state.boxes.some((b) => b.name === name)) return toast(t("vault.noBox", { box: name }), "error");
    return openVaultDialog({ box: name, prefill, onUnauthed, onChange: refresh });
  }

  function openUnlock() {
    return openUnlockDialog({ status: state.vault, onUnauthed, onUnlocked: refresh });
  }

  // ----- actions -----

  async function refresh() {
    if (refreshing || destroyed) return;
    refreshing = true;
    try {
      state = await api.state();
      online = true;
      noticeHandoffs(state.handoffs || []);
    } catch (err) {
      if (err instanceof ApiError && (err.status === 401 || err.status === 403)) return onUnauthed();
      online = false;
    } finally {
      refreshing = false;
    }
    if (!destroyed) paint();
  }

  // A new request from an agent (box_view {ask}): a short vibration and a blinking tab title, so the person
  // notices it with the panel open in another tab or on a phone in a pocket.
  let seenHandoffs = null;
  let blink = 0;
  const baseTitle = document.title;
  function noticeHandoffs(list) {
    const ids = new Set(list.map((r) => r.id));
    const fresh = seenHandoffs === null ? [] : list.filter((r) => !seenHandoffs.has(r.id));
    seenHandoffs = ids;
    window.clearInterval(blink);
    blink = 0;
    document.title = baseTitle;
    if (!list.length) return;
    if (fresh.length && navigator.vibrate) navigator.vibrate([60, 60, 60]);
    let on = false;
    blink = window.setInterval(() => {
      on = !on;
      document.title = on ? `● ${t("panel.handoff.title")}` : baseTitle;
    }, 1200);
  }

  function shots() {
    if (!online) return;
    for (const card of cards.values()) card.shot();
  }

  async function lifecycle(name, action) {
    if (pending[name]) return;
    pending[name] = action;
    paint();
    try {
      const result = await api.lifecycle(name, action);
      if (action === "revive") {
        const actions = Array.isArray(result.actions) ? result.actions : Array.isArray(result) ? result : [];
        toast(t(actions.length ? "card.revived" : "card.revived.nothing", { name }));
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed();
      toast(t(`card.failed.${action}`, { name }), "error");
    } finally {
      delete pending[name];
    }
    await refresh();
    if (!destroyed) paint();
    cards.get(name)?.shot();
  }

  function nameField(id, value, error) {
    return h("input", {
      id,
      class: `input mono${error ? " invalid" : ""}`,
      value,
      maxLength: 24,
      required: true,
      spellcheck: false,
      autocapitalize: "off",
      autocomplete: "off",
      "aria-describedby": `${id}-hint`,
      "aria-invalid": error ? "true" : undefined,
    });
  }

  function apiMessage(err) {
    return (err instanceof ApiError && err.message !== "network" && err.status !== 0 && err.message) || t("common.error");
  }

  function openAddDialog() {
    const taken = new Set(state.boxes.map((s) => s.name));
    const name = nameField("add-name", "", false);
    const purpose = h("input", { id: "add-purpose", class: "input", maxLength: 80, autocomplete: "off", placeholder: t("box.purpose.placeholder") });
    const hint = h("p", { class: "hint", id: "add-name-hint" }, t("box.name.hint"));
    const submit = h("button", { class: "btn primary", type: "submit" }, t("add.submit"));
    const autonomy = segmented({ legend: t("settings.autonomy"), name: "add-autonomy", value: "ask", options: autonomyOptions() });
    const free = PRESETS.filter((p) => !taken.has(p));
    let purposeTouched = false;
    purpose.addEventListener("input", () => (purposeTouched = true));
    name.addEventListener("input", () => {
      const lower = name.value.toLowerCase();
      if (lower !== name.value) name.value = lower;
      setError("");
    });

    function setError(message) {
      hint.textContent = message || t("box.name.hint");
      hint.className = message ? "field-error" : "hint";
      if (message) hint.setAttribute("role", "alert");
      else hint.removeAttribute("role");
      name.classList.toggle("invalid", Boolean(message));
      if (message) name.setAttribute("aria-invalid", "true");
      else name.removeAttribute("aria-invalid");
    }

    const dlg = openDialog({
      title: t("add.title"),
      body: ({ close }) =>
        h(
          "form",
          {
            class: "stack",
            novalidate: true,
            onsubmit: async (e) => {
              e.preventDefault();
              const value = name.value.trim();
              if (!NAME_RE.test(value)) {
                setError(t("box.name.invalid"));
                return name.focus();
              }
              if (taken.has(value)) {
                setError(t("box.name.taken"));
                return name.focus();
              }
              submit.disabled = true;
              clear(submit).append(spinner(), t("add.creating"));
              let created = null;
              try {
                created = await api.createBox(value, purpose.value.trim());
              } catch (err) {
                if (err instanceof ApiError && err.status === 401) {
                  close();
                  return onUnauthed();
                }
                submit.disabled = false;
                clear(submit).append(t("add.submit"));
                setError(err instanceof ApiError && err.status === 409 ? t("box.name.taken") : apiMessage(err));
                return name.focus();
              }
              let settingsFailed = false;
              if (autonomy.value !== "ask") {
                // A box is born asking first; anything else is a setting of its own.
                await api.updateBox(value, { autonomy: autonomy.value }).catch(() => (settingsFailed = true));
              }
              close();
              toast(t("add.done", { name: value }));
              if (settingsFailed) toast(t("settings.failed", { name: value }), "error");
              await refresh();
              if (!destroyed && cards.has(value)) openConnectSheet(value, created);
            },
          },
          free.length
            ? h(
                "div",
                { class: "chips", role: "group", "aria-label": t("setup.boxes.presets") },
                free.map((p) =>
                  h(
                    "button",
                    {
                      class: "chip",
                      type: "button",
                      onclick: () => {
                        name.value = p;
                        if (!purposeTouched) purpose.value = t(`preset.${p}`);
                        setError("");
                        purpose.focus();
                      },
                    },
                    p,
                  ),
                ),
              )
            : null,
          h("div", null, h("label", { class: "label", for: "add-name" }, t("box.name")), name, hint),
          h("div", null, h("label", { class: "label", for: "add-purpose" }, t("box.purpose")), purpose),
          h("details", { class: "advanced" }, h("summary", null, t("common.advanced")), h("div", { class: "advanced-body" }, autonomy.el)),
          h(
            "div",
            { class: "actions split" },
            h("button", { class: "btn ghost", type: "button", onclick: close }, t("common.cancel")),
            submit,
          ),
        ),
    });
    name.focus();
    return dlg;
  }

  /** Purpose, autonomy, pace and idle sleep of one box: PATCH /api/boxes/<box>. */
  function openSettings(name) {
    const box = state.boxes.find((b) => b.name === name);
    if (!box) return;
    const purpose = h("input", { id: "set-purpose", class: "input", maxLength: 200, autocomplete: "off", value: box.purpose, placeholder: t("box.purpose.placeholder") });
    const autonomy = segmented({ legend: t("settings.autonomy"), name: "set-autonomy", value: box.autonomy || "ask", options: autonomyOptions() });
    const pace = segmented({ legend: t("settings.pace"), name: "set-pace", value: box.pace || "natural", options: paceOptions() });
    const quality = box.imageQuality ? segmented({ legend: t("settings.quality"), name: "set-quality", value: box.imageQuality, options: qualityOptions() }) : null;
    // An empty field means "the installation's default"; the box's own number shows only when it has one.
    const ownIdle = box.idleSleepMinutes !== null && !box.idleSleepDefault ? String(box.idleSleepMinutes) : "";
    const fallback = state.idleSleepMinutes ?? (box.idleSleepDefault ? box.idleSleepMinutes : null);
    const idle = h("input", {
      id: "set-idle",
      class: "input short mono",
      type: "number",
      inputMode: "numeric",
      min: 0,
      max: 10080,
      step: 1,
      value: ownIdle,
      placeholder: fallback !== null ? String(fallback) : "",
      "aria-describedby": "set-idle-hint",
    });
    const pointer = h("input", { id: "set-pointer", type: "checkbox", checked: box.showPointer });
    const chromeSync = box.chromeSync !== null ? h("input", { id: "set-chrome-sync", type: "checkbox", checked: box.chromeSync }) : null;
    const chromeAccount = box.chromeProfile && box.chromeProfile.account ? box.chromeProfile : null;
    // Box memory (only when the daemon knows it): what agents read to pick this box and to work in it.
    const memoryOn = box.notes !== null && box.sites !== null;
    const notes = h("textarea", { id: "set-notes", class: "input area", rows: 4, maxLength: 2000, spellcheck: true, value: box.notes || "", placeholder: t("settings.notes.placeholder") });
    const sites = h("input", { id: "set-sites", class: "input mono", autocomplete: "off", value: (box.sites || []).join(", "), placeholder: "mail.google.com, github.com" });
    const siteNotesBefore = siteNotesText(box.siteNotes);
    const siteNotes = box.siteNotes ? h("textarea", { id: "set-site-notes", class: "input area mono", rows: 3, spellcheck: false, value: siteNotesBefore, placeholder: t("settings.siteNotes.placeholder") }) : null;
    const error = h("p", { class: "notice error", role: "alert", hidden: true });
    const submit = h("button", { class: "btn primary", type: "submit" }, t("settings.save"));

    function fail(message) {
      clear(error).append(icon("alert", 16), message);
      error.hidden = false;
      submit.disabled = false;
      clear(submit).append(t("settings.save"));
    }

    openDialog({
      title: t("settings.title", { name }),
      variant: "sheet",
      body: ({ close }) =>
        h(
          "form",
          {
            class: "stack",
            novalidate: true,
            onsubmit: async (e) => {
              e.preventDefault();
              const changes = {};
              if (purpose.value.trim() !== box.purpose) changes.purpose = purpose.value.trim();
              if (autonomy.value !== (box.autonomy || "ask")) changes.autonomy = autonomy.value;
              if (pace.value !== (box.pace || "natural")) changes.pace = pace.value;
              if (quality && quality.value !== box.imageQuality) changes.image_quality = quality.value;
              const raw = idle.value.trim();
              if (raw !== ownIdle) {
                const minutes = Number(raw);
                if (raw && (!Number.isInteger(minutes) || minutes < 0)) {
                  fail(t("settings.idle.invalid"));
                  return idle.focus();
                }
                changes.idle_sleep_minutes = raw ? minutes : null;
              }
              if (pointer.checked !== box.showPointer) changes.show_pointer = pointer.checked;
              if (chromeSync && chromeSync.checked !== box.chromeSync) changes.chrome_sync = chromeSync.checked;
              if (memoryOn) {
                if (notes.value.trim() !== (box.notes || "")) changes.notes = notes.value.trim();
                const wanted = sites.value.split(/[\s,]+/).filter(Boolean);
                if (wanted.join(",") !== (box.sites || []).join(",")) changes.sites = wanted;
                if (siteNotes && siteNotes.value.trim() !== siteNotesBefore) {
                  try {
                    changes.site_notes = parseSiteNotes(siteNotes.value);
                  } catch (err) {
                    fail(err.message);
                    return siteNotes.focus();
                  }
                  for (const site of Object.keys(box.siteNotes || {})) if (!(site in changes.site_notes)) changes.site_notes[site] = "";
                }
              }
              if (!Object.keys(changes).length) return close();
              error.hidden = true;
              submit.disabled = true;
              clear(submit).append(spinner(), t("settings.saving"));
              try {
                await api.updateBox(name, changes);
              } catch (err) {
                if (err instanceof ApiError && err.status === 401) {
                  close();
                  return onUnauthed();
                }
                const old = err instanceof ApiError && (err.status === 404 || err.status === 405);
                return fail(old ? t("settings.unsupported") : apiMessage(err));
              }
              close();
              toast(t("settings.saved", { name }));
              refresh();
            },
          },
          h("div", null, h("label", { class: "label", for: "set-purpose" }, t("box.purpose")), purpose, h("p", { class: "hint" }, t("settings.purpose.hint"))),
          autonomy.el,
          pace.el,
          quality ? quality.el : null,
          h(
            "div",
            null,
            h("label", { class: "label", for: "set-idle" }, t("settings.idle")),
            h("div", { class: "input-row" }, idle, h("span", { class: "muted small" }, t("settings.idle.unit"))),
            h("p", { class: "hint", id: "set-idle-hint" }, fallback !== null ? t("settings.idle.hint", { n: fallback }) : t("settings.idle.hint.plain")),
          ),
          h("div", null, h("label", { class: "check", for: "set-pointer" }, pointer, h("span", null, t("settings.pointer"))), h("p", { class: "hint" }, t("settings.pointer.hint"))),
          chromeSync
            ? h(
                "div",
                { class: "chrome-settings" },
                h("p", { class: "label" }, t("settings.chrome")),
                box.chromeProfile ? h("p", { class: "hint" }, t("settings.chrome.uses", { who: box.chromeProfile.name })) : null,
                chromeAccount ? h("p", { class: "hint" }, t(chromeAccount.sync ? "settings.chrome.account.sync" : "settings.chrome.account", { account: chromeAccount.account })) : null,
                h("label", { class: "check", for: "set-chrome-sync" }, chromeSync, h("span", null, t("settings.chrome.sync"))),
                h("p", { class: "hint" }, t("settings.chrome.sync.hint")),
              )
            : null,
          memoryOn ? h("div", null, h("label", { class: "label", for: "set-sites" }, t("settings.sites")), sites, h("p", { class: "hint" }, t("settings.sites.hint"))) : null,
          memoryOn && box.logins.length
            ? h(
                "ul",
                { class: "signin-list small", "aria-label": t("settings.logins") },
                box.logins.map((l) => h("li", { class: `signin-item ${l.state}`, title: l.why }, h("span", { class: "mono" }, l.site), " ", t(`login.${l.state}`), l.expires ? ` (${l.expires})` : "")),
              )
            : null,
          memoryOn && box.seenSites.length ? h("p", { class: "hint" }, t("settings.seen", { sites: box.seenSites.join(", ") })) : null,
          memoryOn ? h("div", null, h("label", { class: "label", for: "set-notes" }, t("settings.notes")), notes, h("p", { class: "hint" }, t("settings.notes.hint"))) : null,
          memoryOn && siteNotes ? h("div", null, h("label", { class: "label", for: "set-site-notes" }, t("settings.siteNotes")), siteNotes, h("p", { class: "hint" }, t("settings.siteNotes.hint"))) : null,
          error,
          h(
            "div",
            { class: "actions split" },
            h("button", { class: "btn ghost", type: "button", onclick: close }, t("common.cancel")),
            submit,
          ),
        ),
    });
  }

  function openDeleteDialog(name) {
    const purge = h("input", { type: "checkbox", id: "delete-purge" });
    const warn = h("p", { class: "field-error", hidden: true }, t("delete.purge.warn"));
    const keep = h("p", { class: "muted small" }, t("delete.keep"));
    purge.addEventListener("change", () => {
      warn.hidden = !purge.checked;
      keep.hidden = purge.checked;
    });
    const submit = h("button", { class: "btn danger-solid", type: "submit" }, icon("trash", 16), t("delete.submit"));
    const reset = h("button", { class: "btn danger", type: "button" }, icon("revive", 16), t("reset.submit"));
    const dlg = openDialog({
      title: t("delete.title", { name }),
      body: ({ close }) =>
        h(
          "form",
          {
            class: "stack",
            onsubmit: async (e) => {
              e.preventDefault();
              submit.disabled = true;
              try {
                await api.deleteBox(name, purge.checked);
                toast(t("delete.done", { name }));
              } catch (err) {
                if (err instanceof ApiError && err.status === 401) {
                  close();
                  return onUnauthed();
                }
                toast(t("card.failed.delete", { name }), "error");
              }
              close();
              refresh();
            },
          },
          h("p", null, t("delete.body")),
          keep,
          h("label", { class: "check", for: "delete-purge" }, purge, h("span", null, t("delete.purge"))),
          warn,
          h(
            "div",
            { class: "actions split" },
            h("button", { class: "btn ghost", type: "button", autofocus: true, onclick: close }, t("common.cancel")),
            submit,
          ),
          h("hr"),
          h("p", { class: "label" }, t("reset.title")),
          h("p", { class: "muted small" }, t("reset.body")),
          h("div", { class: "actions" }, reset),
        ),
    });
    reset.addEventListener("click", async () => {
      // Two steps: the first click asks, the second wipes.
      if (!reset.dataset.armed) {
        reset.dataset.armed = "1";
        reset.replaceChildren(icon("alert", 16), t("reset.confirm", { name }));
        return;
      }
      reset.disabled = true;
      submit.disabled = true;
      pending[name] = "reset";
      try {
        await api.resetBox(name);
        toast(t("reset.done", { name }));
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          dlg.close();
          return onUnauthed();
        }
        toast(t("reset.failed", { name }), "error");
      } finally {
        delete pending[name];
      }
      dlg.close();
      secretsCache.delete(name);
      await refresh();
      cards.get(name)?.shot();
    });
  }

  // ----- lifecycle of the view -----

  const stateTimer = window.setInterval(() => !document.hidden && refresh(), STATE_EVERY_MS);
  const shotTimer = window.setInterval(() => !document.hidden && shots(), SHOT_EVERY_MS);
  const onVisible = () => {
    if (document.hidden) return;
    refresh().then(shots);
  };
  document.addEventListener("visibilitychange", onVisible);

  clear(main).append(root);
  paint(true);
  shots();

  return {
    openSecrets,
    openUnlock,
    rerender() {
      document.querySelectorAll("dialog[open]").forEach((d) => d.close());
      paint(true);
      shots();
    },
    destroy() {
      destroyed = true;
      window.clearInterval(stateTimer);
      window.clearInterval(shotTimer);
      document.removeEventListener("visibilitychange", onVisible);
      document.querySelectorAll("dialog[open]").forEach((d) => d.close());
      for (const url of thumbs.values()) URL.revokeObjectURL(url);
      thumbs.clear();
      for (const card of cards.values()) card.strip.destroy();
      secretsCache.clear();
    },
  };
}
