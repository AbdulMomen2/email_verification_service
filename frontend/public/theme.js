// Runs before the app: the public page at the root is light; the app follows the saved theme.
(function () {
  var root = ["", "#", "#/"].indexOf(location.hash) !== -1;
  var theme = null;
  try { theme = localStorage.getItem("oikko.theme"); } catch (e) { /* storage is blocked */ }
  if (!root) document.documentElement.classList.add("app-route");
  if (!root && theme !== "light") document.documentElement.classList.add("dark");
})();
