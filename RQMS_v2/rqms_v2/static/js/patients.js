/* RQMS v2: patients registered on a chosen day. */
(function () {
  "use strict";
  const { el, clear } = ui;
  const form = document.getElementById("filters");
  const body = document.getElementById("patientsBody");
  const countLabel = document.getElementById("countLabel");

  form.elements.date.value = ui.todayIso();

  async function load() {
    const params = new URLSearchParams();
    params.set("date", form.elements.date.value || ui.todayIso());
    if (form.elements.status.value) params.set("status", form.elements.status.value);
    if (form.elements.search.value.trim()) params.set("search", form.elements.search.value.trim());
    try {
      const data = await api.get("/api/visits?" + params.toString());
      render(data.visits);
    } catch (error) {
      ui.errorToast(error);
    }
  }

  function render(visits) {
    clear(body);
    countLabel.textContent = visits.length + " visit" + (visits.length === 1 ? "" : "s");
    if (!visits.length) {
      body.append(ui.emptyRow(12, "No visits match. Try another day or clear the search."));
      return;
    }
    visits.forEach(function (visit) {
      body.append(el("tr", {},
        el("td", { className: "code", text: visit.queueCode }),
        el("td", { text: visit.patientName }),
        el("td", { text: visit.hospitalNo }),
        el("td", { text: visit.serviceName }),
        el("td", { text: visit.roomName }),
        el("td", {}, ui.priorityBadge(visit.priority, false, visit.priorityReason)),
        el("td", {}, ui.statusText(visit.status), visit.statusNote ? el("div", { className: "muted", text: visit.statusNote }) : null),
        el("td", { text: ui.fmtTime(visit.registeredAt) }),
        el("td", { className: "right num", text: ui.fmtMinutes(visit.waitedMinutes) }),
        el("td", { text: visit.mobileMasked ? visit.mobileMasked + (visit.smsOptIn ? "" : " (no SMS)") : "" }),
        el("td", {}, visit.resultStatus ? ui.statusText(visit.resultStatus) : ""),
        el("td", {}, el("button", {
          type: "button", className: "btn btn-small", text: "Ticket",
          "aria-label": "Print ticket " + visit.queueCode,
          onclick: function () { ui.openPrintWindow("/print/ticket/" + visit.visitId); },
        }))
      ));
    });
  }

  form.addEventListener("submit", function (event) {
    event.preventDefault();
    load();
  });
  form.elements.date.addEventListener("change", load);
  form.elements.status.addEventListener("change", load);
  ui.poll(load, 15000);
})();
