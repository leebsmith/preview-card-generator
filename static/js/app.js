/**
 * @file Thin Alpine.js CSP-build application shell: GIS sign-in, session
 * bootstrap, hash routing, mobile drawer, sign-out, shared 401/403 handling,
 * and route event dispatch for per-view components.
 */

(function () {
  "use strict";

  const VALID_ROUTES = ["#/cards", "#/card-art", "#/staging", "#/account"];
  const DEFAULT_ROUTE = "#/cards";
  const RETURN_HASH_KEY = "ograph-return-hash";
  const ACCOUNT_DELETE_NOTICE_KEY = "ograph-account-deleted-notice";
  const ACCOUNT_DELETED_MESSAGE = "Namespace and all files deleted";
  const ACCOUNT_DELETED_PURGE_WARNING =
    "Your namespace and files were deleted, but the best-effort Cloudflare cache purge failed. Cached copies may remain until they expire.";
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
  const NAMESPACE_REQUIRED_MESSAGE = "Enter a namespace slug to continue.";
  const NAMESPACE_TAKEN_MESSAGE = "That namespace is already in use. Choose another.";
  const INVALID_NAMESPACE_MESSAGE = "Namespace must use lowercase letters, numbers, and hyphens.";
  const NAMESPACE_CONFLICT_MESSAGE = "Namespace setup conflict. Please contact the administrator.";

  /**
   * Shared DOM interaction helpers exposed to view components via window.
   *
   * @type {{trapFocus: function(KeyboardEvent, string, string): void, copyTextToClipboard: function(string): Promise<boolean>}}
   */
  window.ographUi = {
    /**
     * Keep keyboard Tab focus inside an open modal dialog.
     *
     * @param {KeyboardEvent} event - Keydown event.
     * @param {string} modalId - Modal element id.
     * @param {string} fallbackId - Preferred focus target when focus is outside.
     */
    trapFocus: function (event, modalId, fallbackId) {
      if (!event || event.key !== "Tab") {
        return;
      }
      const modal = document.getElementById(modalId);
      if (!modal) {
        return;
      }
      const focusable = modal.querySelectorAll(
        "button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), a[href]"
      );
      if (!focusable.length) {
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!modal.contains(document.activeElement)) {
        event.preventDefault();
        const fallback = fallbackId ? document.getElementById(fallbackId) : null;
        (fallback || first).focus();
        return;
      }
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    },

    /**
     * Copy text to the clipboard, resolving false when unavailable/failed.
     *
     * @param {string} text - Text to copy.
     * @returns {Promise<boolean>} True when the clipboard write succeeded.
     */
    copyTextToClipboard: async function (text) {
      if (!navigator.clipboard || !navigator.clipboard.writeText) {
        return false;
      }
      try {
        await navigator.clipboard.writeText(text);
        return true;
      } catch (error) {
        return false;
      }
    },
  };

  document.addEventListener("alpine:init", function () {
    /**
     * Shared session/route/handoff store exposed through Alpine.store().
     *
     * @type {{authenticated: boolean, user: Object|null, csrfToken: string, route: string, handoffStagedSlug: string}}
     */
    Alpine.store("ographSession", {
      authenticated: false,
      user: null,
      csrfToken: "",
      route: DEFAULT_ROUTE,
      handoffStagedSlug: "",
    });

    /**
     * Root application shell component registered with Alpine.data().
     *
     * @returns {Object} Reactive shell state and methods.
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
        busy: false,
        csrfToken: "",
        googleClientId: "",
        gisReady: false,
        hasAccountDeletedNotice: false,
        accountDeletedNotice: "",
        hasAccountDeletedPurgeWarning: false,
        accountDeletedPurgeWarning: "",
        needsNamespace: false,
        namespaceDraft: "",
        namespaceError: "",
        hasNamespaceError: false,
        pendingCredential: "",

        /**
         * Register shared handlers/listeners and bootstrap public config/session.
         */
        init: function () {
          const self = this;
          if (window.ographApi && window.ographApi.setAuthFailureHandler) {
            window.ographApi.setAuthFailureHandler(function (result) {
              return self.handleCommonApiFailure(result);
            });
          }
          window.addEventListener("hashchange", function () {
            self.applyRoute(self.validRoute(window.location.hash));
            self.closeDrawer();
          });
          window.addEventListener("ograph:account-deleted", function (event) {
            self.handleAccountDeleted(event.detail);
          });
          document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && self.drawerOpen) {
              self.dismissDrawer();
            }
          });
          document.addEventListener(
            "error",
            function (event) {
              const target = event.target;
              if (
                target &&
                target.classList &&
                target.classList.contains("art-thumb")
              ) {
                target.classList.add("is-broken");
              }
            },
            true
          );
          document.addEventListener(
            "load",
            function (event) {
              const target = event.target;
              if (
                target &&
                target.classList &&
                target.classList.contains("art-thumb")
              ) {
                target.classList.remove("is-broken");
              }
            },
            true
          );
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
            if (result.ok && result.body && result.body.onboarding_required) {
              this.pendingCredential = credential;
              this.needsNamespace = true;
              this.namespaceDraft = "";
              this.clearNamespaceError();
              this.authStatus = "";
              this.hasAuthStatus = false;
            } else if (result.ok && result.body && result.body.authenticated) {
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
         * Clear the inline namespace onboarding error.
         */
        clearNamespaceError: function () {
          this.hasNamespaceError = false;
          this.namespaceError = "";
        },

        /**
         * Set the inline namespace onboarding error.
         *
         * @param {string} message - Error text to display.
         */
        setNamespaceError: function (message) {
          this.namespaceError = message;
          this.hasNamespaceError = true;
        },

        /**
         * Submit the chosen namespace slug for first-sign-in onboarding.
         */
        submitNamespace: async function () {
          if (this.busy || !this.pendingCredential) {
            return;
          }
          const slug = String(this.namespaceDraft || "").trim();
          if (!slug) {
            this.setNamespaceError(NAMESPACE_REQUIRED_MESSAGE);
            return;
          }
          this.busy = true;
          this.clearAuthAlert();
          this.clearNamespaceError();
          this.setAuthStatus("Creating namespace…");
          try {
            const result = await window.ographApi.postJson(
              "/api/auth/google",
              { credential: this.pendingCredential, namespace_slug: slug },
              null
            );
            if (result.ok && result.body && result.body.authenticated) {
              this.pendingCredential = "";
              this.needsNamespace = false;
              this.namespaceDraft = "";
              this.applySession(result.body, true);
            } else {
              this.handleNamespaceFailure(result);
            }
          } catch (error) {
            this.setNamespaceError(SERVICE_UNAVAILABLE_MESSAGE);
          } finally {
            this.busy = false;
            this.authStatus = "";
            this.hasAuthStatus = false;
          }
        },

        /**
         * Map namespace onboarding API failures to user-facing messages.
         *
         * @param {{ok: boolean, status: number, body: Object}} result - API result.
         */
        handleNamespaceFailure: function (result) {
          const code = result.body && result.body.error ? result.body.error.code : "";
          if (code === "namespace_taken") {
            this.setNamespaceError(NAMESPACE_TAKEN_MESSAGE);
          } else if (code === "invalid_namespace") {
            this.setNamespaceError(INVALID_NAMESPACE_MESSAGE);
          } else if (code === "namespace_conflict") {
            this.setNamespaceError(NAMESPACE_CONFLICT_MESSAGE);
          } else if (code === "google_token_invalid") {
            this.needsNamespace = false;
            this.pendingCredential = "";
            this.setAuthAlert(TOKEN_INVALID_MESSAGE);
          } else if (code === "google_service_unavailable" || code === "onboarding_failed") {
            this.setAuthAlert(SERVICE_UNAVAILABLE_MESSAGE);
          } else if (code === "namespace_invalid") {
            this.setAuthAlert("Namespace setup failed. Please contact the administrator.");
          } else if (code === "not_authorized") {
            this.needsNamespace = false;
            this.pendingCredential = "";
            this.setAuthAlert(NOT_AUTHORIZED_MESSAGE);
          } else {
            this.setNamespaceError(GENERIC_SIGN_IN_ERROR);
          }
        },

        /**
         * Apply authenticated session details and navigate to the chosen route.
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
          this.clearAuthAlert();
          this.clearAccountDeletedNotice();
          this.needsNamespace = false;
          this.pendingCredential = "";
          this.namespaceDraft = "";
          this.clearNamespaceError();
          this.syncStore();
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
        },

        /**
         * Clear the landing account-deleted notice banners.
         */
        clearAccountDeletedNotice: function () {
          this.hasAccountDeletedNotice = false;
          this.accountDeletedNotice = "";
          this.hasAccountDeletedPurgeWarning = false;
          this.accountDeletedPurgeWarning = "";
        },

        /**
         * Pop and display the one-shot post-deletion notice from sessionStorage.
         */
        consumeAccountDeletedNotice: function () {
          this.clearAccountDeletedNotice();
          let raw = null;
          try {
            raw = window.sessionStorage.getItem(ACCOUNT_DELETE_NOTICE_KEY);
            window.sessionStorage.removeItem(ACCOUNT_DELETE_NOTICE_KEY);
          } catch (error) {
            return;
          }
          if (!raw) {
            return;
          }
          let parsed = null;
          try {
            parsed = JSON.parse(raw);
          } catch (error) {
            return;
          }
          if (!parsed || typeof parsed.message !== "string" || !parsed.message) {
            return;
          }
          this.accountDeletedNotice = parsed.message;
          this.hasAccountDeletedNotice = true;
          if (parsed.purgeWarning === true) {
            this.accountDeletedPurgeWarning = ACCOUNT_DELETED_PURGE_WARNING;
            this.hasAccountDeletedPurgeWarning = true;
          }
        },

        /**
         * Handle successful account deletion from the Account view.
         *
         * @param {{purgeWarning?: boolean, message?: string}} detail - Event detail.
         */
        handleAccountDeleted: function (detail) {
          this.clearAuthAlert();
          this.setAuthStatus("");
          this.clearSavedHash();
          this.showLanding();
          if (!this.hasAccountDeletedNotice && detail && detail.message) {
            this.accountDeletedNotice = detail.message || ACCOUNT_DELETED_MESSAGE;
            this.hasAccountDeletedNotice = true;
            if (detail.purgeWarning === true) {
              this.accountDeletedPurgeWarning = ACCOUNT_DELETED_PURGE_WARNING;
              this.hasAccountDeletedPurgeWarning = true;
            }
          }
          window.history.replaceState(null, "", "/");
        },

        /**
         * Return UI to unauthenticated landing view.
         */
        showLanding: function () {
          this.consumeAccountDeletedNotice();
          this.isLanding = true;
          this.isAuthenticated = false;
          this.email = "";
          this.namespaceSlug = "";
          this.namespaceUrlPrefix = "";
          this.allowlistStatus = "";
          this.identityDesktop = "";
          this.identityMobile = "";
          this.csrfToken = "";
          this.needsNamespace = false;
          this.pendingCredential = "";
          this.namespaceDraft = "";
          this.clearNamespaceError();
          this.drawerOpen = false;
          this.drawerExpanded = "false";
          if (this.$store && this.$store.ographSession) {
            this.$store.ographSession.handoffStagedSlug = "";
          }
          this.syncStore();
          this.applyRoute(DEFAULT_ROUTE);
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
                  namespace_url_prefix: this.namespaceUrlPrefix,
                  allowlist_active: this.allowlistStatus === "Active",
                }
              : null;
            this.$store.ographSession.csrfToken = this.csrfToken;
            this.$store.ographSession.route = this.route;
          }
        },

        /**
         * Validate a hash route against allowed authenticated routes.
         *
         * @param {string} hash - Candidate hash.
         * @returns {string} Valid route.
         */
        validRoute: function (hash) {
          return VALID_ROUTES.indexOf(hash) === -1 ? DEFAULT_ROUTE : hash;
        },

        /**
         * Pop saved post-sign-in return hash from sessionStorage when valid.
         *
         * @returns {string|null} Valid saved hash or null.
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
         * Apply route flags, update store, and dispatch view activation event.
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
          window.dispatchEvent(
            new CustomEvent("ograph:route-changed", {
              detail: { route: hash, authenticated: this.isAuthenticated },
            })
          );
        },

        /**
         * Toggle mobile navigation drawer.
         */
        toggleDrawer: function () {
          this.drawerOpen = !this.drawerOpen;
          this.drawerExpanded = this.drawerOpen ? "true" : "false";
        },

        /**
         * Close mobile drawer after navigation.
         */
        closeDrawer: function () {
          this.drawerOpen = false;
          this.drawerExpanded = "false";
        },

        /**
         * Close mobile drawer and restore focus to trigger.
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
         * Clear global auth alert.
         */
        clearAuthAlert: function () {
          this.hasAuthAlert = false;
          this.authAlert = "";
        },

        /**
         * Set global alert message.
         *
         * @param {string} message - Alert text.
         */
        setAuthAlert: function (message) {
          this.authAlert = message;
          this.hasAuthAlert = true;
        },

        /**
         * Set global polite status message.
         *
         * @param {string} message - Status text.
         */
        setAuthStatus: function (message) {
          this.authStatus = message;
          this.hasAuthStatus = Boolean(message);
        },

        /**
         * Retry GIS initialization after load/sign-in failure.
         */
        retrySignIn: function () {
          this.clearAuthAlert();
          this.gisReady = false;
          this.initializeGis();
        },

        /**
         * Sign out immediately with CSRF and disableAutoSelect.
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
         * Save current valid hash before 401 redirect.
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
         * Clear saved return hash.
         */
        clearSavedHash: function () {
          try {
            window.sessionStorage.removeItem(RETURN_HASH_KEY);
          } catch (error) {
            /* Best-effort cleanup. */
          }
        },

        /**
         * Handle 401 session expiry: clear state, save hash, amber banner.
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
         * Handle shared 401/403 auth-failure semantics.
         *
         * @param {{ok: boolean, status: number, body: Object}} result - API result.
         * @returns {boolean} True when handled.
         */
        handleCommonApiFailure: function (result) {
          if (result.status === 401) {
            if (
              !this.isAuthenticated &&
              this.hasAuthAlert &&
              this.authAlert === SESSION_EXPIRED_MESSAGE
            ) {
              return true;
            }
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
      };
    });
  });
})();
