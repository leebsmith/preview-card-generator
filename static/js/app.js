/**
 * @file Alpine.js CSP-build application shell: GIS sign-in, session bootstrap,
 * hash routing, mobile drawer, account slug copy, sign-out, and 401/403
 * handling. All component helpers use Alpine.data()/Alpine.store() with no
 * inline JavaScript expressions.
 */

(function () {
  "use strict";

  const VALID_ROUTES = ["#/cards", "#/card-art", "#/staging", "#/account"];
  const DEFAULT_ROUTE = "#/cards";
  const RETURN_HASH_KEY = "ograph-return-hash";
  const SESSION_EXPIRED_MESSAGE =
    "Your session expired — sign in again to continue. Unsaved form entries were not kept.";
  const CSRF_ERROR_MESSAGE =
    "Your session could not be verified for this action. Please reload and try again.";
  const NOT_AUTHORIZED_MESSAGE =
    "This Google account is not authorized to access this app.";
  const TOKEN_INVALID_MESSAGE =
    "Your Google sign-in token could not be verified. Please try again.";
  const SERVICE_UNAVAILABLE_MESSAGE =
    "Google sign-in is temporarily unavailable. Please try again.";
  const GENERIC_SIGN_IN_ERROR = "Sign-in failed. Please try again.";
  const GENERIC_ACTION_ERROR = "The action could not be completed. Please try again.";
  const COPY_FALLBACK_MESSAGE =
    "Clipboard access failed. Select and copy the namespace slug manually.";

  document.addEventListener("alpine:init", function () {
    /**
     * Shared session/route store exposed through Alpine.store().
     *
     * @type {{authenticated: boolean, user: Object|null, csrfToken: string, route: string}}
     */
    Alpine.store("ographSession", {
      authenticated: false,
      user: null,
      csrfToken: "",
      route: DEFAULT_ROUTE,
    });

    /**
     * Root application component registered with Alpine.data().
     *
     * @returns {Object} Reactive component state and zero-argument methods.
     */
    Alpine.data("appShell", function () {
      return {
        isLanding: true,
        isAuthenticated: false,
        email: "",
        namespaceSlug: "",
        namespaceUrlPrefix: "",
        allowlistStatus: "",
        identityDesktop: "",
        identityMobile: "",
        route: DEFAULT_ROUTE,
        routeIsCards: true,
        routeIsCardArt: false,
        routeIsStaging: false,
        routeIsAccount: false,
        navCardsActive: true,
        navCardArtActive: false,
        navStagingActive: false,
        navAccountActive: false,
        drawerOpen: false,
        drawerExpanded: "false",
        hasAuthAlert: false,
        authAlert: "",
        hasAuthStatus: false,
        authStatus: "",
        copyFallbackVisible: false,
        copyError: "",
        busy: false,
        csrfToken: "",
        googleClientId: "",
        gisReady: false,

        /**
         * Initialize listeners and load public config plus session bootstrap.
         */
        init: function () {
          const self = this;
          window.addEventListener("hashchange", function () {
            self.applyRoute(self.validRoute(window.location.hash));
            self.closeDrawer();
          });
          document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && self.drawerOpen) {
              self.dismissDrawer();
            }
          });
          this.applyRoute(this.validRoute(window.location.hash));
          this.loadConfigAndSession();
        },

        /**
         * Fetch public GIS config and current session state.
         */
        loadConfigAndSession: async function () {
          try {
            const configResult = await window.ographApi.getJson("/api/config");
            if (configResult.ok && configResult.body && configResult.body.google_client_id) {
              this.googleClientId = configResult.body.google_client_id;
            }
          } catch (error) {
            this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
          }
          try {
            const sessionResult = await window.ographApi.getJson("/api/session");
            if (sessionResult.ok && sessionResult.body && sessionResult.body.authenticated) {
              this.applySession(sessionResult.body, false);
            } else {
              this.showLanding();
            }
          } catch (error) {
            this.showLanding();
            this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
          }
          this.initializeGis();
        },

        /**
         * Initialize the GIS sign-in button when a client ID is available.
         */
        initializeGis: function () {
          const self = this;
          if (!this.googleClientId || !window.ographGis) {
            if (!this.isAuthenticated && !this.hasAuthAlert) {
              this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
            }
            return;
          }
          if (window.ographGis && this.gisReady && !this.isAuthenticated) {
            try {
              window.ographGis.retryRender();
              return;
            } catch (error) {
              /* Fall through to full initialization. */
            }
          }
          window.ographGis.init(
            this.googleClientId,
            function (credential) {
              self.handleCredential(credential);
            },
            function () {
              self.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
            }
          );
          this.gisReady = true;
        },

        /**
         * Submit a GIS credential to the backend sign-in endpoint.
         *
         * @param {string} credential - Encoded Google ID token.
         */
        handleCredential: async function (credential) {
          if (this.busy) {
            return;
          }
          this.busy = true;
          this.clearAuthAlert();
          this.setAuthStatus("Signing in…");
          try {
            const result = await window.ographApi.postJson(
              "/api/auth/google",
              { credential: credential },
              null
            );
            if (result.ok && result.body && result.body.authenticated) {
              this.authStatus = "";
              this.hasAuthStatus = false;
              this.applySession(result.body, true);
            } else {
              this.handleSignInFailure(result);
            }
          } catch (error) {
            this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
          } finally {
            this.busy = false;
            this.authStatus = "";
            this.hasAuthStatus = false;
          }
        },

        /**
         * Map sign-in API failures to distinct user-facing messages.
         *
         * @param {{ok: boolean, status: number, body: Object}} result - API result.
         */
        handleSignInFailure: function (result) {
          const code = result.body && result.body.error ? result.body.error.code : "";
          if (code === "not_authorized") {
            this.setAuthAlert(NOT_AUTHORIZED_MESSAGE);
          } else if (code === "google_token_invalid") {
            this.setAuthAlert(TOKEN_INVALID_MESSAGE);
          } else if (code === "google_service_unavailable" || code === "onboarding_failed") {
            this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
          } else if (code === "namespace_invalid") {
            this.setAuthAlert("Namespace setup failed. Please contact the administrator.");
          } else {
            this.setAuthAlert(GENERIC_SIGN_IN_ERROR);
          }
        },

        /**
         * Apply authenticated session details and choose the landing route.
         *
         * @param {Object} session - Session response body.
         * @param {boolean} fromSignIn - Whether this came from a fresh sign-in.
         */
        applySession: function (session, fromSignIn) {
          const user = session.user || {};
          this.isLanding = false;
          this.isAuthenticated = true;
          this.email = user.email || "";
          this.namespaceSlug = user.namespace_slug || "";
          this.namespaceUrlPrefix = user.namespace_url_prefix || "";
          this.allowlistStatus = user.allowlist_active ? "Active" : "Inactive";
          this.identityDesktop = this.namespaceSlug
            ? this.email + " · " + this.namespaceSlug
            : this.email;
          this.identityMobile = this.namespaceSlug;
          this.csrfToken = session.csrf_token || "";
          this.copyFallbackVisible = false;
          this.copyError = "";
          this.clearAuthAlert();

          let route = DEFAULT_ROUTE;
          if (fromSignIn) {
            const saved = this.takeSavedHash();
            if (saved) {
              route = saved;
            } else if (VALID_ROUTES.indexOf(window.location.hash) !== -1) {
              route = window.location.hash;
            }
          } else {
            route = this.validRoute(window.location.hash);
          }
          this.applyRoute(route);
          if (fromSignIn) {
            window.history.replaceState(null, "", "/" + route);
          }
          this.syncStore();
        },

        /**
         * Return the UI to the unauthenticated landing view.
         */
        showLanding: function () {
          this.isLanding = true;
          this.isAuthenticated = false;
          this.email = "";
          this.namespaceSlug = "";
          this.namespaceUrlPrefix = "";
          this.allowlistStatus = "";
          this.identityDesktop = "";
          this.identityMobile = "";
          this.csrfToken = "";
          this.drawerOpen = false;
          this.drawerExpanded = "false";
          this.applyRoute(DEFAULT_ROUTE);
          this.syncStore();
        },

        /**
         * Persist shared session state into the Alpine store.
         */
        syncStore: function () {
          if (this.$store && this.$store.ographSession) {
            this.$store.ographSession.authenticated = this.isAuthenticated;
            this.$store.ographSession.user = this.isAuthenticated
              ? {
                  email: this.email,
                  namespace_slug: this.namespaceSlug,
                }
              : null;
            this.$store.ographSession.csrfToken = this.csrfToken;
            this.$store.ographSession.route = this.route;
          }
        },

        /**
         * Validate a hash route against the allowed authenticated routes.
         *
         * @param {string} hash - Candidate hash value.
         * @returns {string} A valid route hash.
         */
        validRoute: function (hash) {
          return VALID_ROUTES.indexOf(hash) === -1 ? DEFAULT_ROUTE : hash;
        },

        /**
         * Pop a saved post-sign-in return hash from sessionStorage when valid.
         *
         * @returns {string|null} Valid stored hash route or null.
         */
        takeSavedHash: function () {
          let saved = null;
          try {
            saved = window.sessionStorage.getItem(RETURN_HASH_KEY);
            window.sessionStorage.removeItem(RETURN_HASH_KEY);
          } catch (error) {
            return null;
          }
          return saved && VALID_ROUTES.indexOf(saved) !== -1 ? saved : null;
        },

        /**
         * Apply a route hash to reactive view flags and the current address.
         *
         * @param {string} hash - Validated route hash.
         */
        applyRoute: function (hash) {
          this.route = hash;
          this.routeIsCards = hash === "#/cards";
          this.routeIsCardArt = hash === "#/card-art";
          this.routeIsStaging = hash === "#/staging";
          this.routeIsAccount = hash === "#/account";
          this.navCardsActive = this.routeIsCards;
          this.navCardArtActive = this.routeIsCardArt;
          this.navStagingActive = this.routeIsStaging;
          this.navAccountActive = this.routeIsAccount;
          this.syncStore();
        },

        /**
         * Toggle the mobile navigation drawer.
         */
        toggleDrawer: function () {
          this.drawerOpen = !this.drawerOpen;
          this.drawerExpanded = this.drawerOpen ? "true" : "false";
        },

        /**
         * Close the mobile navigation drawer after navigation.
         */
        closeDrawer: function () {
          this.drawerOpen = false;
          this.drawerExpanded = "false";
        },

        /**
         * Close the mobile navigation drawer and restore focus to its trigger.
         */
        dismissDrawer: function () {
          this.drawerOpen = false;
          this.drawerExpanded = "false";
          const trigger = document.getElementById("nav-toggle");
          if (trigger) {
            trigger.focus();
          }
        },

        /**
         * Clear the current auth alert.
         */
        clearAuthAlert: function () {
          this.hasAuthAlert = false;
          this.authAlert = "";
        },

        /**
         * Set an error/alert message.
         *
         * @param {string} message - User-facing message.
         */
        setAuthAlert: function (message) {
          this.authAlert = message;
          this.hasAuthAlert = true;
        },

        /**
         * Set a polite non-error status message.
         *
         * @param {string} message - Status text.
         */
        setAuthStatus: function (message) {
          this.authStatus = message;
          this.hasAuthStatus = Boolean(message);
        },

        /**
         * Retry GIS initialization after a load or sign-in failure.
         */
        retrySignIn: function () {
          this.clearAuthAlert();
          this.gisReady = false;
          this.initializeGis();
        },

        /**
         * Handle a sign-out request and clear local state on success.
         */
        signOut: async function () {
          if (this.busy) {
            return;
          }
          this.busy = true;
          if (window.ographGis) {
            window.ographGis.disableAutoSelect();
          }
          try {
            const result = await window.ographApi.postJson(
              "/api/auth/signout",
              null,
              this.csrfToken
            );
            if (result.ok || result.status === 401) {
              this.clearSavedHash();
              this.clearAuthAlert();
              this.setAuthStatus("");
              this.showLanding();
              window.history.replaceState(null, "", "/");
            } else if (
              result.status === 403 &&
              result.body &&
              result.body.error &&
              result.body.error.code === "csrf_failed"
            ) {
              this.setAuthAlert(CSRF_ERROR_MESSAGE);
            } else {
              this.setAuthAlert(GENERIC_ACTION_ERROR);
            }
          } catch (error) {
            this.setAuthAlert(GENERIC_ACTION_ERROR);
          } finally {
            this.busy = false;
          }
        },

        /**
         * Save the current valid hash before a 401 redirect to the landing page.
         */
        saveCurrentHash: function () {
          try {
            const valid = this.validRoute(window.location.hash);
            window.sessionStorage.setItem(RETURN_HASH_KEY, valid);
          } catch (error) {
            /* Best-effort return-route storage. */
          }
        },

        /**
         * Remove any saved return hash from sessionStorage.
         */
        clearSavedHash: function () {
          try {
            window.sessionStorage.removeItem(RETURN_HASH_KEY);
          } catch (error) {
            /* Best-effort cleanup. */
          }
        },

        /**
         * Handle a session-expired API response: clear state, store hash, 401 UI.
         */
        handleSessionExpired: function () {
          if (this.isAuthenticated) {
            this.saveCurrentHash();
          }
          this.clearAuthAlert();
          this.showLanding();
          this.setAuthAlert(SESSION_EXPIRED_MESSAGE);
          window.history.replaceState(null, "", "/");
        },

        /**
         * Handle an API result with common 401/403 semantics.
         *
         * @param {{ok: boolean, status: number, body: Object}} result - API result.
         * @returns {boolean} True when the result was handled as auth/CSRF failure.
         */
        handleCommonApiFailure: function (result) {
          if (result.status === 401) {
            this.handleSessionExpired();
            return true;
          }
          if (
            result.status === 403 &&
            result.body &&
            result.body.error &&
            result.body.error.code === "csrf_failed"
          ) {
            this.setAuthAlert(CSRF_ERROR_MESSAGE);
            return true;
          }
          return false;
        },

        /**
         * Copy the namespace slug to the clipboard with explicit fallback.
         */
        copyNamespaceSlug: async function () {
          this.copyFallbackVisible = false;
          this.copyError = "";
          if (!navigator.clipboard || !navigator.clipboard.writeText) {
            this.copyFallbackVisible = true;
            this.copyError = COPY_FALLBACK_MESSAGE;
            return;
          }
          try {
            await navigator.clipboard.writeText(this.namespaceSlug);
            this.setAuthStatus("Copied namespace slug.");
          } catch (error) {
            this.copyFallbackVisible = true;
            this.copyError = COPY_FALLBACK_MESSAGE;
            this.setAuthStatus("");
          }
        },
      };
    });
  });
})();
