/* RQMS v2: administration tabs. */
(function () {
  "use strict";
  const { el, clear } = ui;
  let catalog = { rooms: [], services: [] };
  let accounts = [];

  // ---------- Tabs ---------------------------------------------------------------------
  const tabs = document.querySelectorAll("#adminTabs [role=tab]");
  function showTab(name) {
    tabs.forEach(function (tab) { tab.setAttribute("aria-selected", tab.dataset.tab === name ? "true" : "false"); });
    document.querySelectorAll("[data-panel]").forEach(function (panel) { panel.hidden = panel.dataset.panel !== name; });
    LOADERS[name]();
  }
  tabs.forEach(function (tab) { tab.addEventListener("click", function () { showTab(tab.dataset.tab); }); });

  async function guarded(task, success) {
    try {
      const result = await task();
      if (success) ui.toast(success);
      return result;
    } catch (error) {
      ui.errorToast(error);
      return null;
    }
  }

  // ---------- Accounts ---------------------------------------------------------------------
  const accountsBody = document.getElementById("accountsBody");
  const createForm = document.getElementById("createAccountForm");
  const editDialog = document.getElementById("editAccountDialog");
  const editForm = document.getElementById("editAccountForm");
  const resetDialog = document.getElementById("resetPasswordDialog");
  const resetForm = document.getElementById("resetPasswordForm");
  let editing = null;

  async function loadAccounts() {
    const data = await guarded(function () { return api.get("/api/admin/accounts"); });
    if (!data) return;
    accounts = data.accounts;
    clear(accountsBody);
    accounts.forEach(function (account) {
      let status = account.isActive ? "Active" : "Switched off";
      if (account.locked) status += ", locked";
      if (account.mustChangePassword) status += ", temporary password";
      const actionCell = el("td", { className: "right" });
      if (account.role === "Staff") {
        actionCell.append(
          el("button", { type: "button", className: "btn btn-small", text: "Edit", onclick: function () { openEdit(account); } }), " ",
          el("button", { type: "button", className: "btn btn-small", text: "Set password", onclick: function () { openReset(account); } }), " ",
          account.locked ? el("button", { type: "button", className: "btn btn-small", text: "Unlock", onclick: function () { unlock(account); } }) : null, " ",
          el("button", { type: "button", className: "btn btn-small", text: account.isActive ? "Switch off" : "Switch on", onclick: function () { toggle(account); } }), " ",
          el("button", { type: "button", className: "btn btn-small btn-danger-outline", text: "Delete", onclick: function () { remove(account); } })
        );
      } else {
        actionCell.append(el("span", { className: "muted", text: "Admins change their own password" }));
      }
      accountsBody.append(el("tr", {},
        el("td", { text: account.fullName }), el("td", { text: account.username }), el("td", { text: account.role }),
        el("td", { text: status }), el("td", { text: account.lastLoginAt ? ui.fmtDateTime(account.lastLoginAt) : "Never" }),
        actionCell));
    });
  }

  createForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const f = createForm.elements;
    const ok = await guarded(function () {
      return api.post("/api/admin/accounts", { fullName: f.fullName.value, username: f.username.value, password: f.password.value });
    }, "Account added. Give the person their temporary password.");
    if (ok) { createForm.reset(); loadAccounts(); }
  });

  function openEdit(account) {
    editing = account;
    editForm.elements.fullName.value = account.fullName;
    editForm.elements.username.value = account.username;
    editDialog.showModal();
  }
  editForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const ok = await guarded(function () {
      return api.put("/api/admin/accounts/" + editing.userId, { fullName: editForm.elements.fullName.value, username: editForm.elements.username.value });
    }, "Account saved.");
    if (ok) { editDialog.close("done"); loadAccounts(); }
  });

  function openReset(account) {
    editing = account;
    resetForm.reset();
    document.getElementById("resetTitle").textContent = "Set a temporary password for " + account.fullName;
    resetDialog.showModal();
  }
  resetForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const ok = await guarded(function () {
      return api.post("/api/admin/accounts/" + editing.userId + "/password", { password: resetForm.elements.password.value });
    }, "Temporary password set.");
    if (ok) { resetDialog.close("done"); loadAccounts(); }
  });

  async function unlock(account) {
    if (await guarded(function () { return api.post("/api/admin/accounts/" + account.userId + "/unlock"); }, account.username + " unlocked.")) loadAccounts();
  }

  async function toggle(account) {
    const turningOff = account.isActive;
    if (turningOff && !(await ui.confirmAction("Switch off " + account.fullName + "?", "They are logged out at once and cannot log in until switched on again.", "Switch off", true))) return;
    if (await guarded(function () {
      return api.post("/api/admin/accounts/" + account.userId + "/status", { isActive: !account.isActive });
    }, account.username + (turningOff ? " switched off." : " switched on."))) loadAccounts();
  }

  async function remove(account) {
    if (!(await ui.confirmAction("Delete " + account.fullName + "?", "The account is removed. Its activity history stays in the log. Switching it off is usually better.", "Delete account", true))) return;
    if (await guarded(function () { return api.del("/api/admin/accounts/" + account.userId); }, "Account deleted.")) loadAccounts();
  }

  // ---------- Shifts -----------------------------------------------------------------------
  const assignmentForm = document.getElementById("assignmentForm");
  const assignmentsBody = document.getElementById("assignmentsBody");
  assignmentForm.elements.date.value = ui.todayIso();

  async function loadCatalog() {
    const data = await guarded(function () { return api.get("/api/admin/catalog"); });
    if (data) catalog = data;
    return catalog;
  }

  function fillSelect(select, items, valueKey, labelKey, emptyLabel) {
    const keep = select.value;
    clear(select);
    if (emptyLabel !== undefined) select.append(el("option", { value: "", text: emptyLabel }));
    items.forEach(function (item) { select.append(el("option", { value: String(item[valueKey]), text: item[labelKey] })); });
    select.value = keep;
  }

  async function loadAssignments() {
    if (!accounts.length) await loadAccounts();
    await loadCatalog();
    fillSelect(assignmentForm.elements.userId, accounts.filter(function (a) { return a.isActive; }), "userId", "fullName", "Choose staff");
    fillSelect(assignmentForm.elements.roomId, catalog.rooms.filter(function (r) { return r.isActive; }), "roomId", "roomName", "Any room");
    const data = await guarded(function () { return api.get("/api/admin/assignments"); });
    if (!data) return;
    const list = clear(document.getElementById("shiftNames"));
    data.shifts.forEach(function (name) { list.append(el("option", { value: name })); });
    clear(assignmentsBody);
    if (!data.assignments.length) assignmentsBody.append(ui.emptyRow(5, "No shifts assigned yet."));
    data.assignments.forEach(function (a) {
      assignmentsBody.append(el("tr", {},
        el("td", { text: ui.fmtDate(a.date) }), el("td", { text: a.shift }), el("td", { text: a.fullName }),
        el("td", { text: a.roomName || "Any" }),
        el("td", { className: "right" }, el("button", {
          type: "button", className: "btn btn-small", text: "Remove",
          onclick: async function () {
            if (await guarded(function () { return api.del("/api/admin/assignments/" + a.assignmentId); }, "Shift removed.")) loadAssignments();
          },
        }))));
    });
  }

  assignmentForm.addEventListener("submit", async function (event) {
    event.preventDefault();
    const f = assignmentForm.elements;
    const ok = await guarded(function () {
      return api.post("/api/admin/assignments", {
        date: f.date.value, shift: f.shift.value, userId: Number(f.userId.value) || null, roomId: f.roomId.value ? Number(f.roomId.value) : null,
      });
    }, "Shift saved.");
    if (ok) loadAssignments();
  });

  // ---------- Rooms and services ----------------------------------------------------------
  function roomRow(room) {
    const name = el("input", { value: room ? room.roomName : "", maxlength: "50", "aria-label": "Room name", placeholder: "New room name" });
    const service = el("select", { "aria-label": "Default exam" });
    service.append(el("option", { value: "", text: "None" }));
    catalog.services.forEach(function (s) {
      service.append(el("option", { value: String(s.serviceId), text: s.serviceName, selected: room && room.defaultServiceId === s.serviceId }));
    });
    const order = el("input", { type: "number", min: "0", value: String(room ? room.displayOrder : catalog.rooms.length + 1), "aria-label": "Display order" });
    const active = el("input", { type: "checkbox", "aria-label": "Active", checked: room ? room.isActive : true });
    const save = el("button", {
      type: "button", className: "btn btn-small " + (room ? "" : "btn-primary"), text: room ? "Save" : "Add room",
      onclick: async function () {
        const data = await guarded(function () {
          return api.post("/api/admin/rooms", {
            roomId: room ? room.roomId : null, roomName: name.value, defaultServiceId: service.value ? Number(service.value) : null,
            displayOrder: Number(order.value) || 0, isActive: active.checked,
          });
        }, "Room saved.");
        if (data) { catalog = data; renderCatalog(); }
      },
    });
    return el("tr", {}, el("td", {}, name), el("td", {}, service), el("td", { className: "right" }, order), el("td", {}, active), el("td", { className: "right" }, save));
  }

  function serviceRow(service) {
    const name = el("input", { value: service ? service.serviceName : "", maxlength: "50", "aria-label": "Exam name", placeholder: "New exam name" });
    const active = el("input", { type: "checkbox", "aria-label": "Active", checked: service ? service.isActive : true });
    const save = el("button", {
      type: "button", className: "btn btn-small " + (service ? "" : "btn-primary"), text: service ? "Save" : "Add exam",
      onclick: async function () {
        const data = await guarded(function () {
          return api.post("/api/admin/services", { serviceId: service ? service.serviceId : null, serviceName: name.value, isActive: active.checked });
        }, "Exam saved.");
        if (data) { catalog = data; renderCatalog(); }
      },
    });
    return el("tr", {}, el("td", {}, name), el("td", {}, active), el("td", { className: "right" }, save));
  }

  function renderCatalog() {
    const rooms = clear(document.getElementById("roomsBody"));
    catalog.rooms.forEach(function (room) { rooms.append(roomRow(room)); });
    rooms.append(roomRow(null));
    const services = clear(document.getElementById("servicesBody"));
    catalog.services.forEach(function (service) { services.append(serviceRow(service)); });
    services.append(serviceRow(null));
  }

  async function loadCatalogTab() {
    await loadCatalog();
    renderCatalog();
  }

  // ---------- SMS ---------------------------------------------------------------------------
  const smsBody = document.getElementById("smsBody");
  const smsFilter = document.getElementById("smsFilter");

  async function loadSms() {
    const query = smsFilter.value ? "?status=" + encodeURIComponent(smsFilter.value) : "";
    const data = await guarded(function () { return api.get("/api/admin/sms" + query); });
    if (!data) return;
    const w = data.worker || {};
    const status = clear(document.getElementById("smsStatus"));
    const item = function (label, value) { return el("div", {}, el("span", { text: label }), el("strong", { text: value })); };
    status.append(
      item("Mode", data.mode === "sim800c" ? "SIM800C modem" : "Simulation (nothing is sent)"),
      item("Sender", w.running ? "Running" : "Stopped"),
      item("Port", w.port || "-"),
      item("Signal", w.signal === null || w.signal === undefined ? "-" : w.signal + " of 31"),
      item("Last problem", w.lastError || w.workerError || "None")
    );
    clear(smsBody);
    if (!data.messages.length) smsBody.append(ui.emptyRow(8, "No messages yet."));
    data.messages.forEach(function (m) {
      smsBody.append(el("tr", {},
        el("td", { text: ui.fmtDateTime(m.createdAt) }), el("td", { text: m.messageType }),
        el("td", { className: "code", text: m.queueCode }), el("td", { text: m.recipient }),
        el("td", {}, m.message, m.lastError ? el("div", { className: "muted", text: m.lastError }) : null),
        el("td", {}, ui.statusText(m.status)), el("td", { className: "right num", text: String(m.attempts) }),
        el("td", { className: "right" }, m.status === "Failed" || m.status === "Cancelled" ? el("button", {
          type: "button", className: "btn btn-small", text: "Retry",
          onclick: async function () {
            if (await guarded(function () { return api.post("/api/admin/sms/" + m.smsId + "/retry"); }, "Message queued again.")) loadSms();
          },
        }) : null)));
    });
  }

  smsFilter.addEventListener("change", loadSms);
  document.getElementById("smsRefresh").addEventListener("click", loadSms);
  document.getElementById("testSmsForm").addEventListener("submit", async function (event) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = await guarded(function () { return api.post("/api/admin/sms/test", { mobileNo: form.elements.mobileNo.value }); });
    if (data) { ui.toast(data.message); loadSms(); }
  });

  // ---------- Activity and sign-ins -------------------------------------------------------------
  const activityForm = document.getElementById("activityFilters");

  async function loadActivity() {
    if (!accounts.length) await loadAccounts();
    if (!activityForm.dataset.ready) {
      fillSelect(activityForm.elements.userId, accounts, "userId", "fullName", "Everyone");
      const shifts = await guarded(function () { return api.get("/api/admin/assignments"); });
      fillSelect(activityForm.elements.shift, (shifts ? shifts.shifts : []).map(function (s) { return { v: s }; }), "v", "v", "Any shift");
    }
    const f = activityForm.elements;
    const params = new URLSearchParams();
    if (f.userId.value) params.set("userId", f.userId.value);
    if (f.date.value) params.set("date", f.date.value);
    if (f.type.value) params.set("type", f.type.value);
    if (f.shift.value) params.set("shift", f.shift.value);
    const data = await guarded(function () { return api.get("/api/admin/activity?" + params.toString()); });
    if (!data) return;
    if (!activityForm.dataset.ready) {
      fillSelect(f.type, data.activityTypes.map(function (t) { return { v: t }; }), "v", "v", "All activities");
      activityForm.dataset.ready = "1";
    }
    const body = clear(document.getElementById("activityBody"));
    if (!data.logs.length) body.append(ui.emptyRow(6, "No activity matches these filters."));
    data.logs.forEach(function (log) {
      body.append(el("tr", {},
        el("td", { text: ui.fmtDateTime(log.createdAt) }), el("td", { text: log.actor }),
        el("td", { text: log.shift ? log.shift + (log.assignedRoom ? ", " + log.assignedRoom : "") : "" }),
        el("td", { text: log.activityType }), el("td", { text: log.description }), el("td", { className: "code", text: log.queueCode })));
    });
  }

  activityForm.addEventListener("submit", function (event) {
    event.preventDefault();
    loadActivity();
  });

  async function loadSignins() {
    const data = await guarded(function () { return api.get("/api/admin/auth-events"); });
    if (!data) return;
    const body = clear(document.getElementById("signinsBody"));
    if (!data.events.length) body.append(ui.emptyRow(4, "No sign-in events yet."));
    data.events.forEach(function (e) {
      body.append(el("tr", {},
        el("td", { text: ui.fmtDateTime(e.createdAt) }), el("td", { text: e.username }),
        el("td", {}, el("span", { className: e.eventType === "Login" ? "status status-completed" : e.eventType.indexOf("Fail") >= 0 || e.eventType.indexOf("Lock") >= 0 ? "status status-cancelled" : "status", text: e.eventType })),
        el("td", { text: e.ipAddress })));
    });
  }

  const LOADERS = {
    accounts: loadAccounts,
    assignments: loadAssignments,
    catalog: loadCatalogTab,
    sms: loadSms,
    activity: loadActivity,
    signins: loadSignins,
  };

  showTab("accounts");
})();
