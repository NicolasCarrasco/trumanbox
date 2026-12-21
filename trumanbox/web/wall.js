// The wall: every awake box side by side, refreshed about once a second, to watch several agents at once.
// It only reads screenshots: it takes no screen from an agent, wakes nothing and keeps nothing awake.

import { api, ApiError, isWorking } from "./api.js";
import { t } from "./i18n.js";
import { h, clear, icon, spinner } from "./ui.js";
import { sessionStrip } from "./sessionshots.js";

const STATE_EVERY_MS = 3000;
const SHOT_EVERY_MS = 1000;
const SHOT_MAX = 1600;

function readCols() {
  try {
    const saved = Number(window.localStorage.getItem("trumanbox.wall.cols"));
    if ([1, 2, 3].includes(saved)) return saved;
  } catch {
    /* storage blocked */
  }
  return 2;
}

export function mountWall(main, { state: firstState, onUnauthed }) {
  let state = firstState;
  let destroyed = false;
  let cols = readCols();
  const tiles = new Map(); // box name -> {el, link, img, url, busy, pill, badge, strip}

  const title = h("h1");
  const back = h("a", { class: "btn ghost small", href: "#" });
  const colBtns = [1, 2, 3].map((n) => h("button", { class: "btn ghost small wall-cols", type: "button", onclick: () => setCols(n) }, String(n)));
  const fullBtn = h("button", { class: "btn ghost small", type: "button", onclick: toggleFullscreen });
  const grid = h("div", { class: "wall-grid" });
  const idle = h("div", { class: "wall-idle" });
  const empty = h("p", { class: "muted", hidden: true });
  const root = h(
    "div",
    { class: "wall" },
    h("div", { class: "wall-head" }, back, title, h("span", { class: "bar-spacer" }), h("div", { class: "wall-tools", role: "group" }, colBtns), fullBtn),
    empty,
    grid,
    idle,
  );

  function setCols(n) {
    cols = n;
    try {
      window.localStorage.setItem("trumanbox.wall.cols", String(n));
    } catch {
      /* storage blocked */
    }
    paint();
  }

  function toggleFullscreen() {
    if (document.fullscreenElement) document.exitFullscreen();
    else root.requestFullscreen().catch(() => {});
  }

  const awake = (box) => box.status.display && box.health !== "asleep" && box.health !== "stopped";

  function tileFor(box) {
    let tile = tiles.get(box.name);
    if (!tile) {
      tile = { img: h("img", { alt: "" }), pill: h("span"), badge: h("span", { class: "badge by-agent", hidden: true }), url: "", busy: false };
      tile.strip = sessionStrip({ name: box.name, onUnauthed });
      tile.link = h(
        "a",
        { class: "wall-link", href: api.viewerPath(box.name) },
        h("span", { class: "wall-screen" }, tile.img, tile.badge),
        h("span", { class: "wall-info" }, h("b", { class: "mono" }, box.name), tile.pill),
      );
      // every agent of the box under its screen: the screen itself only shows the window on top
      tile.el = h("div", { class: "wall-tile" }, tile.link, tile.strip.el);
      tiles.set(box.name, tile);
    }
    const working = box.sessions.find(isWorking);
    tile.link.title = t("card.screenOf", { name: box.name });
    tile.strip.update(awake(box) ? box : null);
    tile.el.classList.toggle("is-working", awake(box) && Boolean(working));
    tile.pill.className = `pill ${box.health}`;
    clear(tile.pill).append(box.health === "starting" ? spinner() : h("i", { "aria-hidden": "true" }), t(`status.${box.health}`));
    tile.badge.hidden = !awake(box) || !working;
    if (working) clear(tile.badge).append(icon("bot", 14), h("span", null, t("card.badge.working", { who: working.client })));
    return tile;
  }

  function paint() {
    title.textContent = t("wall.title");
    clear(back).append(icon("arrow-left", 16), h("span", { class: "bar-label" }, t("bay.title")));
    back.setAttribute("aria-label", t("bay.title"));
    colBtns.forEach((btn, i) => {
      btn.setAttribute("aria-pressed", String(cols === i + 1));
      btn.setAttribute("aria-label", t("wall.cols", { n: i + 1 }));
      btn.title = t("wall.cols", { n: i + 1 });
    });
    clear(fullBtn).append(icon("fullscreen", 16), h("span", { class: "bar-label" }, t("viewer.fullscreen")));
    fullBtn.setAttribute("aria-label", t("viewer.fullscreen"));
    fullBtn.hidden = !root.requestFullscreen;
    grid.style.setProperty("--cols", String(cols));
    for (const name of [...tiles.keys()]) {
      if (state.boxes.some((b) => b.name === name)) continue;
      if (tiles.get(name).url) URL.revokeObjectURL(tiles.get(name).url);
      tiles.get(name).strip.destroy();
      tiles.delete(name);
    }
    const place = (host, boxes) => {
      const els = boxes.map((b) => tileFor(b).el);
      if (els.length !== host.children.length || els.some((el, i) => host.children[i] !== el)) host.replaceChildren(...els);
    };
    place(grid, state.boxes.filter(awake));
    place(idle, state.boxes.filter((b) => !awake(b)));
    empty.hidden = grid.children.length > 0;
    empty.textContent = t("wall.empty");
  }

  async function shot(box) {
    const tile = tiles.get(box.name);
    if (!tile || tile.busy) return;
    tile.busy = true;
    try {
      const wanted = Math.round((tile.img.clientWidth || 640) * (window.devicePixelRatio || 1));
      const url = URL.createObjectURL(await api.screenshot(box.name, Math.min(SHOT_MAX, Math.max(240, wanted))));
      const old = tile.url;
      tile.url = url;
      tile.img.src = url;
      if (old) window.setTimeout(() => URL.revokeObjectURL(old), 1000);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onUnauthed();
    } finally {
      tile.busy = false;
    }
  }

  const shots = () => {
    if (document.hidden) return;
    for (const box of state.boxes.filter(awake)) {
      shot(box);
      tiles.get(box.name)?.strip.tick();
    }
  };

  async function refresh() {
    if (document.hidden) return;
    try {
      state = await api.state();
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) onUnauthed();
      return;
    }
    if (!destroyed) paint();
  }

  const stateTimer = window.setInterval(refresh, STATE_EVERY_MS);
  const shotTimer = window.setInterval(shots, SHOT_EVERY_MS);
  clear(main).append(root);
  paint();
  shots();

  return {
    rerender: paint,
    destroy() {
      destroyed = true;
      window.clearInterval(stateTimer);
      window.clearInterval(shotTimer);
      for (const tile of tiles.values()) {
        if (tile.url) URL.revokeObjectURL(tile.url);
        tile.strip.destroy();
      }
      tiles.clear();
    },
  };
}
