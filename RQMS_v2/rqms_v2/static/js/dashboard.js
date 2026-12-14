/* RQMS v2: queue desk. One room at a time (or all rooms), polling every 5 seconds. */
(function () {
  "use strict";
  const { el, clear } = ui;

  const ACTION_LABELS = {
    call: "Call now",
    recall: "Re-announce",
    start: "Start exam",
    complete: "Complete exam",
    skip: "Mark no-show",
    requeue: "Return to queue",
    hold: "Place on hold",
    resume: "Resume",
    cancel: "Cancel visit",
    changeRoom: "Change room",
  };
  const DONE_MESSAGES = {
    call: "called", recall: "re-announced", start: "exam started", complete: "exam completed",
    skip: "marked no-show", requeue: "returned to the queue", hold: "placed on hold",
    resume: "back in the queue", cancel: "cancelled",
  };
  const NOTE_ACTIONS = {
    skip: "Mark as no-show? The patient can be returned to the queue later today.",
    cancel: "Cancel this visit? This cannot be undone.",
    hold: "Place on hold? The patient keeps their place and is skipped by Call Next until resumed.",
  };

  const state = {
    board: null,
    catalog: null,
    roomId: null, // null = all rooms
    speak: false,
    pending: null,
  };

  const nodes = {
    roomList: document.getElementById("roomList"),
    railSummary: document.getElementById("railSummary"),
    roomTitle: document.getElementById("roomTitle"),
    roomMeta: document.getElementById("roomMeta"),
    nowPanel: document.getElementById("nowPanel"),
    stats: document.getElementById("statsStrip"),
    queueBody: document.getElementById("queueBody"),
    emergencyList: document.getElementById("emergencyList"),
    emergencyNone: document.getElementById("emergencyNone"),
    speakToggle: document.getElementById("speakToggle"),
  };

  function storageGet(key) {
    try { return window.localStorage.getItem(key); } catch (error) { return null; }
  }
  function storageSet(key, value) {
    try { window.localStorage.setItem(key, value); } catch (error) { /* private mode */ }
  }

  function selectedRoom() {
    if (!state.board || state.roomId === null) return null;
    return state.board.rooms.find(function (room) { return room.roomId === state.roomId; }) || null;
  }

  function visitsForView() {
    if (!state.board) return [];
    if (state.roomId === null) return state.board.visits;
    return state.board.visits.filter(function (visit) { return visit.roomId === state.roomId; });
  }

  // ---------- Data ----------------------------------------------------------------

  async function load() {
    if (document.querySelector(".row-menu[open]") || document.querySelector("dialog[open]")) return;
    try {
      state.board = await api.get("/api/queue");
      if (state.roomId !== null && !selectedRoom()) state.roomId = null;
      render();
    } catch (error) {
      ui.errorToast(error);
    }
  }

  async function loadCatalog() {
    state.catalog = await api.get("/api/catalog");
  }

  // ---------- Rendering -------------------------------------------------------------

  function render() {
    renderRail();
    renderHead();
    renderNow();
    renderStats();
    renderTable();
    renderEmergencies();
  }

  function railButton(roomId, name, nowText, sub, alert) {
    const pressed = state.roomId === roomId;
    return el("li", {},
      el("button", {
        type: "button", "aria-pressed": pressed ? "true" : "false",
        onclick: function () { selectRoom(roomId); },
      },
        el("span", { className: "room-name", text: name }),
        el("span", { className: "room-now", text: nowText }),
        el("span", { className: "room-sub" }, sub, alert ? el("span", { className: "room-alert", text: ", emergency" }) : null)
      )
    );
  }

  function renderRail() {
    const rooms = state.board.rooms;
    const totalWaiting = rooms.reduce(function (sum, room) { return sum + room.waitingCount; }, 0);
    nodes.railSummary.textContent = totalWaiting + " waiting";
    clear(nodes.roomList);
    nodes.roomList.append(railButton(null, "All rooms", "", rooms.length + " rooms", false));
    rooms.forEach(function (room) {
      const now = room.nowServing ? room.nowServing.queueCode : "\u2014";
      let sub = room.waitingCount + " waiting";
      if (room.onHoldCount) sub += ", " + room.onHoldCount + " on hold";
      if (!room.isActive) sub += " (room switched off)";
      nodes.roomList.append(railButton(room.roomId, room.roomName, now, sub, room.emergency));
    });
  }

  function renderHead() {
    const room = selectedRoom();
    if (!room) {
      nodes.roomTitle.textContent = "All rooms";
      nodes.roomMeta.textContent = "Choose a room on the left to call patients.";
      return;
    }
    nodes.roomTitle.textContent = room.roomName;
    let meta = room.waitingCount + " waiting";
    if (room.onHoldCount) meta += ", " + room.onHoldCount + " on hold";
    nodes.roomMeta.textContent = meta;
  }

  function actionButton(visit, action, primary) {
    return el("button", {
      type: "button",
      className: "btn " + (primary ? "btn-primary" : "") + (action === "cancel" || action === "skip" ? " btn-danger-outline" : ""),
      text: ACTION_LABELS[action],
      onclick: function (event) { runAction(visit, action, event.currentTarget); },
    });
  }

  function renderNow() {
    const panel = nodes.nowPanel;
    clear(panel);
    const room = selectedRoom();
    if (!room) {
      panel.className = "now-panel is-idle";
      const grid = el("div", { className: "room-grid" });
      state.board.rooms.forEach(function (r) {
        grid.append(el("div", { className: "tile" },
          el("span", { className: "muted", text: r.roomName }),
          el("strong", { text: r.nowServing ? r.nowServing.queueCode : "\u2014" }),
          el("span", { className: "muted", text: r.waitingCount + " waiting" })
        ));
      });
      panel.append(grid);
      return;
    }

    const current = room.nowServing;
    panel.className = "now-panel" + (current ? "" : " is-idle") + (room.emergency ? " is-emergency" : "");
    const left = el("div");
    if (current) {
      const when = current.status === "Serving"
        ? "In the exam room since " + ui.fmtTime(current.servingStartedAt)
        : "Called at " + ui.fmtTime(current.lastCalledAt) + (current.callCount > 1 ? " (call " + current.callCount + ")" : "");
      left.append(
        el("p", { className: "now-label", text: current.status === "Serving" ? "In exam" : "Now serving" }),
        el("p", { className: "now-code", text: current.queueCode }),
        el("p", { className: "now-detail" },
          el("strong", { text: current.patientName }), "  ", current.serviceName, "  ",
          ui.priorityBadge(current.priority, false, current.priorityReason)),
        el("p", { className: "now-detail", text: when })
      );
      const buttons = el("div", { className: "now-buttons" });
      ["recall", "start", "complete", "skip", "requeue"].forEach(function (action) {
        if (current.allowedActions.includes(action)) buttons.append(actionButton(current, action, action === "complete"));
      });
      left.append(buttons);
    } else {
      left.append(
        el("p", { className: "now-label", text: "Now serving" }),
        el("p", { className: "now-code muted", text: "\u2014" }),
        el("p", { className: "now-detail", text: room.waitingCount ? "Ready for the next patient." : "No one is waiting for this room." })
      );
    }

    const waiting = visitsForView().filter(function (visit) { return visit.status === "Waiting"; });
    const next = waiting[0];
    const callButton = el("button", {
      type: "button", className: "btn btn-primary btn-call", text: "Call next",
      disabled: Boolean(current) || !next,
      onclick: function (event) { callNext(event.currentTarget); },
    });
    const hint = current
      ? "Finish " + current.queueCode + " first (complete, no-show or return to queue)."
      : next ? "Next: " + next.queueCode + " " + next.patientName : "Queue is empty.";
    panel.append(left, el("div", { className: "call-box" }, callButton, el("p", { className: "next-up", text: hint })));
  }

  function renderStats() {
    const stats = state.board.stats;
    clear(nodes.stats);
    const items = [
      [stats.waitingNow, "waiting in all rooms"],
      [stats.inRoomNow, "rooms with a patient"],
      [stats.registeredToday, "registered today"],
      [stats.completedToday, "completed today"],
      [stats.noShowToday, "no-shows today"],
      [stats.avgWaitMinutesToday === null ? "-" : stats.avgWaitMinutesToday + " min", "average wait today"],
    ];
    items.forEach(function ([value, label]) {
      nodes.stats.append(el("div", { className: "stat" }, el("b", { text: String(value) }), el("span", { text: label })));
    });
  }

  function rowMenu(visit) {
    const menu = el("div", { className: "menu" });
    visit.allowedActions.forEach(function (action) {
      menu.append(el("button", {
        type: "button", className: action === "cancel" ? "danger" : "", text: ACTION_LABELS[action],
        onclick: function (event) {
          event.currentTarget.closest("details").open = false;
          runAction(visit, action, null);
        },
      }));
    });
    menu.append(el("button", {
      type: "button", text: "Print ticket again",
      onclick: function (event) {
        event.currentTarget.closest("details").open = false;
        ui.openPrintWindow("/print/ticket/" + visit.visitId);
      },
    }));
    return el("details", { className: "row-menu" },
      el("summary", { className: "btn btn-small", text: "Actions", "aria-label": "Actions for " + visit.queueCode }),
      menu);
  }

  function renderTable() {
    const visits = visitsForView();
    clear(nodes.queueBody);
    if (!visits.length) {
      nodes.queueBody.append(ui.emptyRow(10, "No patients in this queue. Register a patient to start."));
      return;
    }
    visits.forEach(function (visit) {
      const row = el("tr", {
        className: [
          visit.status === "Called" || visit.status === "Serving" ? "is-called" : "",
          visit.priority === "Emergency" ? "is-emergency" : "",
        ].join(" ").trim(),
      },
        el("td", { className: "right num", text: visit.position ? String(visit.position) : "" }),
        el("td", { className: "code" },
          visit.queueCode,
          visit.isPreviousDay ? el("span", { className: "badge badge-regular", text: "Previous day" }) : null),
        el("td", {}, visit.patientName, visit.statusNote && visit.status !== "Waiting" ? el("div", { className: "muted", text: visit.statusNote }) : null),
        el("td", { text: visit.serviceName }),
        el("td", { text: visit.roomName }),
        el("td", {}, ui.priorityBadge(visit.priority, visit.agingApplied, visit.priorityReason)),
        el("td", {}, ui.statusText(visit.status)),
        el("td", { className: "right num", text: ui.fmtMinutes(visit.waitedMinutes) }),
        el("td", { text: visit.smsOptIn ? "Yes" : "No", title: visit.mobileMasked || "" }),
        el("td", { className: "right" }, rowMenu(visit))
      );
      nodes.queueBody.append(row);
    });
  }

  function renderEmergencies() {
    const cases = state.board.emergencies;
    clear(nodes.emergencyList);
    nodes.emergencyNone.hidden = cases.length > 0;
    cases.forEach(function (item) {
      const scope = item.scope === "Department" ? "Whole department" : item.roomName + (item.triggerQueueCode ? " (" + item.triggerQueueCode + ")" : "");
      nodes.emergencyList.append(el("li", {},
        el("span", {}, el("strong", { text: scope }), el("br"), "since " + ui.fmtTime(item.activatedAt)),
        el("button", {
          type: "button", className: "btn btn-small", text: "End",
          onclick: function () { endEmergency(item); },
        })
      ));
    });
  }

  // ---------- Actions ---------------------------------------------------------------

  function selectRoom(roomId) {
    state.roomId = roomId;
    storageSet("rqms.room", roomId === null ? "all" : String(roomId));
    render();
  }

  function announce(visit) {
    if (state.speak && window.Announcer) window.Announcer.announceCall(visit.queueCode, visit.roomName);
  }

  async function callNext(button) {
    const room = selectedRoom();
    if (!room) return;
    try {
      const reply = await ui.busy(button, function () { return api.post("/api/rooms/" + room.roomId + "/call-next"); });
      ui.toast(reply.visit.queueCode + " called to " + reply.visit.roomName + ".");
      announce(reply.visit);
      await load();
    } catch (error) {
      ui.errorToast(error);
      load();
    }
  }

  function askNote(visit, action) {
    const dialog = document.getElementById("noteDialog");
    const form = document.getElementById("noteForm");
    document.getElementById("noteTitle").textContent = ACTION_LABELS[action] + ": " + visit.queueCode;
    document.getElementById("noteHelp").textContent = NOTE_ACTIONS[action];
    const confirm = document.getElementById("noteConfirm");
    confirm.textContent = ACTION_LABELS[action];
    confirm.className = "btn " + (action === "cancel" ? "btn-danger" : "btn-primary");
    form.reset();
    return new Promise(function (resolve) {
      dialog.addEventListener("close", function handler() {
        dialog.removeEventListener("close", handler);
        resolve(dialog.returnValue === "ok" ? { note: form.elements.note.value.trim() || null } : null);
      });
      dialog.returnValue = "cancel";
      dialog.showModal();
    });
  }

  function askRoom(visit) {
    const dialog = document.getElementById("roomDialog");
    const select = document.getElementById("roomForm").elements.roomId;
    clear(select);
    state.catalog.rooms.forEach(function (room) {
      select.append(el("option", { value: String(room.roomId), text: room.roomName, selected: room.roomId === visit.roomId }));
    });
    return new Promise(function (resolve) {
      dialog.addEventListener("close", function handler() {
        dialog.removeEventListener("close", handler);
        resolve(dialog.returnValue === "ok" ? Number(select.value) : null);
      });
      dialog.returnValue = "cancel";
      dialog.showModal();
    });
  }

  async function runAction(visit, action, button) {
    try {
      if (action === "changeRoom") {
        const roomId = await askRoom(visit);
        if (!roomId || roomId === visit.roomId) return;
        const reply = await api.post("/api/visits/" + visit.visitId + "/room", { roomId: roomId });
        ui.toast(reply.visit.queueCode + " moved to " + reply.visit.roomName + ".");
        await load();
        return;
      }
      let payload = {};
      if (NOTE_ACTIONS[action]) {
        payload = await askNote(visit, action);
        if (!payload) return;
      }
      const reply = await ui.busy(button, function () {
        return api.post("/api/visits/" + visit.visitId + "/" + action, payload);
      });
      ui.toast(reply.visit.queueCode + " " + DONE_MESSAGES[action] + ".");
      if (action === "call" || action === "recall") announce(reply.visit);
      await load();
    } catch (error) {
      ui.errorToast(error);
      load();
    }
  }

  async function declareEmergency() {
    const ok = await ui.confirmAction(
      "Declare a department emergency?",
      "The display shows an emergency notice and waiting patients who agreed to SMS are told to expect delays. Emergency patients you register open a room emergency automatically.",
      "Declare emergency", true
    );
    if (!ok) return;
    try {
      const reply = await api.post("/api/emergencies", { roomId: null });
      ui.toast(reply.created ? "Department emergency declared." : "A department emergency is already open.", "warn");
      await load();
    } catch (error) {
      ui.errorToast(error);
    }
  }

  async function endEmergency(item) {
    const label = item.scope === "Department" ? "the department emergency" : "the emergency in " + item.roomName;
    if (!(await ui.confirmAction("End " + label + "?", "The emergency notice disappears from the display.", "End emergency"))) return;
    try {
      await api.post("/api/emergencies/" + item.emergencyId + "/end");
      ui.toast("Emergency ended.");
      await load();
    } catch (error) {
      ui.errorToast(error);
    }
  }

  // ---------- Registration ----------------------------------------------------------

  const registerDialog = document.getElementById("registerDialog");
  const registerForm = document.getElementById("registerForm");
  const registerError = document.getElementById("registerError");

  function bestRoomFor(serviceId) {
    // Rooms whose default exam matches; pick the one with the shortest line.
    const rooms = state.catalog.rooms.filter(function (room) { return room.defaultServiceId === serviceId; });
    if (!rooms.length) return null;
    const waiting = {};
    (state.board ? state.board.rooms : []).forEach(function (room) { waiting[room.roomId] = room.waitingCount; });
    rooms.sort(function (a, b) { return (waiting[a.roomId] || 0) - (waiting[b.roomId] || 0); });
    return rooms[0].roomId;
  }

  function fillRegisterOptions() {
    const services = registerForm.elements.serviceId;
    const rooms = registerForm.elements.roomId;
    const reasons = registerForm.elements.priorityReason;
    clear(services); clear(rooms); clear(reasons);
    state.catalog.services.forEach(function (service) {
      services.append(el("option", { value: String(service.serviceId), text: service.serviceName }));
    });
    state.catalog.rooms.forEach(function (room) {
      rooms.append(el("option", { value: String(room.roomId), text: room.roomName }));
    });
    state.catalog.priorityReasons.forEach(function (reason) {
      reasons.append(el("option", { value: reason, text: reason }));
    });
    const room = selectedRoom();
    const roomInfo = room && state.catalog.rooms.find(function (r) { return r.roomId === room.roomId; });
    if (roomInfo && roomInfo.defaultServiceId) services.value = String(roomInfo.defaultServiceId);
    syncRoomToService(room ? room.roomId : null);
  }

  function syncRoomToService(preferredRoomId) {
    const serviceId = Number(registerForm.elements.serviceId.value);
    const preferred = state.catalog.rooms.find(function (r) { return r.roomId === preferredRoomId && r.defaultServiceId === serviceId; });
    const roomId = preferred ? preferred.roomId : bestRoomFor(serviceId);
    if (roomId) registerForm.elements.roomId.value = String(roomId);
  }

  function syncPriority() {
    document.getElementById("reasonField").hidden = registerForm.elements.priority.value !== "Priority";
  }

  async function openRegister() {
    try {
      await loadCatalog();
    } catch (error) {
      ui.errorToast(error);
      return;
    }
    registerForm.reset();
    ui.showFieldError(registerForm, null, registerError);
    fillRegisterOptions();
    syncPriority();
    registerDialog.showModal();
    registerForm.elements.patientName.focus();
  }

  registerForm.elements.serviceId.addEventListener("change", function () { syncRoomToService(null); });
  registerForm.elements.priority.addEventListener("change", syncPriority);

  registerForm.addEventListener("submit", async function (event) {
    if (event.submitter && event.submitter.value !== "register") return;
    event.preventDefault();
    const f = registerForm.elements;
    const payload = {
      patientName: f.patientName.value,
      birthDate: f.birthDate.value,
      serviceId: Number(f.serviceId.value),
      roomId: Number(f.roomId.value),
      priority: f.priority.value,
      priorityReason: f.priority.value === "Priority" ? f.priorityReason.value : "",
      mobileNo: f.mobileNo.value,
      smsOptIn: f.smsOptIn.checked,
    };
    // Open the print window now (inside the click) so pop-up blockers allow it.
    const printWindow = ui.openPrintWindow("about:blank");
    try {
      const reply = await ui.busy(event.submitter, function () { return api.post("/api/visits", payload); });
      registerDialog.close("done");
      if (printWindow) printWindow.location.href = reply.ticketUrl;
      ui.toast(reply.visit.queueCode + " registered for " + reply.visit.roomName + ". Printing the ticket.");
      if (reply.visit.priority === "Emergency") ui.toast("Emergency case opened for " + reply.visit.roomName + ".", "warn");
      await load();
    } catch (error) {
      if (printWindow) printWindow.close();
      ui.showFieldError(registerForm, error, registerError);
    }
  });

  // ---------- Start -----------------------------------------------------------------

  document.getElementById("registerButton").addEventListener("click", openRegister);
  document.getElementById("declareEmergency").addEventListener("click", declareEmergency);
  nodes.speakToggle.checked = storageGet("rqms.speak") === "1";
  state.speak = nodes.speakToggle.checked;
  nodes.speakToggle.addEventListener("change", function () {
    state.speak = nodes.speakToggle.checked;
    storageSet("rqms.speak", state.speak ? "1" : "0");
    if (state.speak && window.Announcer) window.Announcer.unlock();
  });
  const savedRoom = storageGet("rqms.room");
  state.roomId = savedRoom && savedRoom !== "all" ? Number(savedRoom) : null;

  loadCatalog().catch(ui.errorToast);
  ui.poll(load, 5000);
})();
