/* RQMS v2: login page */
(function () {
  "use strict";
  const form = document.getElementById("loginForm");
  const message = document.getElementById("loginMessage");

  if (new URLSearchParams(window.location.search).has("expired")) {
    message.textContent = "Your session ended. Please log in again.";
  }

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const button = form.querySelector("button[type=submit]");
    const username = form.elements.username.value.trim();
    const password = form.elements.password.value;
    if (!username || !password) {
      message.textContent = "Enter your username and password.";
      return;
    }
    button.disabled = true;
    message.textContent = "";
    try {
      const reply = await window.api.post("/api/login", { username: username, password: password });
      window.location.assign(reply.next || "/dashboard");
    } catch (error) {
      message.textContent = error.message;
      form.elements.password.value = "";
      form.elements.password.focus();
      button.disabled = false;
    }
  });
})();
