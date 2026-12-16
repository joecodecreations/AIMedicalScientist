// Applies the saved theme before first paint (kept in a file: inline scripts are blocked by the CSP).
(function () {
  try {
    var saved = localStorage.getItem("aims-theme");
    if (saved === "light" || saved === "dark") {
      document.documentElement.setAttribute("data-theme", saved);
    }
  } catch (_e) {}
})();
