/* RQMS v2: small fetch wrapper. Sends the CSRF token on every change and
   turns error replies into ApiError with a readable message. */
(function () {
  "use strict";

  class ApiError extends Error {
    constructor(message, status, data) {
      super(message);
      this.status = status;
      this.data = data || {};
      this.field = this.data.field || null;
    }
  }

  function csrfToken() {
    const meta = document.querySelector('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  }

  function setCsrfToken(token) {
    const meta = document.querySelector('meta[name="csrf-token"]');
    if (meta && token) meta.setAttribute("content", token);
  }

  async function request(method, url, body) {
    const options = { method: method, credentials: "same-origin", headers: { Accept: "application/json" } };
    if (method !== "GET") {
      options.headers["Content-Type"] = "application/json";
      options.headers["X-CSRF-Token"] = csrfToken();
      options.body = JSON.stringify(body || {});
    }
    let response;
    try {
      response = await fetch(url, options);
    } catch (networkError) {
      throw new ApiError("Cannot reach the RQMS server. Check the network cable or Wi-Fi and that app.py is running.", 0);
    }
    let data = {};
    try {
      data = await response.json();
    } catch (parseError) {
      data = {};
    }
    if (response.status === 401 && url !== "/api/login") {
      window.location.assign("/");
      throw new ApiError(data.message || "Please log in again.", 401, data);
    }
    if (response.status === 403 && data.code === "password_change_required") {
      window.location.assign("/change-password");
      throw new ApiError(data.message, 403, data);
    }
    if (!response.ok || data.success === false) {
      throw new ApiError(data.message || "The request failed (" + response.status + ").", response.status, data);
    }
    return data;
  }

  window.api = {
    ApiError: ApiError,
    setCsrfToken: setCsrfToken,
    get: function (url) { return request("GET", url); },
    post: function (url, body) { return request("POST", url, body); },
    put: function (url, body) { return request("PUT", url, body); },
    del: function (url) { return request("DELETE", url); },
  };
})();
