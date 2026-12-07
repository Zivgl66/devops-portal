// Sets the theme before the app renders, so there's no light flash. Kept as a file (not inline)
// so a strict Content-Security-Policy doesn't need 'unsafe-inline'. Mirrors src/lib/theme.ts.
(function () {
  var pref = "dark";
  try {
    pref = localStorage.getItem("portal-theme") || "dark";
  } catch (e) {
    /* storage blocked: use the default */
  }
  var dark =
    pref === "system" ? window.matchMedia("(prefers-color-scheme: dark)").matches : pref !== "light";
  document.documentElement.dataset.theme = dark ? "dark" : "light";
})();
