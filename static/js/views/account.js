/**
 * @file Account view Alpine component: identity display, independent
 * orphan-art / card-diagnostics loading states, and destructive account
 * deletion confirmation modal.
 */

(function () {
  "use strict";

  const ACCOUNT_DELETE_NOTICE_KEY = "ograph-account-deleted-notice";
  const ACCOUNT_DELETED_MESSAGE = "Namespace and all files deleted";
  const DELETE_MISMATCH_MESSAGE =
    "The typed namespace slug does not match your namespace slug.";
  const GENERIC_ACTION_ERROR = "The action could not be completed. Please try again.";

  document.addEventListener("alpine:init", function () {
    /**
     * Register Account view component via Alpine.data().
     *
     * @returns {Object} Reactive state and methods.
     */
    Alpine.data("accountView", function () {
      return {
        email: "",
        namespaceSlug: "",
        namespaceUrlPrefix: "",
        allowlistStatus: "",
        artLoading: false,
        artReady: false,
        artUnavailable: false,
        artOrphanCount: 0,
        artSummaryText: "",
        cardsLoading: false,
        cardsReady: false,
        cardsUnavailable: false,
        incompleteCount: 0,
        danglingCount: 0,
        cardsSummaryText: "",
        deleteModalOpen: false,
        deleteModalTrigger: null,
        deleteSlugInput: "",
        deleteSlugMismatch: false,
        deleteSlugMismatchText: DELETE_MISMATCH_MESSAGE,
        deleteModalHasError: false,
        deleteModalError: "",
        deleteModalBusy: false,
        deleteModalAriaBusy: "false",
        deleteConfirmDisabled: true,

        /**
         * Listen for authenticated route activation and modal keyboard events.
         */
        init: function () {
          const self = this;
          window.addEventListener("ograph:route-changed", function (event) {
            self.handleRoute(event.detail);
          });
          document.addEventListener("keydown", function (event) {
            if (self.deleteModalOpen) {
              self.handleModalKeydown(event);
            }
          });
        },

        /**
         * Handle route activation and sync identity from shared store.
         *
         * @param {{route: string, authenticated: boolean}} detail - Route detail.
         */
        handleRoute: function (detail) {
          if (!detail.authenticated) {
            this.reset();
            return;
          }
          const user = this.$store.ographSession.user || {};
          this.email = user.email || "";
          this.namespaceSlug = user.namespace_slug || "";
          this.namespaceUrlPrefix = user.namespace_url_prefix || "";
          this.allowlistStatus = user.allowlist_active ? "Active" : "Inactive";
          if (detail.route === "#/account") {
            this.loadDiagnostics();
          } else if (this.deleteModalOpen) {
            this.resetDeleteModal();
          }
        },

        /**
         * Clear account identity and diagnostics state.
         */
        reset: function () {
          this.email = "";
          this.namespaceSlug = "";
          this.namespaceUrlPrefix = "";
          this.allowlistStatus = "";
          this.artLoading = false;
          this.artReady = false;
          this.artUnavailable = false;
          this.artOrphanCount = 0;
          this.artSummaryText = "";
          this.cardsLoading = false;
          this.cardsReady = false;
          this.cardsUnavailable = false;
          this.incompleteCount = 0;
          this.danglingCount = 0;
          this.cardsSummaryText = "";
          this.resetDeleteModal();
        },

        /**
         * Clear account deletion modal state and confirmation input.
         */
        resetDeleteModal: function () {
          this.deleteModalOpen = false;
          this.deleteModalTrigger = null;
          this.deleteSlugInput = "";
          this.deleteSlugMismatch = false;
          this.deleteSlugMismatchText = DELETE_MISMATCH_MESSAGE;
          this.deleteModalHasError = false;
          this.deleteModalError = "";
          this.deleteModalBusy = false;
          this.deleteModalAriaBusy = "false";
          this.deleteConfirmDisabled = true;
        },

        /**
         * Open the destructive account-deletion confirmation modal.
         *
         * @param {Event} event - Click event from the Delete account button.
         */
        openDeleteModal: function (event) {
          if (!this.namespaceSlug) {
            return;
          }
          this.resetDeleteModal();
          this.deleteModalTrigger = event ? event.currentTarget : null;
          this.deleteModalOpen = true;
          window.setTimeout(function () {
            const cancel = document.getElementById("account-delete-cancel");
            if (cancel) {
              cancel.focus();
            }
          }, 0);
        },

        /**
         * Update confirmation mismatch and disabled state as the user types.
         */
        handleDeleteSlugInput: function () {
          const typed = this.deleteSlugInput || "";
          this.deleteSlugMismatchText = DELETE_MISMATCH_MESSAGE;
          this.deleteSlugMismatch = Boolean(typed) && typed !== this.namespaceSlug;
          this.deleteConfirmDisabled =
            this.deleteModalBusy || !this.namespaceSlug || typed !== this.namespaceSlug;
        },

        /**
         * Close the account deletion modal and restore trigger focus.
         */
        closeDeleteModal: function () {
          if (this.deleteModalBusy) {
            return;
          }
          const trigger = this.deleteModalTrigger;
          this.resetDeleteModal();
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Handle Escape/Tab focus-trap semantics inside the deletion modal.
         *
         * @param {KeyboardEvent} event - Keydown event.
         */
        handleModalKeydown: function (event) {
          if (event.key === "Escape") {
            this.closeDeleteModal();
            return;
          }
          if (event.key !== "Tab") {
            return;
          }
          const modal = document.getElementById("account-delete-modal");
          if (!modal) {
            return;
          }
          const focusable = modal.querySelectorAll("button:not([disabled]), input:not([disabled])");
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
         * Confirm account deletion, retain session on partial failure, and
         * hand successful teardown back to the app shell landing state.
         */
        confirmDeleteAccount: async function () {
          if (this.deleteModalBusy || this.deleteConfirmDisabled) {
            return;
          }
          this.deleteModalBusy = true;
          this.deleteModalAriaBusy = "true";
          this.deleteConfirmDisabled = true;
          this.deleteModalHasError = false;
          this.deleteModalError = "";
          let preserveServerMismatch = false;
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postJson(
              "/api/account/delete",
              { namespace_slug: this.deleteSlugInput },
              csrf
            );
            if (window.ographAuthFailure && window.ographAuthFailure(result)) {
              return;
            }
            if (!result.ok) {
              const code = result.body && result.body.error ? result.body.error.code : "";
              const message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              if (code === "confirmation_mismatch") {
                preserveServerMismatch = true;
                this.deleteSlugMismatch = true;
                this.deleteSlugMismatchText = message;
              }
              this.deleteModalError = message;
              this.deleteModalHasError = true;
              return;
            }
            const warnings = (result.body && result.body.warnings) || [];
            const purgeWarning = warnings.indexOf("cache_purge_failed") !== -1;
            try {
              window.sessionStorage.setItem(
                ACCOUNT_DELETE_NOTICE_KEY,
                JSON.stringify({
                  message: ACCOUNT_DELETED_MESSAGE,
                  purgeWarning: purgeWarning,
                })
              );
            } catch (error) {
              /* Best-effort landing notice storage. */
            }
            if (window.ographGis) {
              window.ographGis.disableAutoSelect();
            }
            this.reset();
            window.dispatchEvent(
              new CustomEvent("ograph:account-deleted", {
                detail: { purgeWarning: purgeWarning, message: ACCOUNT_DELETED_MESSAGE },
              })
            );
          } catch (error) {
            this.deleteModalError = GENERIC_ACTION_ERROR;
            this.deleteModalHasError = true;
          } finally {
            this.deleteModalBusy = false;
            this.deleteModalAriaBusy = "false";
            if (!preserveServerMismatch) {
              this.handleDeleteSlugInput();
            }
          }
        },

        /**
         * Load orphan art count and card diagnostics independently.
         */
        loadDiagnostics: async function () {
          this.artLoading = true;
          this.artReady = false;
          this.artUnavailable = false;
          this.cardsLoading = true;
          this.cardsReady = false;
          this.cardsUnavailable = false;
          try {
            const result = await window.ographApi.getJson("/api/art");
            if (window.ographAuthFailure && window.ographAuthFailure(result)) {
              return;
            }
            if (!result.ok) {
              this.artUnavailable = true;
              this.artReady = false;
            } else {
              const items = (result.body && result.body.art) || [];
              let count = 0;
              items.forEach(function (item) {
                if (item.is_orphan) {
                  count += 1;
                }
              });
              this.artOrphanCount = count;
              this.artSummaryText =
                count === 1 ? "1 orphan art file" : String(count) + " orphan art files";
              this.artReady = true;
              this.artUnavailable = false;
            }
          } catch (error) {
            this.artUnavailable = true;
            this.artReady = false;
          } finally {
            this.artLoading = false;
          }
          try {
            const cardsResult = await window.ographApi.getJson("/api/cards");
            if (window.ographAuthFailure && window.ographAuthFailure(cardsResult)) {
              return;
            }
            if (!cardsResult.ok) {
              this.cardsUnavailable = true;
              this.cardsReady = false;
            } else {
              const body = cardsResult.body || {};
              this.incompleteCount = (body.incomplete_cards || []).length;
              this.danglingCount = (body.dangling_pdfs || []).length;
              this.cardsSummaryText =
                String(this.incompleteCount) +
                " incomplete card(s), " +
                String(this.danglingCount) +
                " dangling PDF(s)";
              this.cardsReady = true;
              this.cardsUnavailable = false;
            }
          } catch (error) {
            this.cardsUnavailable = true;
            this.cardsReady = false;
          } finally {
            this.cardsLoading = false;
          }
        },

      };
    });
  });
})();
