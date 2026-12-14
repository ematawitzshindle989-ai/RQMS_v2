/* RQMS v2: change password */
(function () {
  "use strict";
  const form = document.getElementById("passwordForm");
  const message = document.getElementById("passwordMessage");

  form.addEventListener("submit", async function (event) {
    event.preventDefault();
    const data = {
      currentPassword: form.elements.currentPassword.value,
      newPassword: form.elements.newPassword.value,
    };
    if (data.newPassword !== form.elements.repeatPassword.value) {
      ui.showFieldError(form, { message: "The new passwords do not match.", field: "repeatPassword" }, message);
      return;
    }
    try {
      const reply = await ui.busy(form.querySelector("button[type=submit]"), function () {
        return api.post("/api/account/password", data);
      });
      ui.toast("Password changed.");
      window.location.assign(reply.next || "/dashboard");
    } catch (error) {
      ui.showFieldError(form, error, message);
    }
  });
})();
