/**
 * @file Same-origin JSON API client with CSRF header support and standard
 * error-envelope parsing. All state mutations use credentials: same-origin.
 */

(function () {
  "use strict";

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
   * Perform a GET request returning parsed JSON.
   *
   * @param {string} path - Request path.
   * @returns {Promise<{ok: boolean, status: number, body: Object}>} Parsed result.
   * @throws {Error} On network failure.
   */
  async function getJson(path) {
    return fetchJson(path, {
      method: "GET",
      credentials: "same-origin",
      headers: { Accept: "application/json" },
    });
  }

  /**
   * Perform a JSON POST request, optionally attaching the CSRF header.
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
    return fetchJson(path, options);
  }

  window.ographApi = {
    fetchJson: fetchJson,
    getJson: getJson,
    postJson: postJson,
  };
})();
