// Feedback: a "Star" link and a small menu in the top bar, and one dismissible nudge in the bay.
// Only links that open GitHub in a new tab. Nothing is sent from here or from the daemon.

import { t, getLang, onLangChange } from "./i18n.js";
import { h, clear, icon } from "./ui.js";

const REPO = "https://github.com/NicolasCarrasco/trumanbox";
const NUDGE_KEY = "trumanbox.nudge.star"; // "dismissed" once the person closes it or follows it

/** Issue form with the version filled in (the field id is "version" in .github/ISSUE_TEMPLATE/bug_report.yml). */
export function bugUrl(version) {
  const q = new URLSearchParams({ template: "bug_report.yml" });
  if (version) q.set("version", `trumanbox ${version}`);
  return `${REPO}/issues/new?${q}`;
}

export const LINKS = {
  ideas: `${REPO}/discussions/new?category=ideas`,
  story: `${REPO}/discussions/new?category=show-and-tell`,
  star: REPO,
  releases: `${REPO}/releases`,
};

function outLink(href, cls, ...children) {
  return h("a", { class: cls, href, target: "_blank", rel: "noopener noreferrer" }, ...children);
}

/** The "Feedback" button and its menu. getVersion() is read when the menu opens. */
export function feedbackMenu(getVersion) {
  const button = h("button", {
    class: "btn outline small",
    type: "button",
    "aria-haspopup": "menu",
    "aria-expanded": "false",
    "aria-controls": "feedback-menu",
  });
  const menu = h("div", { class: "fb-menu", id: "feedback-menu", role: "menu", hidden: true });
  const root = h("div", { class: "fb" }, button, menu);

  function items() {
    return [...menu.querySelectorAll('[role="menuitem"]')].filter((el) => el.getClientRects().length > 0); // shown ones
  }

  function item(href, iconName, titleKey, hintKey) {
    const a = outLink(
      href,
      "fb-item",
      icon(iconName, 16),
      h("span", { class: "fb-text" }, h("span", { class: "fb-title" }, t(titleKey)), h("span", { class: "fb-hint" }, t(hintKey))),
    );
    a.setAttribute("role", "menuitem");
    a.tabIndex = -1;
    a.addEventListener("click", () => close(false));
    return a;
  }

  function narrow(el) {
    el.classList.add("fb-narrow");
    return el;
  }

  function fill() {
    clear(menu).append(
      item(bugUrl(getVersion()), "alert", "feedback.bug", "feedback.bug.hint"),
      item(LINKS.ideas, "bulb", "feedback.idea", "feedback.idea.hint"),
      item(LINKS.story, "message", "feedback.story", "feedback.story.hint"),
      h("div", { class: "fb-sep", role: "separator" }),
      narrow(item(LINKS.star, "star", "feedback.star", "star.hint")), // the bar's Star button has no room on a phone
      item(LINKS.releases, "bell", "feedback.releases", "feedback.releases.hint"),
    );
  }

  function paint() {
    clear(button).append(icon("message", 15), h("span", { class: "bar-label" }, t("feedback.button")));
    button.setAttribute("aria-label", t("feedback.button"));
    button.title = t("feedback.button");
    menu.setAttribute("aria-label", t("feedback.button"));
    if (!menu.hidden) fill();
  }

  function open() {
    fill();
    menu.hidden = false;
    button.setAttribute("aria-expanded", "true");
    document.addEventListener("pointerdown", outside, true);
    items()[0]?.focus();
  }

  function close(refocus = true) {
    if (menu.hidden) return;
    menu.hidden = true;
    button.setAttribute("aria-expanded", "false");
    document.removeEventListener("pointerdown", outside, true);
    if (refocus) button.focus();
  }

  function outside(e) {
    if (!root.contains(e.target)) close(false);
  }

  button.addEventListener("click", () => (menu.hidden ? open() : close()));
  button.addEventListener("keydown", (e) => {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && menu.hidden) {
      e.preventDefault();
      open();
      if (e.key === "ArrowUp") items().at(-1)?.focus();
    }
  });
  menu.addEventListener("keydown", (e) => {
    const list = items();
    const at = list.indexOf(document.activeElement);
    if (e.key === "Escape") {
      e.preventDefault();
      close();
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const step = e.key === "ArrowDown" ? 1 : -1;
      list[(at + step + list.length) % list.length]?.focus();
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      (e.key === "Home" ? list[0] : list.at(-1))?.focus();
    } else if (e.key === "Tab") {
      close(false);
    }
  });

  paint();
  onLangChange(paint);
  return root;
}

/** "Star" in the top bar: a plain link to the repository. No star count is fetched. */
export function starLink() {
  const a = outLink(LINKS.star, "btn outline small star-btn");
  function paint() {
    clear(a).append(icon("github", 15), h("span", { class: "star-icons-star" }, icon("star", 15)), h("span", { class: "bar-label" }, t("star.button")));
    a.setAttribute("aria-label", t("feedback.star"));
    a.title = t("feedback.star");
  }
  paint();
  onLangChange(paint);
  return a;
}

function nudgeDismissed() {
  try {
    return window.localStorage.getItem(NUDGE_KEY) === "dismissed";
  } catch {
    return true; // no storage: better never than every visit
  }
}

function dismissNudge() {
  try {
    window.localStorage.setItem(NUDGE_KEY, "dismissed");
  } catch {
    /* private mode: it goes away for this page only */
  }
}

/**
 * The one nudge: a slim line asking for a star or a story. The bay calls paint(ready) on every repaint;
 * it shows only while ready is true and the person has not closed or followed it in this browser.
 */
export function starNudge() {
  const el = h("aside", { class: "fb-nudge", hidden: true });
  let gone = nudgeDismissed();
  let painted = ""; // the language it was drawn in; the bay repaints often and a rebuild would drop focus
  function hide() {
    gone = true;
    dismissNudge();
    el.hidden = true;
    painted = "";
    clear(el);
  }
  function paint(ready) {
    const show = ready && !gone;
    el.hidden = !show;
    if (!show) {
      painted = "";
      return void clear(el);
    }
    if (painted === getLang()) return;
    painted = getLang();
    clear(el).append(
      icon("star", 16),
      h(
        "p",
        null,
        t("nudge.text"),
        " ",
        outLink(LINKS.star, "fb-nudge-link", t("nudge.star")),
        h("span", { class: "fb-dot", "aria-hidden": "true" }, " · "),
        outLink(LINKS.story, "fb-nudge-link", t("nudge.story")),
      ),
      h("button", { class: "btn ghost small icon-only", type: "button", "aria-label": t("nudge.close"), title: t("nudge.close"), onclick: hide }, icon("x", 15)),
    );
    // After the click: a link taken out of the page during its own click does not open.
    for (const a of el.querySelectorAll("a")) a.addEventListener("click", () => window.setTimeout(hide, 0));
  }
  return { el, paint };
}
