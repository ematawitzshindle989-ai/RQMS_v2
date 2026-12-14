/* RQMS v2: waiting-area display. Shows queue numbers only and speaks each new call. */
(function () {
  "use strict";

  const signs = document.getElementById("signs");
  const alarm = document.getElementById("alarm");
  const serviceStatuses = document.getElementById("serviceStatuses");
  const upcomingQueues = document.getElementById("upcomingQueues");
  const upcomingEmpty = document.getElementById("upcomingEmpty");
  const connection = document.getElementById("connection");
  const overlay = document.getElementById("startOverlay");
  const seen = new Set();
  let firstLoad = true;

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  function clock() {
    const text = new Date().toLocaleTimeString("en-PH", { hour: "numeric", minute: "2-digit" });
    const date = new Date().toLocaleDateString("en-PH", { year: "numeric", month: "long", day: "numeric" });
    document.querySelectorAll("[data-clock]").forEach(function (n) { n.textContent = text; });
    document.querySelectorAll("[data-date]").forEach(function (n) { n.textContent = date; });
  }

  function renderAlarm(emergency) {
    const notices = [];
    if (emergency.department) {
      notices.push(node("p", "department-alert", "Department-wide emergency in progress. Waiting times may be longer."));
    }
    emergency.services.forEach(function (service) {
      const count = service.activeCases === 1 ? "1 active case" : service.activeCases + " active cases";
      const location = service.roomNames.length ? " (" + service.roomNames.join(", ") + ")" : "";
      const notice = node("section", "service-alert");
      notice.append(
        node("strong", null, service.serviceName + " service — Emergency in progress" + location),
        node("p", null, "Emergency care is underway (" + count + "). Waiting times for this service may be extended.")
      );
      notices.push(notice);
    });
    alarm.replaceChildren.apply(alarm, notices);
    alarm.hidden = notices.length === 0;
  }

  function renderServiceStatuses(statuses) {
    const fragment = document.createDocumentFragment();
    statuses.forEach(function (service) {
      const item = node("li", "status-row");
      const badge = node("strong", "status-badge", service.status);
      badge.dataset.status = service.status;
      item.append(
        node("span", null, service.serviceName),
        badge
      );
      fragment.append(item);
    });
    serviceStatuses.replaceChildren(fragment);
  }

  function renderUpcoming(queues) {
    const fragment = document.createDocumentFragment();
    queues.forEach(function (queue) {
      const group = node("section", "upcoming-queue");
      group.append(node("h3", null, queue.roomName));
      const table = node("table");
      const header = node("tr");
      ["Queue number", "Service", "Position"].forEach(function (label) {
        header.append(node("th", null, label));
      });
      const thead = node("thead");
      thead.append(header);
      const tbody = node("tbody");
      queue.patients.forEach(function (patient) {
        const row = node("tr");
        row.append(
          node("td", "upcoming-code", patient.queueCode),
          node("td", null, patient.serviceName),
          node("td", "upcoming-position", String(patient.position))
        );
        tbody.append(row);
      });
      table.append(thead, tbody);
      group.append(table);
      fragment.append(group);
    });
    upcomingQueues.replaceChildren(fragment);
    upcomingEmpty.hidden = queues.length !== 0;
  }

  function render(data) {
    const fragment = document.createDocumentFragment();
    data.rooms.forEach(function (room) {
      const sign = node("section", "sign");
      sign.dataset.room = room.roomId;
      sign.setAttribute("aria-label", room.roomName);
      if (room.nowServing) sign.classList.add("is-active");
      if (room.emergency) sign.classList.add("is-emergency");
      sign.append(node("h2", null, room.roomName));
      sign.append(node("p", "label", "Now serving"));
      sign.append(node("p", "code" + (room.nowServing ? "" : " is-empty"), room.nowServing ? room.nowServing.queueCode : "\u2014"));
      const next = node("p", "next");
      if (room.next.length) {
        next.append(node("span", null, "Next: "), document.createTextNode(room.next.join("   ")));
      } else {
        next.append(node("span", null, "No one waiting"));
      }
      sign.append(next);
      if (room.emergency) sign.append(node("p", "room-alert", "Emergency case in progress"));
      fragment.append(sign);
    });
    signs.replaceChildren(fragment);
  }

  function announceNew(data) {
    const serverTime = new Date(data.serverTime).getTime();
    data.rooms.forEach(function (room) {
      const current = room.nowServing;
      if (!current || seen.has(current.announceKey)) return;
      seen.add(current.announceKey);
      const calledAt = new Date(current.lastCalledAt).getTime();
      const fresh = !firstLoad || serverTime - calledAt < 15000;
      if (!fresh || current.status !== "Called") return;
      const sign = signs.querySelector('[data-room="' + room.roomId + '"]');
      if (sign) {
        sign.classList.add("is-calling");
        setTimeout(function () { sign.classList.remove("is-calling"); }, 6500);
      }
      window.Announcer.announceCall(current.queueCode, room.roomName);
    });
    firstLoad = false;
  }

  async function refresh() {
    try {
      const response = await fetch("/api/display", { headers: { Accept: "application/json" }, cache: "no-store" });
      if (!response.ok) throw new Error("HTTP " + response.status);
      const data = await response.json();
      render(data);
      renderAlarm(data.emergency);
      renderServiceStatuses(data.serviceStatuses);
      renderUpcoming(data.waitingQueues);
      announceNew(data);
      connection.textContent = "";
      connection.className = "";
    } catch (error) {
      connection.textContent = "Reconnecting to the queue server...";
      connection.className = "offline";
    } finally {
      setTimeout(refresh, 3000);
    }
  }

  function start() {
    window.Announcer.unlock();
    overlay.hidden = true;
    refresh();
  }

  clock();
  setInterval(clock, 15000);
  document.getElementById("startButton").addEventListener("click", start);
  if (new URLSearchParams(window.location.search).get("autostart") === "1") start();
})();
