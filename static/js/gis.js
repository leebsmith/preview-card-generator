/**
 * @file Google Identity Services loader and fixed-style sign-in button bridge.
 * Loads the GIS client from Google, renders the unmodified GIS iframe button,
 * and exposes disableAutoSelect for sign-out.
 */

(function () {
  "use strict";

  const GIS_SCRIPT_URL = "https://accounts.google.com/gsi/client";
  let scriptPromise = null;
  let initialized = false;

  /**
   * Load the Google Identity Services client script once.
   *
   * @returns {Promise<void>} Resolves when the GIS API is available.
   * @throws {Error} When the script cannot be loaded.
   */
  function loadGoogleScript() {
    if (window.google && window.google.accounts && window.google.accounts.id) {
      return Promise.resolve();
    }
    if (scriptPromise) {
      return scriptPromise;
    }
    scriptPromise = new Promise(function (resolve, reject) {
      const script = document.createElement("script");
      script.src = GIS_SCRIPT_URL;
      script.async = true;
      script.defer = true;
      script.onload = function () {
        resolve();
      };
      script.onerror = function () {
        scriptPromise = null;
        reject(new Error("Unable to load Google Identity Services."));
      };
      document.head.appendChild(script);
    });
    return scriptPromise;
  }

  /**
   * Render the standard fixed-style Google sign-in button into the container.
   *
   * @throws {Error} When GIS is not initialized or the container is missing.
   */
  function renderButton() {
    const container = document.getElementById("gis-signin-container");
    if (!container) {
      throw new Error("GIS sign-in container is missing.");
    }
    if (!window.google || !window.google.accounts || !window.google.accounts.id) {
      throw new Error("Google Identity Services is not available.");
    }
    container.replaceChildren();
    window.google.accounts.id.renderButton(container, {
      theme: "outline",
      size: "large",
      text: "signin_with",
      shape: "rectangular",
    });
  }

  /**
   * Initialize GIS and render the button.
   *
   * @param {string} clientId - Public Google OAuth Web Client ID.
   * @param {function(string): void} onCredential - Callback receiving the ID token.
   * @param {function(Error): void} onError - Callback receiving load/init errors.
   * @returns {Promise<void>} Resolves after the button is rendered or onError runs.
   */
  async function init(clientId, onCredential, onError) {
    try {
      await loadGoogleScript();
      if (!window.google || !window.google.accounts || !window.google.accounts.id) {
        throw new Error("Google Identity Services is unavailable.");
      }
      window.google.accounts.id.initialize({
        client_id: clientId,
        callback: function (response) {
          onCredential(response.credential);
        },
      });
      initialized = true;
      renderButton();
    } catch (error) {
      if (onError) {
        onError(error);
      }
    }
  }

  /**
   * Re-render the sign-in button after a user retry.
   *
   * @throws {Error} When GIS has not been initialized or rendering fails.
   */
  function retryRender() {
    if (!initialized) {
      throw new Error("Google Identity Services is not initialized.");
    }
    renderButton();
  }

  /**
   * Ask GIS not to automatically sign the user back in after sign-out.
   */
  function disableAutoSelect() {
    try {
      if (
        window.google &&
        window.google.accounts &&
        window.google.accounts.id &&
        typeof window.google.accounts.id.disableAutoSelect === "function"
      ) {
        window.google.accounts.id.disableAutoSelect();
      }
    } catch (error) {
      /* Best-effort browser-side hint; sign-out still proceeds. */
    }
  }

  window.ographGis = {
    init: init,
    retryRender: retryRender,
    disableAutoSelect: disableAutoSelect,
  };
})();
