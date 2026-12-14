/* RQMS v2: printable slips print themselves once, then close. */
(function () {
  "use strict";
  document.querySelectorAll("[data-print]").forEach(function (button) {
    button.addEventListener("click", function () { window.print(); });
  });
  document.querySelectorAll("[data-close-window]").forEach(function (button) {
    button.addEventListener("click", function () { window.close(); });
  });
  if (document.body.dataset.autoprint === "1") {
    window.addEventListener("load", function () {
      window.addEventListener("afterprint", function () { setTimeout(function () { window.close(); }, 300); });
      setTimeout(function () { window.print(); }, 250);
    });
  }
})();
