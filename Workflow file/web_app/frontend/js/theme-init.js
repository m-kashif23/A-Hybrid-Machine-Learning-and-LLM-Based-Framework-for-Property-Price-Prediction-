// Runs before the first paint so a saved theme never flashes. Without a saved choice the OS setting applies.
(function () {
  try {
    var saved = localStorage.getItem("groundwork-theme");
    if (saved === "light" || saved === "dark") document.documentElement.dataset.theme = saved;
  } catch (error) { /* storage blocked: follow the OS setting */ }
})();
