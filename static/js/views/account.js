/**
 * @file Account view Alpine component: identity display and independent
 * orphan-art / card-diagnostics loading states.
 */

(function () {
  "use strict";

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

        /**
         * Listen for authenticated route activation.
         */
        init: function () {
          const self = this;
          window.addEventListener("ograph:route-changed", function (event) {
            self.handleRoute(event.detail);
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
