/**
 * @file Cards view Alpine component: list/notices, copy-link and delete modals,
 * dangling-PDF cleanup, and Create Card panel with staging handoff.
 */

(function () {
  "use strict";

  const GENERIC_ACTION_ERROR = "The action could not be completed. Please try again.";
  const COPY_FALLBACK_MESSAGE = "Clipboard access failed. Select and copy the link manually.";

  /**
   * Format a byte count into a concise label.
   *
   * @param {number} bytes - Byte count.
   * @returns {string} Readable size label.
   */
  function formatSize(bytes) {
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
     * Register Cards view component via Alpine.data().
     *
     * @returns {Object} Reactive state and methods.
     */
    Alpine.data("cardsView", function () {
      return {
        cardRows: [],
        danglingRows: [],
        incompleteNotices: [],
        hasAnyCards: false,
        emptyCardsVisible: false,
        hasDanglingRows: false,
        hasIncompleteNotices: false,
        noticesVisible: false,
        loading: false,
        loaded: false,
        hasError: false,
        error: "",
        hasWarning: false,
        warning: "",
        hasStatus: false,
        status: "",
        copyFallbackVisible: false,
        copyFallbackUrl: "",
        copyError: "",
        copyModalOpen: false,
        copySlug: "",
        copyUrl: "",
        copyTrigger: null,
        deleteModalOpen: false,
        deleteSlug: "",
        deleteCardUrl: "",
        deletePdfUrl: "",
        deleteIsIncomplete: false,
        deletePdfGeneration: null,
        deleteModalError: "",
        hasDeleteModalError: false,
        deleteModalBusy: false,
        deleteModalWarning: "",
        deleteTrigger: null,
        cleanupModalOpen: false,
        cleanupSlug: "",
        cleanupUrl: "",
        cleanupGeneration: 0,
        cleanupModalError: "",
        hasCleanupModalError: false,
        cleanupModalBusy: false,
        cleanupTrigger: null,
        createOpen: false,
        createFormVisible: true,
        stagedOptions: [],
        artOptions: [],
        selectedArtUrl: "",
        selectedArtPreviewVisible: false,
        stagedHasOptions: false,
        stagedEmpty: false,
        artEmpty: false,
        selectedStagedSlug: "",
        selectedArtFilename: "",
        title: "",
        description: "",
        imageAlt: "",
        descriptionLength: 0,
        descriptionCounter: "0 / 200",
        cardUrlPreview: "",
        previewVisible: false,
        previewUnavailable: true,
        createError: "",
        hasCreateError: false,
        createWarnings: [],
        hasCreateWarnings: false,
        danglingLinkVisible: false,
        createSuccess: false,
        createdCardUrl: "",
        createdPdfUrl: "",
        createdImageUrl: "",
        createBusy: false,
        createAriaBusy: "false",
        createDisabled: true,
        createTrigger: null,
        allArtItems: [],
        allStagedItems: [],
        cardsNamespacePrefix: "",

        /**
         * Wire route listener and modal keyboard handling.
         */
        init: function () {
          const self = this;
          window.addEventListener("ograph:route-changed", function (event) {
            self.handleRoute(event.detail);
          });
          document.addEventListener("keydown", function (event) {
            if (
              self.deleteModalOpen ||
              self.cleanupModalOpen ||
              self.copyModalOpen
            ) {
              self.handleModalKeydown(event);
            }
          });
        },

        /**
         * React to authenticated route activation.
         *
         * @param {{route: string, authenticated: boolean}} detail - Route detail.
         */
        handleRoute: function (detail) {
          if (!detail.authenticated) {
            this.reset();
            return;
          }
          if (detail.route === "#/cards") {
            this.loadCardsData();
          }
        },

        /**
         * Clear all in-memory Cards view state, drafts, modals, and notices.
         */
        reset: function () {
          this.cardRows = [];
          this.danglingRows = [];
          this.incompleteNotices = [];
          this.hasAnyCards = false;
          this.emptyCardsVisible = false;
          this.hasDanglingRows = false;
          this.hasIncompleteNotices = false;
          this.noticesVisible = false;
          this.loading = false;
          this.loaded = false;
          this.hasError = false;
          this.error = "";
          this.hasWarning = false;
          this.warning = "";
          this.hasStatus = false;
          this.status = "";
          this.copyFallbackVisible = false;
          this.copyFallbackUrl = "";
          this.copyError = "";
          this.copyModalOpen = false;
          this.copySlug = "";
          this.copyUrl = "";
          this.copyTrigger = null;
          this.deleteModalOpen = false;
          this.deleteSlug = "";
          this.deleteCardUrl = "";
          this.deletePdfUrl = "";
          this.deleteIsIncomplete = false;
          this.deletePdfGeneration = null;
          this.deleteModalError = "";
          this.hasDeleteModalError = false;
          this.deleteModalBusy = false;
          this.deleteModalWarning = "";
          this.deleteTrigger = null;
          this.cleanupModalOpen = false;
          this.cleanupSlug = "";
          this.cleanupUrl = "";
          this.cleanupGeneration = 0;
          this.cleanupModalError = "";
          this.hasCleanupModalError = false;
          this.cleanupModalBusy = false;
          this.cleanupTrigger = null;
          this.createOpen = false;
          this.createFormVisible = true;
          this.stagedOptions = [];
          this.artOptions = [];
          this.stagedHasOptions = false;
          this.stagedEmpty = false;
          this.artEmpty = false;
          this.selectedStagedSlug = "";
          this.selectedArtFilename = "";
          this.selectedArtUrl = "";
          this.selectedArtPreviewVisible = false;
          this.title = "";
          this.description = "";
          this.imageAlt = "";
          this.descriptionLength = 0;
          this.descriptionCounter = "0 / 200";
          this.cardUrlPreview = "";
          this.previewVisible = false;
          this.previewUnavailable = true;
          this.createError = "";
          this.hasCreateError = false;
          this.createWarnings = [];
          this.hasCreateWarnings = false;
          this.danglingLinkVisible = false;
          this.createSuccess = false;
          this.createdCardUrl = "";
          this.createdPdfUrl = "";
          this.createdImageUrl = "";
          this.createBusy = false;
          this.createAriaBusy = "false";
          this.createDisabled = true;
          this.createTrigger = null;
          this.allArtItems = [];
          this.allStagedItems = [];
          this.cardsNamespacePrefix = "";
        },

        /**
         * Set Cards error banner.
         *
         * @param {string} message - Error text.
         */
        setError: function (message) {
          this.error = message;
          this.hasError = true;
        },

        /**
         * Clear page error banner.
         */
        clearError: function () {
          this.error = "";
          this.hasError = false;
        },

        /**
         * Set warning banner.
         *
         * @param {string} message - Warning text.
         */
        setWarning: function (message) {
          this.warning = message;
          this.hasWarning = true;
        },

        /**
         * Clear warning banner.
         */
        clearWarning: function () {
          this.warning = "";
          this.hasWarning = false;
        },

        /**
         * Set polite status text.
         *
         * @param {string} message - Status message.
         */
        setStatus: function (message) {
          this.status = message;
          this.hasStatus = Boolean(message);
        },

        /**
         * Load cards, dangling notices, art choices, and staged PDF choices.
         */
        loadCardsData: async function () {
          this.loading = true;
          this.clearError();
          const user = this.$store.ographSession.user || {};
          this.cardsNamespacePrefix = user.namespace_url_prefix || "";
          try {
            const [cardsResult, artResult, stagingResult] = await Promise.all([
              window.ographApi.getJson("/api/cards"),
              window.ographApi.getJson("/api/art"),
              window.ographApi.getJson("/api/staging"),
            ]);
            const cardsAuth =
              window.ographAuthFailure && window.ographAuthFailure(cardsResult);
            const artAuth =
              window.ographAuthFailure && window.ographAuthFailure(artResult);
            const stagingAuth =
              window.ographAuthFailure && window.ographAuthFailure(stagingResult);
            if (cardsAuth || artAuth || stagingAuth) {
              return;
            }
            if (!cardsResult.ok) {
              const message =
                cardsResult.body && cardsResult.body.error
                  ? cardsResult.body.error.message
                  : GENERIC_ACTION_ERROR;
              this.setError(message);
              return;
            }
            if (!artResult.ok || !stagingResult.ok) {
              const missing = [];
              if (!artResult.ok) {
                missing.push("card art");
              }
              if (!stagingResult.ok) {
                missing.push("staged PDFs");
              }
              this.setWarning("Could not load " + missing.join(" and ") + ".");
            }
            const body = cardsResult.body || {};
            const rawCards = body.cards || [];
            this.cardRows = rawCards.map(function (item) {
              return {
                cardSlug: item.card_slug,
                rowId: "card-row-" + item.card_slug,
                displayPath: "cards/" + item.card_slug + ".html",
                cardUrl: item.card_url,
                pdfUrl: item.pdf_url || "",
                hasPdf: Boolean(item.has_pdf),
                isLive: item.status === "Live",
                isIncomplete: item.status === "Incomplete",
                statusLabel: item.status,
                pdfGeneration: item.pdf_generation,
                copyDisabled: false,
              };
            });
            this.hasAnyCards = this.cardRows.length > 0;
            this.emptyCardsVisible = !this.hasAnyCards;
            this.danglingRows = (body.dangling_pdfs || []).map(function (item) {
              return {
                cardSlug: item.card_slug,
                pdfUrl: item.pdf_url,
                pdfGeneration: item.pdf_generation,
              };
            });
            this.incompleteNotices = (body.incomplete_cards || []).map(function (slug) {
              return {
                cardSlug: slug,
                targetId: "card-row-" + slug,
                href: "#/cards",
              };
            });
            this.hasDanglingRows = this.danglingRows.length > 0;
            this.hasIncompleteNotices = this.incompleteNotices.length > 0;
            this.noticesVisible = this.hasDanglingRows || this.hasIncompleteNotices;

            if (artResult.ok) {
              this.allArtItems = (artResult.body && artResult.body.art) || [];
              this.artOptions = this.allArtItems.map(function (item) {
                const dims =
                  item.format && item.width && item.height
                    ? item.format + " · " + item.width + "×" + item.height + " · "
                    : "";
                return {
                  filename: item.filename,
                  url: item.url,
                  label: item.filename + " (" + dims + formatSize(item.size_bytes) + ")",
                  metaLabel: dims + formatSize(item.size_bytes),
                };
              });
              this.artEmpty = this.artOptions.length === 0;
            } else {
              this.artEmpty = false;
            }

            if (stagingResult.ok) {
              this.allStagedItems = (stagingResult.body && stagingResult.body.staged_pdfs) || [];
              this.stagedOptions = this.allStagedItems
                .filter(function (item) {
                  return !item.collision;
                })
                .map(function (item) {
                  return {
                    cardSlug: item.card_slug,
                    fileUrl: item.file_url,
                    sizeLabel: formatSize(item.size_bytes),
                    label: item.card_slug + " (" + formatSize(item.size_bytes) + ")",
                  };
                });
              this.stagedHasOptions = this.stagedOptions.length > 0;
              this.stagedEmpty = !this.stagedHasOptions;
            } else {
              this.stagedEmpty = false;
            }
            this.consumeHandoff();
            this.validateCreateSelections();
            this.loaded = true;
          } catch (error) {
            this.setError(GENERIC_ACTION_ERROR);
          } finally {
            this.loading = false;
          }
        },

        /**
         * Consume transient staging handoff from Use for card.
         */
        consumeHandoff: function () {
          const handoff = this.$store.ographSession.handoffStagedSlug || "";
          if (!handoff) {
            return;
          }
          this.$store.ographSession.handoffStagedSlug = "";
          const exists = this.stagedOptions.some(function (item) {
            return item.cardSlug === handoff;
          });
          if (exists) {
            this.createOpen = true;
            this.createFormVisible = true;
            this.createSuccess = false;
            this.selectedStagedSlug = handoff;
            const self = this;
            if (typeof this.$nextTick === "function") {
              this.$nextTick(function () {
                const select = document.getElementById("create-staged-select");
                if (select) {
                  select.value = self.selectedStagedSlug;
                }
              });
            }
            this.updateCreateState();
          }
        },

        /**
         * Validate selected staged/art options after reload; clear stale selections only.
         */
        validateCreateSelections: function () {
          if (
            this.selectedStagedSlug &&
            !this.stagedOptions.some(function (item) {
              return item.cardSlug === this.selectedStagedSlug;
            }, this)
          ) {
            this.selectedStagedSlug = "";
          }
          if (
            this.selectedArtFilename &&
            !this.artOptions.some(function (item) {
              return item.filename === this.selectedArtFilename;
            }, this)
          ) {
            this.selectedArtFilename = "";
          }
          this.updateCreateState();
        },

        /**
         * Toggle Create Card panel.
         *
         * @param {Event} event - Click event from Create card button.
         */
        toggleCreatePanel: function (event) {
          this.createOpen = !this.createOpen;
          if (this.createOpen) {
            this.createTrigger = event ? event.currentTarget : null;
            this.createSuccess = false;
            this.createFormVisible = true;
            this.clearCreateError();
            this.updateCreateState();
            window.setTimeout(function () {
              const heading = document.getElementById("cards-create-heading");
              if (heading) {
                heading.focus();
              }
            }, 0);
          }
        },

        /**
         * Close Create Card panel.
         */
        closeCreatePanel: function () {
          this.createOpen = false;
          this.createSuccess = false;
          this.createFormVisible = true;
          const trigger = this.createTrigger;
          this.createTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Clear create-card error banner.
         */
        clearCreateError: function () {
          this.createError = "";
          this.hasCreateError = false;
          this.danglingLinkVisible = false;
        },

        /**
         * Handle staged PDF select change.
         */
        handleStagedSelect: function () {
          this.clearCreateError();
          this.createSuccess = false;
          this.updateCreateState();
        },

        /**
         * Handle-owned art select change.
         */
        handleArtSelect: function () {
          this.clearCreateError();
          this.createSuccess = false;
          this.updateCreateState();
        },

        /**
         * Handle description input and counter/counter state.
         */
        handleDescriptionInput: function () {
          this.updateDescriptionCounter();
          this.updateCreateState();
        },

        /**
         * Handle title/alt create input changes.
         */
        handleCreateFieldInput: function () {
          this.updateCreateState();
        },

        /**
         * Update description counter display from current length.
         */
        updateDescriptionCounter: function () {
          this.descriptionLength = (this.description || "").length;
          this.descriptionCounter = String(this.descriptionLength) + " / 200";
        },

        /**
         * Recompute create preview/disabled state without falling into truthy traps.
         */
        updateCreateState: function () {
          const staged = this.stagedOptions.find(
            (item) => item.cardSlug === this.selectedStagedSlug
          );
          const art = this.artOptions.find(
            (item) => item.filename === this.selectedArtFilename
          );
          this.previewVisible = Boolean(staged);
          this.previewUnavailable = !staged;
          this.cardUrlPreview = staged
            ? this.cardsNamespacePrefix + "cards/" + staged.cardSlug + ".html"
            : "";
          this.selectedArtPreviewVisible = Boolean(art);
          this.selectedArtUrl = art ? art.url : "";
          const descLen = (this.description || "").length;
          this.descriptionLength = descLen;
          this.descriptionCounter = String(descLen) + " / 200";
          const valid =
            Boolean(staged) &&
            Boolean(art) &&
            Boolean((this.title || "").trim()) &&
            Boolean((this.description || "").trim()) &&
            descLen <= 200 &&
            Boolean((this.imageAlt || "").trim()) &&
            !this.createBusy;
          this.createDisabled = !valid;
        },

        /**
         * Publish a card from staged PDF + owned art + metadata.
         */
        submitCreateCard: async function () {
          if (this.createDisabled || this.createBusy) {
            return;
          }
          this.createBusy = true;
          this.createAriaBusy = "true";
          this.createDisabled = true;
          this.clearCreateError();
          this.createWarnings = [];
          this.hasCreateWarnings = false;
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postJson(
              "/api/cards",
              {
                slug: this.selectedStagedSlug,
                title: this.title,
                description: this.description,
                image_alt: this.imageAlt,
                art: this.selectedArtFilename,
              },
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
              this.createError = message;
              this.hasCreateError = true;
              if (code === "dangling_pdf") {
                this.danglingLinkVisible = true;
              }
              if (code === "card_exists" || code === "dangling_pdf") {
                await this.loadCardsData();
              }
              if (code === "missing_staged_pdf" || code === "missing_art") {
                await this.loadCardsData();
              }
              return;
            }
            const card = result.body.card || {};
            this.createdCardUrl = card.card_url || "";
            this.createdPdfUrl = card.pdf_url || "";
            this.createdImageUrl = card.image_url || "";
            this.createSuccess = true;
            this.createFormVisible = false;
            this.createOpen = true;
            const warnings = result.body.warnings || [];
            this.createWarnings = warnings.map(function (code) {
              if (code === "cache_purge_failed") {
                return "Card was published, but the best-effort cache purge failed.";
              }
              if (code === "staged_pdf_cleanup_failed") {
                return "Card was published, but the staged PDF cleanup failed; the staged PDF remains in PDF Staging.";
              }
              return code;
            });
            this.hasCreateWarnings = this.createWarnings.length > 0;
            this.selectedStagedSlug = "";
            this.title = "";
            this.description = "";
            this.imageAlt = "";
            this.updateCreateState();
            await this.loadCardsData();
            window.setTimeout(function () {
              const heading = document.getElementById("cards-create-success-heading");
              if (heading) {
                heading.focus();
              }
            }, 0);
          } catch (error) {
            this.createError = GENERIC_ACTION_ERROR;
            this.hasCreateError = true;
          } finally {
            this.createBusy = false;
            this.createAriaBusy = "false";
            this.updateCreateState();
          }
        },

        /**
         * Copy created card live URL with fallback.
         */
        copyCreatedCardUrl: async function () {
          await this.copyText(this.createdCardUrl, "Copied live card URL.");
        },

        /**
         * Copy card link with Incomplete confirmation before clipboard write.
         *
         * @param {Event} event - Click event.
         */
        copyCardLink: function (event) {
          const slug = event.currentTarget.getAttribute("data-slug") || "";
          const row = this.cardRows.find(function (item) {
            return item.cardSlug === slug;
          });
          if (!row) {
            return;
          }
          if (row.isIncomplete) {
            this.copySlug = row.cardSlug;
            this.copyUrl = row.cardUrl;
            this.copyTrigger = event.currentTarget;
            this.copyModalOpen = true;
            window.setTimeout(function () {
              const cancel = document.getElementById("cards-copy-cancel");
              if (cancel) {
                cancel.focus();
              }
            }, 0);
            return;
          }
          this.copyText(row.cardUrl, "Copied card link.");
        },

        /**
         * Confirm copying an Incomplete card link before writing clipboard.
         */
        confirmCopyCardLink: async function () {
          const url = this.copyUrl;
          this.copyModalOpen = false;
          await this.copyText(url, "Copied incomplete card link — PDF is missing.");
          const trigger = this.copyTrigger;
          this.copyTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Close Incomplete copy confirmation without copying.
         */
        closeCopyModal: function () {
          this.copyModalOpen = false;
          const trigger = this.copyTrigger;
          this.copyTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Write text to clipboard with fallback input display.
         *
         * @param {string} text - Text to copy.
         * @param {string} successMessage - Polite status on success.
         */
        copyText: async function (text, successMessage) {
          this.copyFallbackVisible = false;
          this.copyFallbackUrl = "";
          this.copyError = "";
          if (!navigator.clipboard || !navigator.clipboard.writeText) {
            this.copyFallbackVisible = true;
            this.copyFallbackUrl = text;
            this.copyError = COPY_FALLBACK_MESSAGE;
            return;
          }
          try {
            await navigator.clipboard.writeText(text);
            this.setStatus(successMessage);
          } catch (error) {
            this.copyFallbackVisible = true;
            this.copyFallbackUrl = text;
            this.copyError = COPY_FALLBACK_MESSAGE;
            this.setStatus("");
          }
        },

        /**
         * Open card delete confirmation modal.
         *
         * @param {Event} event - Click event.
         */
        openDeleteModal: function (event) {
          const slug = event.currentTarget.getAttribute("data-slug") || "";
          const row = this.cardRows.find(function (item) {
            return item.cardSlug === slug;
          });
          if (!row) {
            return;
          }
          this.deleteSlug = row.cardSlug;
          this.deleteCardUrl = row.cardUrl;
          this.deletePdfUrl = row.pdfUrl;
          this.deleteIsIncomplete = row.isIncomplete;
          this.deletePdfGeneration = row.pdfGeneration;
          this.deleteModalError = "";
          this.hasDeleteModalError = false;
          this.deleteModalBusy = false;
          this.deleteModalWarning = row.isIncomplete
            ? "Only card HTML exists; no paired PDF was observed."
            : "";
          this.deleteModalOpen = true;
          this.deleteTrigger = event.currentTarget;
          window.setTimeout(function () {
            const cancel = document.getElementById("cards-delete-cancel");
            if (cancel) {
              cancel.focus();
            }
          }, 0);
        },

        /**
         * Close card delete modal and restore focus.
         */
        closeDeleteModal: function () {
          if (this.deleteModalBusy) {
            return;
          }
          this.deleteModalOpen = false;
          this.deleteModalError = "";
          this.hasDeleteModalError = false;
          const trigger = this.deleteTrigger;
          this.deleteTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Confirm card deletion with Incomplete/Live PDF guards.
         */
        confirmDeleteCard: async function () {
          if (this.deleteModalBusy) {
            return;
          }
          this.deleteModalBusy = true;
          this.deleteModalError = "";
          this.hasDeleteModalError = false;
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const payload = {
              card_slug: this.deleteSlug,
              expected_pdf_absent: this.deleteIsIncomplete,
              expected_pdf_generation: this.deleteIsIncomplete
                ? null
                : this.deletePdfGeneration,
            };
            const result = await window.ographApi.postJson(
              "/api/cards/delete",
              payload,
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
              if (code === "pdf_appeared" || code === "pdf_changed") {
                this.deleteModalOpen = false;
                this.deleteTrigger = null;
                this.setError(message);
                await this.loadCardsData();
                this.focusCardsHeading();
              } else {
                this.deleteModalError = message;
                this.hasDeleteModalError = true;
              }
              return;
            }
            const warnings = (result.body && result.body.warnings) || [];
            this.deleteModalOpen = false;
            this.deleteTrigger = null;
            if (warnings.indexOf("cache_purge_failed") !== -1) {
              this.setWarning("Card was deleted, but the best-effort cache purge failed.");
            } else {
              this.clearWarning();
            }
            this.setStatus("Card deleted.");
            await this.loadCardsData();
            this.focusCardsHeading();
          } catch (error) {
            this.deleteModalError = GENERIC_ACTION_ERROR;
            this.hasDeleteModalError = true;
          } finally {
            this.deleteModalBusy = false;
          }
        },

        /**
         * Open dangling-PDF cleanup modal.
         *
         * @param {Event} event - Click event.
         */
        openCleanupModal: function (event) {
          const slug = event.currentTarget.getAttribute("data-slug") || "";
          const row = this.danglingRows.find(function (item) {
            return item.cardSlug === slug;
          });
          if (!row) {
            return;
          }
          this.cleanupSlug = row.cardSlug;
          this.cleanupUrl = row.pdfUrl;
          this.cleanupGeneration = row.pdfGeneration;
          this.cleanupModalError = "";
          this.hasCleanupModalError = false;
          this.cleanupModalBusy = false;
          this.cleanupModalOpen = true;
          this.cleanupTrigger = event.currentTarget;
          window.setTimeout(function () {
            const cancel = document.getElementById("cards-cleanup-cancel");
            if (cancel) {
              cancel.focus();
            }
          }, 0);
        },

        /**
         * Close dangling cleanup modal and restore focus.
         */
        closeCleanupModal: function () {
          if (this.cleanupModalBusy) {
            return;
          }
          this.cleanupModalOpen = false;
          this.cleanupModalError = "";
          this.hasCleanupModalError = false;
          const trigger = this.cleanupTrigger;
          this.cleanupTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Confirm dangling-PDF cleanup.
         */
        confirmCleanupDangling: async function () {
          if (this.cleanupModalBusy) {
            return;
          }
          this.cleanupModalBusy = true;
          this.cleanupModalError = "";
          this.hasCleanupModalError = false;
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postJson(
              "/api/cards/dangling-pdf/cleanup",
              {
                card_slug: this.cleanupSlug,
                expected_pdf_generation: this.cleanupGeneration,
              },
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
              if (
                code === "card_exists" ||
                code === "pdf_changed" ||
                code === "missing_pdf"
              ) {
                this.cleanupModalOpen = false;
                this.cleanupTrigger = null;
                this.setError(message);
                await this.loadCardsData();
                this.focusCardsHeading();
              } else {
                this.cleanupModalError = message;
                this.hasCleanupModalError = true;
              }
              return;
            }
            const warnings = (result.body && result.body.warnings) || [];
            this.cleanupModalOpen = false;
            this.cleanupTrigger = null;
            if (warnings.indexOf("cache_purge_failed") !== -1) {
              this.setWarning("Dangling PDF was deleted, but the best-effort cache purge failed.");
            } else {
              this.clearWarning();
            }
            this.setStatus("Dangling PDF cleaned up.");
            await this.loadCardsData();
            this.focusCardsHeading();
          } catch (error) {
            this.cleanupModalError = GENERIC_ACTION_ERROR;
            this.hasCleanupModalError = true;
          } finally {
            this.cleanupModalBusy = false;
          }
        },

        /**
         * Focus Cards heading after modal closure.
         */
        focusCardsHeading: function () {
          const heading = document.getElementById("cards-heading");
          if (heading && typeof heading.focus === "function") {
            heading.focus();
          }
        },

        /**
         * Scroll/focus the card row referenced by an Incomplete notice link.
         *
         * @param {Event} event - Click event.
         */
        jumpToCard: function (event) {
          const targetId = event.currentTarget.getAttribute("data-target") || "";
          const target = document.getElementById(targetId);
          if (target) {
            event.preventDefault();
            target.scrollIntoView({ block: "center" });
            if (typeof target.focus === "function") {
              target.focus();
            }
          }
        },

        /**
         * Handle Escape/Tab semantics for the single active Cards modal.
         *
         * @param {KeyboardEvent} event - Keydown event.
         */
        handleModalKeydown: function (event) {
          let modalId = "";
          let cancelId = "";
          if (this.deleteModalOpen) {
            modalId = "cards-delete-modal";
            cancelId = "cards-delete-cancel";
          } else if (this.cleanupModalOpen) {
            modalId = "cards-cleanup-modal";
            cancelId = "cards-cleanup-cancel";
          } else if (this.copyModalOpen) {
            modalId = "cards-copy-modal";
            cancelId = "cards-copy-cancel";
          }
          if (!modalId) {
            return;
          }
          if (event.key === "Escape") {
            if (modalId === "cards-delete-modal") {
              this.closeDeleteModal();
            } else if (modalId === "cards-cleanup-modal") {
              this.closeCleanupModal();
            } else {
              this.closeCopyModal();
            }
            return;
          }
          if (event.key !== "Tab") {
            return;
          }
          const modal = document.getElementById(modalId);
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
            const fallback = document.getElementById(cancelId);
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
      };
    });
  });
})();
