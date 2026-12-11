// Runs before first paint (classic script, no imports): applies the saved theme
// and language so the page does not flash the wrong one.
(function () {
  var root = document.documentElement;
  var theme = null;
  var lang = null;
  try {
    theme = window.localStorage.getItem("trumanbox.theme");
    lang = window.localStorage.getItem("trumanbox.lang");
  } catch (e) {
    /* storage blocked: fall back to system settings */
  }
  if (theme === "light" || theme === "dark") root.setAttribute("data-theme", theme);
  if (lang !== "en" && lang !== "es") {
    lang = /^es\b/i.test(navigator.language || "") ? "es" : "en";
  }
  root.setAttribute("lang", lang);
})();
