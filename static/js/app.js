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
  const DUPLICATE_ART_MESSAGE =
    "An art file named {filename} already exists. Filenames are immutable; choose a different filename, or delete the existing file if it is unreferenced.";
  const ART_COPY_FALLBACK_MESSAGE =
    "Clipboard access failed. Select and copy the art URL manually.";

  /**
   * Format a byte count into a concise human-readable label.
   *
   * @param {number} bytes - Byte count.
   * @returns {string} Human-readable size label.
   */
  function formatByteSize(bytes) {
    if (bytes < 1024) {
      return String(bytes) + " B";
    }
    if (bytes < 1024 * 1024) {
      return (bytes / 1024).toFixed(1) + " KiB";
    }
    return (bytes / (1024 * 1024)).toFixed(1) + " MiB";
  }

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
        artItems: [],
        artVisibleItems: [],
        artLoading: false,
        artLoaded: false,
        artOrphanCountAvailable: false,
        artOrphanCountUnavailable: false,
        artHasError: false,
        artError: "",
        artHasWarning: false,
        artWarning: "",
        artHasStatus: false,
        artStatus: "",
        artUploadHasError: false,
        artUploadError: "",
        artUploading: false,
        artUploadAriaBusy: "false",
        artUploadDisabled: true,
        artFilename: "",
        artPreviewUrl: "",
        artPreviewVisible: false,
        artHasPreflightErrors: false,
        artPreflightErrorText: "",
        artPreflightOk: false,
        artPendingFile: null,
        artPendingBytes: null,
        artPendingInfo: null,
        artFilterOrphansOnly: false,
        artHasAnyItems: false,
        artHasVisibleItems: false,
        artEmptyNoArt: false,
        artEmptyNoOrphans: false,
        artOrphanCount: 0,
        artOrphanSummaryText: "Loading…",
        artCopyFallbackVisible: false,
        artCopyFallbackUrl: "",
        artCopyError: "",
        artModalOpen: false,
        artModalFilename: "",
        artModalUrl: "",
        artModalGeneration: 0,
        artModalHasError: false,
        artModalError: "",
        artModalDeleting: false,
        artModalTrigger: null,

        /**
         * Initialize listeners and load public config plus session bootstrap.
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
          document.addEventListener("keydown", function (event) {
            if (event.key === "Escape" && self.artModalOpen) {
              self.closeArtModal();
              return;
            }
            if (event.key === "Tab" && self.artModalOpen) {
              self.trapArtModalFocus(event);
              return;
            }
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
          const fileInput = document.getElementById("art-file-input");
          if (fileInput) {
            fileInput.addEventListener("change", function (event) {
              self.handleArtFileChange(event);
            });
          }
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
          this.resetArtState();
          this.applyRoute(DEFAULT_ROUTE);
          this.syncStore();
        },

        /**
         * Clear in-memory Card Art state and close its modal.
         */
        resetArtState: function () {
          this.artItems = [];
          this.artVisibleItems = [];
          this.artLoading = false;
          this.artLoaded = false;
          this.artOrphanCountAvailable = false;
          this.artOrphanCountUnavailable = false;
          this.artHasError = false;
          this.artError = "";
          this.artHasWarning = false;
          this.artWarning = "";
          this.artHasStatus = false;
          this.artStatus = "";
          this.artUploadHasError = false;
          this.artUploadError = "";
          this.artUploading = false;
          this.artUploadAriaBusy = "false";
          this.artUploadDisabled = true;
          this.artFilename = "";
          this.artPreviewUrl = "";
          this.artPreviewVisible = false;
          this.artHasPreflightErrors = false;
          this.artPreflightErrorText = "";
          this.artPreflightOk = false;
          this.artPendingFile = null;
          this.artPendingBytes = null;
          this.artPendingInfo = null;
          this.artFilterOrphansOnly = false;
          this.artHasAnyItems = false;
          this.artHasVisibleItems = false;
          this.artEmptyNoArt = false;
          this.artEmptyNoOrphans = false;
          this.artOrphanCount = 0;
          this.artOrphanSummaryText = "Loading…";
          this.artCopyFallbackVisible = false;
          this.artCopyFallbackUrl = "";
          this.artCopyError = "";
          this.artModalOpen = false;
          this.artModalFilename = "";
          this.artModalUrl = "";
          this.artModalGeneration = 0;
          this.artModalHasError = false;
          this.artModalError = "";
          this.artModalDeleting = false;
          this.artModalTrigger = null;
          const fileInput = document.getElementById("art-file-input");
          if (fileInput) {
            fileInput.value = "";
          }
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
          if (this.isAuthenticated && (hash === "#/card-art" || hash === "#/account")) {
            this.loadArt();
          }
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
         * Set the inline Card Art error banner.
         *
         * @param {string} message - Error message.
         */
        setArtError: function (message) {
          this.artError = message;
          this.artHasError = true;
        },

        /**
         * Clear the inline Card Art error banner.
         */
        clearArtError: function () {
          this.artError = "";
          this.artHasError = false;
        },

        /**
         * Set the inline Card Art warning banner.
         *
         * @param {string} message - Warning message.
         */
        setArtWarning: function (message) {
          this.artWarning = message;
          this.artHasWarning = true;
        },

        /**
         * Clear the inline Card Art warning banner.
         */
        clearArtWarning: function () {
          this.artWarning = "";
          this.artHasWarning = false;
        },

        /**
         * Set the polite Card Art status message.
         *
         * @param {string} message - Status message.
         */
        setArtStatus: function (message) {
          this.artStatus = message;
          this.artHasStatus = Boolean(message);
        },

        /**
         * Clear the upload error banner.
         */
        clearArtUploadError: function () {
          this.artUploadError = "";
          this.artUploadHasError = false;
        },

        /**
         * Load owned card art and reference/orphan state from the API.
         */
        loadArt: async function () {
          if (!this.isAuthenticated) {
            return;
          }
          this.artLoading = true;
          this.artOrphanCountAvailable = false;
          this.artOrphanCountUnavailable = false;
          this.clearArtError();
          try {
            const result = await window.ographApi.getJson("/api/art");
            if (this.handleCommonApiFailure(result)) {
              return;
            }
            if (!result.ok) {
              const message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              this.artLoaded = false;
              this.artOrphanCountUnavailable = true;
              this.setArtError(message);
              return;
            }
            this.artItems = (result.body && result.body.art) || [];
            this.artLoaded = true;
            this.recomputeArtView();
          } catch (error) {
            this.artLoaded = false;
            this.artOrphanCountUnavailable = true;
            this.setArtError(GENERIC_ACTION_ERROR);
          } finally {
            this.artLoading = false;
          }
        },

        /**
         * Recompute sorted/filtered Card Art display rows and diagnostics counts.
         */
        recomputeArtView: function () {
          const source = (this.artItems || []).slice();
          const orphans = source.filter(function (item) {
            return item.is_orphan;
          });
          this.artOrphanCount = orphans.length;
          this.artOrphanCountAvailable = true;
          this.artOrphanCountUnavailable = false;
          this.artOrphanSummaryText =
            orphans.length === 1 ? "1 orphan art file" : String(orphans.length) + " orphan art files";
          this.artHasAnyItems = source.length > 0;
          let visible = source;
          if (this.artFilterOrphansOnly) {
            visible = source.filter(function (item) {
              return item.is_orphan;
            });
          }
          visible.sort(function (left, right) {
            if (left.is_orphan !== right.is_orphan) {
              return left.is_orphan ? -1 : 1;
            }
            return left.filename.localeCompare(right.filename);
          });
          this.artVisibleItems = visible.map(function (item) {
            const referenced = item.referenced_by || [];
            const metaParts = [];
            if (item.format && item.width && item.height) {
              metaParts.push(item.format + " · " + item.width + "×" + item.height);
            } else {
              metaParts.push("Dimensions unavailable");
            }
            metaParts.push(formatByteSize(item.size_bytes));
            return {
              filename: item.filename,
              url: item.url,
              generation: item.generation,
              isOrphan: Boolean(item.is_orphan),
              hasReferences: referenced.length > 0,
              deleteDisabled: !item.is_orphan,
              metaLabel: metaParts.join(" · "),
              referenceSummary:
                "Used by " + String(referenced.length) + " card(s)",
              referencedByLabel:
                referenced.length > 0
                  ? "Referenced by: " + referenced.join(", ") + ". Delete those cards first."
                  : "",
            };
          });
          this.artHasVisibleItems = this.artVisibleItems.length > 0;
          this.artEmptyNoArt = source.length === 0;
          this.artEmptyNoOrphans =
            source.length > 0 && this.artFilterOrphansOnly && this.artVisibleItems.length === 0;
        },

        /**
         * Apply the orphans-only filter to the visible art list.
         */
        applyArtFilter: function () {
          this.recomputeArtView();
        },

        /**
         * Handle file-picker selection with size guard before reading bytes.
         *
         * @param {Event} event - Native change event.
         */
        handleArtFileChange: async function (event) {
          this.clearArtUploadError();
          this.clearArtWarning();
          this.setArtStatus("");
          this.artHasPreflightErrors = false;
          this.artPreflightErrorText = "";
          this.artPreflightOk = false;
          this.artPreviewVisible = false;
          this.artPreviewUrl = "";
          this.artPendingFile = null;
          this.artPendingBytes = null;
          this.artPendingInfo = null;
          const file = event.target && event.target.files ? event.target.files[0] : null;
          if (!file) {
            this.artUploadDisabled = true;
            return;
          }
          this.artPendingFile = file;
          this.artFilename = window.ographArt.basename(file.name);
          if (file.size > window.ographArt.MAX_RASTER_BYTES) {
            this.artHasPreflightErrors = true;
            this.artPreflightErrorText = "Image exceeds the 5242880 byte upload limit.";
            this.artUploadDisabled = true;
            return;
          }
          try {
            this.artPendingBytes = await window.ographArt.readBytes(file);
          } catch (error) {
            this.artHasPreflightErrors = true;
            this.artPreflightErrorText = "Unable to read the selected file.";
            this.artUploadDisabled = true;
            return;
          }
          await this.refreshArtPreflight(true);
        },

        /**
         * Validate current target filename and bytes, updating preview/disabled state.
         *
         * @param {boolean} allowThumbnail - Whether to read a thumbnail when valid.
         */
        refreshArtPreflight: async function (allowThumbnail) {
          if (!this.artPendingFile || !this.artPendingBytes) {
            this.artPreflightOk = false;
            this.artUploadDisabled = true;
            this.artPreviewVisible = false;
            this.artPreviewUrl = "";
            return;
          }
          const result = window.ographArt.validateSelection(
            this.artPendingFile,
            this.artFilename,
            this.artPendingBytes
          );
          this.artPendingInfo = result.info;
          this.artPreflightOk = result.ok;
          this.artHasPreflightErrors = !result.ok;
          this.artPreflightErrorText = result.errors.join(" ");
          this.artUploadDisabled = !result.ok || this.artUploading;
          if (!result.ok) {
            this.artPreviewVisible = false;
            this.artPreviewUrl = "";
            return;
          }
          if (allowThumbnail) {
            try {
              this.artPreviewUrl = await window.ographArt.readThumbnail(this.artPendingFile);
              this.artPreviewVisible = true;
            } catch (error) {
              this.artPreviewVisible = false;
              this.artPreviewUrl = "";
            }
          }
        },

        /**
         * Re-run preflight when the editable target filename changes.
         */
        handleArtFilenameInput: async function () {
          const hadPreview = this.artPreviewVisible;
          await this.refreshArtPreflight(!hadPreview);
        },

        /**
         * Upload the selected art file with CSRF and preflight guards.
         */
        uploadArt: async function () {
          if (this.artUploadDisabled || this.artUploading) {
            return;
          }
          this.artUploading = true;
          this.artUploadAriaBusy = "true";
          this.artUploadDisabled = true;
          this.clearArtUploadError();
          this.clearArtWarning();
          this.setArtStatus("");
          try {
            const formData = new FormData();
            formData.append("file", this.artPendingFile);
            if (this.artFilename.trim()) {
              formData.append("filename", this.artFilename.trim());
            }
            const result = await window.ographApi.postForm(
              "/api/art",
              formData,
              this.csrfToken
            );
            if (
              result.status === 401 ||
              (result.status === 403 &&
                result.body &&
                result.body.error &&
                result.body.error.code === "csrf_failed")
            ) {
              return;
            }
            if (!result.ok) {
              const code =
                result.body && result.body.error ? result.body.error.code : "";
              let message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              if (code === "art_exists") {
                message = DUPLICATE_ART_MESSAGE.replace(
                  "{filename}",
                  this.artFilename.trim()
                );
              }
              this.artUploadError = message;
              this.artUploadHasError = true;
              return;
            }
            this.resetArtUploadForm();
            this.setArtStatus("Art uploaded.");
            await this.loadArt();
          } catch (error) {
            this.artUploadError = GENERIC_ACTION_ERROR;
            this.artUploadHasError = true;
          } finally {
            this.artUploading = false;
            this.artUploadAriaBusy = "false";
            this.artUploadDisabled = !this.artPreflightOk || !this.artPendingFile;
          }
        },

        /**
         * Clear only the upload form and preview after a successful upload.
         */
        resetArtUploadForm: function () {
          this.artPendingFile = null;
          this.artPendingBytes = null;
          this.artPendingInfo = null;
          this.artFilename = "";
          this.artPreviewUrl = "";
          this.artPreviewVisible = false;
          this.artPreflightOk = false;
          this.artHasPreflightErrors = false;
          this.artPreflightErrorText = "";
          this.artUploadDisabled = true;
          const fileInput = document.getElementById("art-file-input");
          if (fileInput) {
            fileInput.value = "";
          }
        },

        /**
         * Open the delete confirmation modal for an orphan art item.
         *
         * @param {Event} event - Click event from the row Delete button.
         */
        openArtDelete: function (event) {
          const filename = event.currentTarget.getAttribute("data-filename") || "";
          const item = (this.artItems || []).find(function (candidate) {
            return candidate.filename === filename;
          });
          if (!item || !item.is_orphan) {
            return;
          }
          this.artModalFilename = item.filename;
          this.artModalUrl = item.url;
          this.artModalGeneration = item.generation;
          this.artModalHasError = false;
          this.artModalError = "";
          this.artModalDeleting = false;
          this.artModalOpen = true;
          this.artModalTrigger = event.currentTarget;
          window.setTimeout(function () {
            const cancel = document.getElementById("art-modal-cancel");
            if (cancel) {
              cancel.focus();
            }
          }, 0);
        },

        /**
         * Close the delete modal and restore focus to its trigger.
         */
        closeArtModal: function () {
          if (this.artModalDeleting) {
            return;
          }
          this.artModalOpen = false;
          this.artModalHasError = false;
          this.artModalError = "";
          const trigger = this.artModalTrigger;
          this.artModalTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Keep keyboard focus within the delete modal while open.
         *
         * @param {KeyboardEvent} event - Keydown event.
         */
        trapArtModalFocus: function (event) {
          const modal = document.getElementById("art-delete-modal");
          if (!modal) {
            return;
          }
          const focusable = modal.querySelectorAll("button:not([disabled])");
          if (!focusable.length) {
            return;
          }
          const first = focusable[0];
          const last = focusable[focusable.length - 1];
          if (!modal.contains(document.activeElement)) {
            event.preventDefault();
            first.focus();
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
         * Move focus to the visible Card Art heading after modal closure.
         */
        focusCardArtHeading: function () {
          const heading = document.getElementById("card-art-heading");
          if (heading && typeof heading.focus === "function") {
            heading.focus();
          }
        },

        /**
         * Confirm deletion of the selected orphan art object.
         */
        confirmArtDelete: async function () {
          if (this.artModalDeleting) {
            return;
          }
          this.artModalDeleting = true;
          this.artModalHasError = false;
          this.artModalError = "";
          try {
            const result = await window.ographApi.postJson(
              "/api/art/delete",
              {
                filename: this.artModalFilename,
                expected_generation: this.artModalGeneration,
              },
              this.csrfToken
            );
            if (this.handleCommonApiFailure(result)) {
              return;
            }
            if (!result.ok) {
              const code =
                result.body && result.body.error ? result.body.error.code : "";
              const message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              if (code === "art_referenced" || code === "art_changed") {
                this.artModalOpen = false;
                this.artModalTrigger = null;
                this.setArtError(message);
                await this.loadArt();
                this.focusCardArtHeading();
              } else {
                this.artModalError = message;
                this.artModalHasError = true;
              }
              return;
            }
            const warnings = (result.body && result.body.warnings) || [];
            this.artModalOpen = false;
            this.artModalTrigger = null;
            this.clearArtError();
            if (warnings.indexOf("cache_purge_failed") !== -1) {
              this.setArtWarning("Art was deleted, but the best-effort cache purge failed.");
            } else {
              this.clearArtWarning();
            }
            this.setArtStatus("Art deleted.");
            await this.loadArt();
            this.focusCardArtHeading();
          } catch (error) {
            this.artModalError = GENERIC_ACTION_ERROR;
            this.artModalHasError = true;
          } finally {
            this.artModalDeleting = false;
          }
        },

        /**
         * Copy an art URL to the clipboard with selectable fallback.
         *
         * @param {Event} event - Click event from a Copy image URL button.
         */
        copyArtUrl: async function (event) {
          const url = event.currentTarget.getAttribute("data-url") || "";
          this.artCopyFallbackVisible = false;
          this.artCopyFallbackUrl = "";
          this.artCopyError = "";
          if (!navigator.clipboard || !navigator.clipboard.writeText) {
            this.artCopyFallbackVisible = true;
            this.artCopyFallbackUrl = url;
            this.artCopyError = ART_COPY_FALLBACK_MESSAGE;
            return;
          }
          try {
            await navigator.clipboard.writeText(url);
            this.setArtStatus("Copied image URL.");
          } catch (error) {
            this.artCopyFallbackVisible = true;
            this.artCopyFallbackUrl = url;
            this.artCopyError = ART_COPY_FALLBACK_MESSAGE;
            this.setArtStatus("");
          }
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
