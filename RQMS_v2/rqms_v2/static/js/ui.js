/* RQMS v2: shared page helpers (safe DOM building, toasts, dialogs, formatting). */
(function () {
  "use strict";

  /* el("td", {className: "code", text: "R-1205-001"}, child, ...) - never uses innerHTML. */
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    Object.entries(props || {}).forEach(function ([key, value]) {
      if (value === undefined || value === null || value === false) return;
      if (key === "text") node.textContent = value;
      else if (key === "className") node.className = value;
      else if (key === "dataset") Object.assign(node.dataset, value);
      else if (key.startsWith("on") && typeof value === "function") node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    });
    children.flat().forEach(function (child) {
      if (child === null || child === undefined || child === false) return;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    });
    return node;
  }

  function clear(node) {
    while (node.firstChild) node.removeChild(node.firstChild);
    return node;
  }

  function toast(message, kind) {
    const box = document.getElementById("toasts");
    if (!box) return;
    const item = el("div", { className: "toast" + (kind ? " " + kind : ""), text: message });
    box.append(item);
    setTimeout(function () { item.remove(); }, kind === "error" ? 9000 : 5000);
  }

  function errorToast(error) {
    toast(error && error.message ? error.message : "Something went wrong.", "error");
  }

  function parseDate(iso) {
    if (!iso) return null;
    const date = new Date(String(iso).replace(" ", "T"));
    return isNaN(date.getTime()) ? null : date;
  }

  function fmtTime(iso) {
    const date = parseDate(iso);
    return date ? date.toLocaleTimeString("en-PH", { hour: "numeric", minute: "2-digit" }) : "";
  }

  function fmtDateTime(iso) {
    const date = parseDate(iso);
    return date
      ? date.toLocaleString("en-PH", { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
      : "";
  }

  function fmtDate(iso) {
    const date = parseDate(iso);
    return date ? date.toLocaleDateString("en-PH", { year: "numeric", month: "short", day: "numeric" }) : "";
  }

  function fmtMinutes(value) {
    if (value === null || value === undefined) return "";
    if (value < 60) return value + " min";
    return Math.floor(value / 60) + " h " + (value % 60) + " min";
  }

  function todayIso() {
    const now = new Date();
    return [now.getFullYear(), String(now.getMonth() + 1).padStart(2, "0"), String(now.getDate()).padStart(2, "0")].join("-");
  }

  function slug(text) {
    return String(text || "").toLowerCase().replace(/\s+/g, "-");
  }

  function priorityBadge(priority, aged, reason) {
    const span = el("span", { className: "badge badge-" + slug(priority), text: priority });
    if (reason) span.title = reason;
    if (!aged) return span;
    return el("span", {}, span, " ", el("span", { className: "badge badge-aged", text: "Long wait", title: "Moved up by aging" }));
  }

  function statusText(status) {
    return el("span", { className: "status status-" + slug(status), text: status });
  }

  function emptyRow(columns, message) {
    return el("tr", {}, el("td", { className: "empty", colspan: String(columns), text: message }));
  }

  /* Dialogs: any [data-close] button inside a <dialog> closes it. */
  function wireDialogs() {
    document.querySelectorAll("dialog [data-close]").forEach(function (button) {
      button.addEventListener("click", function () { button.closest("dialog").close("cancel"); });
    });
  }

  function confirmAction(title, message, confirmLabel, danger) {
    return new Promise(function (resolve) {
      const dialog = el("dialog", { "aria-label": title });
      const form = el("form", { method: "dialog" },
        el("div", { className: "dialog-head" }, el("h2", { text: title }), el("p", { text: message })),
        el("div", { className: "dialog-foot" },
          el("button", { type: "submit", className: "btn", value: "no", text: "Back" }),
          el("button", { type: "submit", className: "btn " + (danger ? "btn-danger" : "btn-primary"), value: "yes", text: confirmLabel })
        )
      );
      dialog.append(form);
      document.body.append(dialog);
      dialog.addEventListener("close", function () {
        resolve(dialog.returnValue === "yes");
        dialog.remove();
      });
      dialog.showModal();
    });
  }

  function showFieldError(form, error, messageNode) {
    form.querySelectorAll("[aria-invalid]").forEach(function (input) { input.removeAttribute("aria-invalid"); });
    if (messageNode) messageNode.textContent = error ? error.message : "";
    if (error && error.field && form.elements[error.field]) {
      const input = form.elements[error.field];
      input.setAttribute("aria-invalid", "true");
      if (input.focus) input.focus();
    }
  }

  async function busy(button, task) {
    if (button) button.disabled = true;
    try {
      return await task();
    } finally {
      if (button) button.disabled = false;
    }
  }

  function openPrintWindow(url) {
    const popup = window.open(url || "about:blank", "rqms-print", "width=420,height=680");
    if (!popup) toast("Allow pop-ups for this site so tickets can print.", "warn");
    return popup;
  }

  function startClock() {
    const clocks = document.querySelectorAll("[data-clock]");
    if (!clocks.length) return;
    function tick() {
      const text = new Date().toLocaleTimeString("en-PH", { hour: "numeric", minute: "2-digit" });
      clocks.forEach(function (node) { node.textContent = text; });
    }
    tick();
    setInterval(tick, 15000);
  }

  function wireLogout() {
    document.querySelectorAll("[data-logout]").forEach(function (button) {
      button.addEventListener("click", async function () {
        try {
          await window.api.post("/api/logout");
        } finally {
          window.location.assign("/");
        }
      });
    });
    document.querySelectorAll("[data-print]").forEach(function (button) {
      button.addEventListener("click", function () { window.print(); });
    });
  }

  /* Re-runs `task` every `ms` milliseconds, waiting for each run to finish first. */
  function poll(task, ms) {
    let timer = null;
    async function run() {
      try { await task(); } catch (error) { /* shown by the task */ }
      timer = setTimeout(run, ms);
    }
    run();
    return { now: function () { clearTimeout(timer); run(); } };
  }

  window.ui = {
    el: el, clear: clear, toast: toast, errorToast: errorToast,
    fmtTime: fmtTime, fmtDateTime: fmtDateTime, fmtDate: fmtDate, fmtMinutes: fmtMinutes,
    todayIso: todayIso, priorityBadge: priorityBadge, statusText: statusText, emptyRow: emptyRow,
    confirmAction: confirmAction, showFieldError: showFieldError, busy: busy,
    openPrintWindow: openPrintWindow, poll: poll, isAdmin: function () { return document.body.dataset.role === "Admin"; },
  };

  document.addEventListener("DOMContentLoaded", function () {
    wireDialogs();
    startClock();
    wireLogout();
  });
})();
