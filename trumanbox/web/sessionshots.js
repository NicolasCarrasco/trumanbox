// One small picture per agent session of a box, under the box's screen.
//
// A box has one screen, so its big picture only shows the window on top: when two agents share a box, the
// other one works out of sight. These pictures come from Chromium, one per session (the tab it used last),
// so they show every agent even while another window or a person has the screen. They raise nothing.

import { api, ApiError, isWorking } from "./api.js";
import { t } from "./i18n.js";
import { h, append, clear } from "./ui.js";

const EVERY_MS = 4000; // slower than the screen: a Chromium capture costs more than a screen grab
const WIDTH = 320;

/** Sessions worth a picture: those with a window. The strip shows only when there are two or more. */
function shown(box) {
  if (!box || !box.status || !box.status.display || box.health === "asleep" || box.health === "stopped") return [];
  return box.sessions.filter((s) => s.windows > 0);
}

export function sessionStrip({ name, onUnauthed }) {
  const el = h("div", { class: "session-strip", hidden: true });
  const thumbs = new Map(); // session id -> {el, img, caption, url, busy, failed}
  let sessions = [];
  let last = 0;
  let destroyed = false;

  function thumbFor(sess) {
    let th = thumbs.get(sess.id);
    if (!th) {
      th = { img: h("img", { alt: "", decoding: "async" }), caption: h("figcaption"), url: "", busy: false, failed: false };
      th.el = h("figure", { class: "session-thumb" }, h("span", { class: "session-thumb-screen" }, th.img), th.caption);
      thumbs.set(sess.id, th);
    }
    const working = isWorking(sess);
    th.el.classList.toggle("is-working", working);
    th.el.classList.toggle("has-focus", sess.hasFocus);
    th.el.classList.toggle("no-picture", th.failed);
    th.el.title = t("strip.of", { who: sess.client });
    append(clear(th.caption), [
      h("i", { "aria-hidden": "true" }),
      h("span", { class: "session-thumb-who" }, sess.client),
      sess.hasFocus ? h("span", { class: "tag" }, t("card.hasFocus")) : null,
    ]);
    return th;
  }

  function drop(id) {
    const th = thumbs.get(id);
    if (th && th.url) URL.revokeObjectURL(th.url);
    thumbs.delete(id);
  }

  function update(box) {
    const list = shown(box);
    sessions = list.length >= 2 ? list : [];
    const ids = new Set(sessions.map((s) => s.id));
    for (const id of [...thumbs.keys()]) if (!ids.has(id)) drop(id);
    const els = sessions.map((s) => thumbFor(s).el);
    if (els.length !== el.children.length || els.some((x, i) => el.children[i] !== x)) el.replaceChildren(...els);
    el.hidden = sessions.length === 0;
    el.setAttribute("aria-label", t("strip.label"));
  }

  async function shot(sess) {
    const th = thumbs.get(sess.id);
    if (!th || th.busy) return;
    th.busy = true;
    try {
      const blob = await api.sessionShot(name, sess.id, Math.round(WIDTH * Math.min(2, window.devicePixelRatio || 1)));
      if (destroyed || thumbs.get(sess.id) !== th) return;
      const url = URL.createObjectURL(blob);
      const old = th.url;
      th.url = url;
      th.img.src = url;
      th.failed = false;
      if (old) window.setTimeout(() => URL.revokeObjectURL(old), 1000);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return onUnauthed && onUnauthed();
      th.failed = true; // a session between tabs, or a box going to sleep: the next round tries again
    } finally {
      th.busy = false;
      th.el.classList.toggle("no-picture", th.failed);
    }
  }

  /** Call as often as you like: it captures at most every few seconds, and not while the page is hidden. */
  function tick(force = false) {
    if (destroyed || document.hidden || !sessions.length) return;
    const now = Date.now();
    if (!force && now - last < EVERY_MS) return;
    last = now;
    sessions.forEach(shot);
  }

  function destroy() {
    destroyed = true;
    for (const id of [...thumbs.keys()]) drop(id);
  }

  return { el, update, tick, destroy };
}
