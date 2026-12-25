/**
 * @file Same-origin JSON API client with CSRF header support, multipart form
 * upload helper, shared 401/403 auth-failure handling for protected requests,
 * and standard error-envelope parsing. All requests use credentials:
 * same-origin.
 */

(function () {
  "use strict";

  let authFailureHandler = null;

  /**
   * Register a handler for 401 and 403 csrf_failed protected API results.
   *
   * The handler's return value is ignored.
   *
   * @param {function(Object): void} handler - Callback receiving the result.
   */
  function setAuthFailureHandler(handler) {
    authFailureHandler = handler;
  }

  /**
   * Return whether an API result represents an expired session or CSRF error.
   *
   * @param {{ok: boolean, status: number, body: Object}} result - API result.
   * @returns {boolean} True for 401 or 403 csrf_failed results.
   */
  function isAuthFailure(result) {
    if (!result || typeof result.status !== "number") {
      return false;
    }
    const code = result.body && result.body.error ? result.body.error.code : "";
    return result.status === 401 || (result.status === 403 && code === "csrf_failed");
  }

  /**
   * Notify the registered auth-failure handler for 401/CSRF responses.
   *
   * @param {{ok: boolean, status: number, body: Object}} result - API result.
   * @returns {{ok: boolean, status: number, body: Object}} The same result.
   */
  function notifyAuthFailure(result) {
    if (isAuthFailure(result) && typeof authFailureHandler === "function") {
      authFailureHandler(result);
    }
    return result;
  }

  /**
   * Return whether a request path should skip automatic auth-failure handling.
   *
   * Auth endpoints have contextual sign-in/sign-out failure UX and are handled
   * by the app shell.
   *
   * @param {string} path - Request path.
   * @returns {boolean} True for /api/auth/* paths.
   */
  function isAuthEndpoint(path) {
    return typeof path === "string" && path.indexOf("/api/auth/") === 0;
  }

  /**
   * Parse a fetch Response into the standard API result shape.
   *
   * @param {Response} response - Fetch response.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   */
  async function parseResponse(response) {
    const text = await response.text();
    let body = {};
    if (text) {
      try {
        body = JSON.parse(text);
      } catch (error) {
        body = {};
      }
    }
    return { ok: response.ok, status: response.status, body: body };
  }

  /**
   * Fetch JSON from an API path.
   *
   * @param {string} path - Request path on the current origin.
   * @param {RequestInit} options - Fetch options.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   * @throws {Error} On network failure.
   */
  async function fetchJson(path, options) {
    const response = await fetch(path, options);
    return parseResponse(response);
  }

  /**
   * Perform a GET request returning parsed JSON and auto-handle auth failures.
   *
   * @param {string} path - Request path.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   * @throws {Error} On network failure.
   */
  async function getJson(path) {
    const result = await fetchJson(path, {
      method: "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
    return isAuthEndpoint(path) ? result : notifyAuthFailure(result);
  }

  /**
   * Perform a JSON POST request, optionally attaching the CSRF header.
   *
   * Protected endpoints auto-notify the shared 401/403 auth-failure handler;
   * /api/auth/* endpoints return results for context-specific sign-in/out UX.
   *
   * @param {string} path - Request path.
   * @param {Object|null} body - JSON payload or null for an empty body.
   * @param {string|null} csrfToken - Per-session CSRF token, if known.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   * @throws {Error} On network failure.
   */
  async function postJson(path, body, csrfToken) {
    const headers = { Accept: "application/json" };
    const options = {
      method: "POST",
      credentials: "same-origin",
      headers: headers,
    };
    if (body !== null && body !== undefined) {
      headers["Content-Type"] = "application/json";
      options.body = JSON.stringify(body);
    }
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    const result = await fetchJson(path, options);
    return isAuthEndpoint(path) ? result : notifyAuthFailure(result);
  }

  /**
   * Perform a multipart form POST with CSRF header and shared 401/403 handling.
   *
   * Does not set Content-Type so the browser supplies the multipart boundary.
   * Calls the registered auth-failure hook for 401 (session-expired redirect
   * and amber banner) and 403 csrf_failed (in-place alert, session retained).
   *
   * @param {string} path - Request path.
   * @param {FormData} formData - Multipart form payload.
   * @param {string|null} csrfToken - Per-session CSRF token, if known.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   * @throws {Error} On network failure.
   */
  async function postForm(path, formData, csrfToken) {
    const headers = { Accept: "application/json" };
    if (csrfToken) {
      headers["X-CSRF-Token"] = csrfToken;
    }
    const result = await fetchJson(path, {
      method: "POST",
      credentials: "same-origin",
      headers: headers,
      body: formData,
    });
    return notifyAuthFailure(result);
  }

  window.ographApi = {
    fetchJson: fetchJson,
    getJson: getJson,
    postJson: postJson,
    postForm: postForm,
    setAuthFailureHandler: setAuthFailureHandler,
    isAuthFailure: isAuthFailure,
  };
})();
