/* RQMS v2: result release. */
(function () {
  "use strict";
  const { el, clear } = ui;
  const body = document.getElementById("resultsBody");
  const tabs = document.querySelectorAll("#resultTabs [role=tab]");
  const searchForm = document.getElementById("resultSearch");
  const readyDialog = document.getElementById("readyDialog");
  const readyForm = document.getElementById("readyForm");
  const releaseDialog = document.getElementById("releaseDialog");
  const releaseForm = document.getElementById("releaseForm");
  const releaseError = document.getElementById("releaseError");
  let status = "Ready for Release";
  let current = null;

  async function load() {
    const params = new URLSearchParams();
    if (status) params.set("status", status);
    const search = searchForm.elements.search.value.trim();
    if (search) params.set("search", search);
    params.set("days", searchForm.elements.days.value);
    try {
      const data = await api.get("/api/results?" + params.toString());
      Object.entries(data.counts).forEach(function ([name, count]) {
        const badge = document.querySelector('[data-count="' + name + '"]');
        if (badge) badge.textContent = String(count);
      });
      render(data.results);
    } catch (error) {
      ui.errorToast(error);
    }
  }

  function actions(item) {
    const cell = el("td", { className: "right" });
    if (item.resultStatus === "Processing") {
      cell.append(el("button", { type: "button", className: "btn btn-small btn-primary", text: "Mark ready", onclick: function () { openReady(item); } }));
    }
    if (item.resultStatus === "Ready for Release") {
      if (item.canNotify) {
        cell.append(el("button", { type: "button", className: "btn btn-small", text: "Text patient", onclick: function (e) { notify(item, e.currentTarget); } }), " ");
      }
      cell.append(el("button", { type: "button", className: "btn btn-small btn-primary", text: "Release", onclick: function () { openRelease(item); } }));
    }
    if (item.resultStatus === "Released") {
      cell.append(el("button", {
        type: "button", className: "btn btn-small", text: "Print slip",
        onclick: function () { ui.openPrintWindow("/print/release/" + item.visitId); },
      }));
    }
    return cell;
  }

  function render(items) {
    clear(body);
    if (!items.length) {
      body.append(ui.emptyRow(9, status === "Ready for Release" ? "No results are waiting to be claimed." : "No results match."));
      return;
    }
    items.forEach(function (item) {
      body.append(el("tr", {},
        el("td", { className: "code", text: item.queueCode }),
        el("td", {}, item.patientName, item.hospitalNo ? el("div", { className: "muted", text: item.hospitalNo }) : null),
        el("td", { text: item.serviceName }),
        el("td", { text: ui.fmtDateTime(item.completedAt) }),
        el("td", {}, ui.statusText(item.resultStatus)),
        el("td", { text: ui.fmtDateTime(item.readyAt) }),
        el("td", { text: item.smsStatus }),
        el("td", {}, item.releasedTo ? item.releasedTo : "", item.releasedAt ? el("div", { className: "muted", text: ui.fmtDateTime(item.releasedAt) + ", " + item.releaseVerification }) : null),
        actions(item)
      ));
    });
  }

  function openReady(item) {
    current = item;
    document.getElementById("readyTitle").textContent = "Mark " + item.queueCode + " ready";
    document.getElementById("readyHelp").textContent = item.patientName + ", " + item.serviceName;
    readyForm.elements.notify.checked = item.smsAvailable;
    readyForm.elements.notify.disabled = !item.smsAvailable;
    readyForm.elements.notify.closest("label").lastChild.textContent = item.smsAvailable
      ? " Text the patient that the result is ready"
      : " SMS not available (no consent or no mobile number)";
    readyDialog.returnValue = "cancel";
    readyDialog.showModal();
  }

  readyForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    try {
      const reply = await api.post("/api/results/" + current.visitId + "/ready", { notify: readyForm.elements.notify.checked });
      readyDialog.close("done");
      ui.toast(current.queueCode + " is ready for release." + (reply.smsStatus === "Queued" ? " SMS queued." : ""));
      load();
    } catch (error) {
      ui.errorToast(error);
    }
  });

  async function notify(item, button) {
    try {
      const reply = await ui.busy(button, function () { return api.post("/api/results/" + item.visitId + "/notify"); });
      ui.toast("Result SMS for " + item.queueCode + ": " + reply.smsStatus + ".");
      load();
    } catch (error) {
      ui.errorToast(error);
    }
  }

  function syncVerification() {
    const byCode = releaseForm.elements.verification.value === "Claim code";
    document.getElementById("claimCodeField").hidden = !byCode;
  }

  function openRelease(item) {
    current = item;
    releaseForm.reset();
    ui.showFieldError(releaseForm, null, releaseError);
    document.getElementById("releaseTitle").textContent = "Release " + item.queueCode;
    document.getElementById("releaseHelp").textContent = item.patientName + ", " + item.serviceName + ". Check the claim code on the patient's ticket, or a valid ID.";
    releaseForm.elements.claimedBy.value = item.patientName;
    syncVerification();
    releaseDialog.showModal();
    releaseForm.elements.claimCode.focus();
  }

  releaseForm.querySelectorAll("input[name=verification]").forEach(function (radio) {
    radio.addEventListener("change", syncVerification);
  });

  releaseForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const f = releaseForm.elements;
    const printSlip = f.printSlip.checked;
    const popup = printSlip ? ui.openPrintWindow("about:blank") : null;
    try {
      const reply = await api.post("/api/results/" + current.visitId + "/release", {
        claimedBy: f.claimedBy.value,
        verification: f.verification.value,
        claimCode: f.claimCode.value,
        remarks: f.remarks.value,
      });
      releaseDialog.close("done");
      if (popup) popup.location.href = reply.slipUrl;
      ui.toast(current.queueCode + " released to " + f.claimedBy.value + ".");
      load();
    } catch (error) {
      if (popup) popup.close();
      ui.showFieldError(releaseForm, error, releaseError);
    }
  });

  tabs.forEach(function (tab) {
    tab.addEventListener("click", function () {
      tabs.forEach(function (t) { t.setAttribute("aria-selected", t === tab ? "true" : "false"); });
      status = tab.dataset.status;
      load();
    });
  });
  searchForm.addEventListener("submit", function (event) {
    event.preventDefault();
    load();
  });

  ui.poll(load, 20000);
})();
