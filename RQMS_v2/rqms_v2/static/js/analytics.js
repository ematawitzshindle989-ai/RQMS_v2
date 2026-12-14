/* RQMS v2: daily report, and the monthly report for Admins. */
(function () {
  "use strict";
  const { el, clear } = ui;
  const dayForm = document.getElementById("dayForm");
  dayForm.elements.date.value = ui.todayIso();

  function minutes(value) {
    return value === null || value === undefined ? "-" : value + " min";
  }

  function kpi(value, label) {
    return el("div", { className: "kpi" }, el("b", { text: String(value) }), el("span", { text: label }));
  }

  function breakdownTable(table, rows, labelHeading) {
    clear(table);
    table.append(el("thead", {}, el("tr", {},
      el("th", { text: labelHeading }), el("th", { className: "right", text: "Registered" }),
      el("th", { className: "right", text: "Completed" }), el("th", { className: "right", text: "Avg. wait" }))));
    const tbody = el("tbody");
    if (!rows.length) tbody.append(ui.emptyRow(4, "No visits on this day."));
    rows.forEach(function (row) {
      tbody.append(el("tr", {},
        el("td", { text: row.label }),
        el("td", { className: "right num", text: String(row.registered) }),
        el("td", { className: "right num", text: String(row.completed) }),
        el("td", { className: "right num", text: minutes(row.avgWaitMinutes) })));
    });
    table.append(tbody);
  }

  function renderHourly(hours) {
    const box = document.getElementById("hourly");
    clear(box);
    const max = Math.max(1, ...hours.map(function (h) { return h.count; }));
    hours.forEach(function (h) {
      const bar = el("i");
      bar.style.height = Math.round((h.count / max) * 100) + "%";
      box.append(el("div", { className: "bar", title: h.label + ": " + h.count },
        el("b", { text: h.count ? String(h.count) : "" }), bar, el("small", { text: String(h.hour) })));
    });
  }

  async function loadDaily() {
    const day = dayForm.elements.date.value || ui.todayIso();
    try {
      const data = await api.get("/api/reports/daily?date=" + encodeURIComponent(day));
      const s = data.summary;
      document.getElementById("reportDateLabel").textContent = ui.fmtDate(data.date);
      const kpis = clear(document.getElementById("kpis"));
      kpis.append(
        kpi(s.registered, "registered"),
        kpi(s.completed, "completed" + (s.completionRate !== null ? " (" + s.completionRate + "%)" : "")),
        kpi(minutes(s.wait.average), "average wait (median " + minutes(s.wait.median) + ")"),
        kpi(minutes(s.examTime.average), "average exam time"),
        kpi(s.noShow, "no-shows"),
        kpi(s.cancelled, "cancelled"),
        kpi(s.stillOpen, "still in the queue"),
        kpi(s.resultsReleased, "results released"),
        kpi(s.smsSent + " / " + s.smsFailed, "SMS sent / failed")
      );
      breakdownTable(document.getElementById("byRoom"), data.byRoom, "Room");
      breakdownTable(document.getElementById("byService"), data.byService, "Exam");
      breakdownTable(document.getElementById("byPriority"), data.byPriority, "Priority");
      renderHourly(data.hourly);
      const recent = clear(document.getElementById("recentBody"));
      if (!data.recentCompleted.length) recent.append(ui.emptyRow(6, "No completed exams on this day."));
      data.recentCompleted.forEach(function (v) {
        recent.append(el("tr", {},
          el("td", { className: "code", text: v.queueCode }), el("td", { text: v.patientName }),
          el("td", { text: v.serviceName }), el("td", { text: v.roomName }),
          el("td", { text: ui.fmtTime(v.completedAt) }), el("td", { className: "right num", text: ui.fmtMinutes(v.waitedMinutes) })));
      });
    } catch (error) {
      ui.errorToast(error);
    }
  }

  dayForm.addEventListener("submit", function (event) {
    event.preventDefault();
    loadDaily();
  });
  loadDaily();

  // ---------- Monthly (Admin only) ----------------------------------------------------
  const monthlyForm = document.getElementById("monthlyForm");
  if (!monthlyForm) return;
  const monthNames = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const now = new Date();
  monthNames.forEach(function (name, index) {
    monthlyForm.elements.month.append(el("option", { value: String(index + 1), text: name, selected: index === now.getMonth() }));
  });
  monthlyForm.elements.year.append(el("option", { value: String(now.getFullYear()), text: String(now.getFullYear()) }));

  async function loadMonthly() {
    const f = monthlyForm.elements;
    const params = new URLSearchParams({ month: f.month.value, year: f.year.value, status: f.status.value, search: f.search.value.trim() });
    try {
      const data = await api.get("/api/admin/reports/monthly?" + params.toString());
      document.getElementById("monthlyLabel").textContent =
        data.label + ": " + data.total + " visits" + (data.shown !== data.total ? ", " + data.shown + " match the filter" : "") + ".";
      const selectedYear = f.year.value;
      clear(f.year);
      data.years.forEach(function (year) {
        f.year.append(el("option", { value: String(year), text: String(year), selected: String(year) === selectedYear }));
      });
      const totals = clear(document.getElementById("monthTotals"));
      if (!data.monthlyTotals.length) totals.append(ui.emptyRow(3, "No visits recorded yet."));
      data.monthlyTotals.forEach(function (m) {
        totals.append(el("tr", {},
          el("td", {}, el("button", {
            type: "button", className: "btn-link", text: m.label,
            onclick: function () { f.month.value = String(m.month); f.year.value = String(m.year); loadMonthly(); },
          })),
          el("td", { className: "right num", text: String(m.total) }),
          el("td", { className: "right num", text: String(m.completed) })));
      });
      const records = clear(document.getElementById("monthRecords"));
      if (!data.records.length) records.append(ui.emptyRow(5, "No visits match this month and filter."));
      data.records.forEach(function (r) {
        records.append(el("tr", {},
          el("td", { className: "code", text: r.queueCode }), el("td", { text: r.patientName }),
          el("td", { text: ui.fmtDateTime(r.registeredAt) }), el("td", { text: r.serviceName }),
          el("td", {}, ui.statusText(r.status))));
      });
    } catch (error) {
      ui.errorToast(error);
    }
  }

  monthlyForm.addEventListener("submit", function (event) {
    event.preventDefault();
    loadMonthly();
  });
  loadMonthly();
})();
