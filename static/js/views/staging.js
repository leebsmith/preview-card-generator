/**
 * @file PDF Staging view Alpine component: public-exposure banner, bounded
 * client PDF preflight (`file.slice(0, 5)` only), collision hard-block,
 * upload/list/delete, and Use for card handoff.
 */

(function () {
  "use strict";

  const MAX_PDF_BYTES = 20 * 1024 * 1024;
  const GENERIC_ACTION_ERROR = "The action could not be completed. Please try again.";

  /**
   * Derive a sanitized editable card slug suggestion from a filename.
   *
   * @param {string} filename - Browser filename.
   * @returns {string} Sanitized slug suggestion.
   */
  function sanitizeSlug(filename) {
    if (!filename) {
      return "";
    }
    let base = filename.replace(/\\/g, "/").split("/").pop() || "";
    base = base.toLowerCase();
    if (base.endsWith(".pdf")) {
      base = base.slice(0, -4);
    }
    base = base.replace(/[^a-z0-9-]+/g, "-").replace(/-+/g, "-").replace(/^-+|-+$/g, "");
    return base.slice(0, 64).replace(/-+$/g, "");
  }

  /**
   * Validate a strict card slug candidate.
   *
   * @param {string} slug - Candidate slug.
   * @returns {boolean} True when matching ^[a-z0-9-]+$.
   */
  function isValidSlug(slug) {
    return /^[a-z0-9-]+$/.test(slug);
  }

  document.addEventListener("alpine:init", function () {
    /**
     * Register PDF Staging component via Alpine.data().
     *
     * @returns {Object} Reactive state and methods.
     */
    Alpine.data("stagingView", function () {
      return {
        stagedItems: [],
        visibleItems: [],
        loading: false,
        loaded: false,
        hasError: false,
        error: "",
        hasWarning: false,
        warning: "",
        hasStatus: false,
        status: "",
        existingSlugs: {},
        hasItems: false,
        emptyVisible: false,
        selectedFile: null,
        fileName: "",
        fileHasPdfHeader: false,
        cardSlug: "",
        targetKey: "",
        targetKeyVisible: false,
        preflightErrorText: "",
        hasPreflightError: false,
        collisionVisible: false,
        fileSizeLabel: "",
        uploading: false,
        uploadAriaBusy: "false",
        uploadDisabled: true,
        uploadError: "",
        hasUploadError: false,
        modalOpen: false,
        modalSlug: "",
        modalUrl: "",
        modalGeneration: 0,
        modalBusy: false,
        modalError: "",
        hasModalError: false,
        modalTrigger: null,

        /**
         * Wire route event, file picker, and modal keyboard listener.
         */
        init: function () {
          const self = this;
          window.addEventListener("ograph:route-changed", function (event) {
            self.handleRoute(event.detail);
          });
          document.addEventListener("keydown", function (event) {
            if (self.modalOpen) {
              self.handleModalKeydown(event);
            }
          });
          const input = document.getElementById("staging-file-input");
          if (input) {
            input.addEventListener("change", function (event) {
              self.handleFileChange(event);
            });
          }
        },

        /**
         * React to route changes.
         *
         * @param {{route: string, authenticated: boolean}} detail - Route detail.
         */
        handleRoute: function (detail) {
          if (!detail.authenticated) {
            this.reset();
            return;
          }
          if (detail.route === "#/staging") {
            this.loadStaging();
          }
        },

        /**
         * Clear staged rows, upload draft, modals, banners, and file input.
         */
        reset: function () {
          this.stagedItems = [];
          this.visibleItems = [];
          this.loading = false;
          this.loaded = false;
          this.hasError = false;
          this.error = "";
          this.hasWarning = false;
          this.warning = "";
          this.hasStatus = false;
          this.status = "";
          this.existingSlugs = {};
          this.hasItems = false;
          this.emptyVisible = false;
          this.selectedFile = null;
          this.fileName = "";
          this.fileHasPdfHeader = false;
          this.cardSlug = "";
          this.targetKey = "";
          this.targetKeyVisible = false;
          this.preflightErrorText = "";
          this.hasPreflightError = false;
          this.collisionVisible = false;
          this.fileSizeLabel = "";
          this.uploading = false;
          this.uploadAriaBusy = "false";
          this.uploadDisabled = true;
          this.uploadError = "";
          this.hasUploadError = false;
          this.modalOpen = false;
          this.modalSlug = "";
          this.modalUrl = "";
          this.modalGeneration = 0;
          this.modalBusy = false;
          this.modalError = "";
          this.hasModalError = false;
          this.modalTrigger = null;
          const input = document.getElementById("staging-file-input");
          if (input) {
            input.value = "";
          }
        },

        /**
         * Set staging error banner.
         *
         * @param {string} message - Error message.
         */
        setError: function (message) {
          this.error = message;
          this.hasError = true;
        },

        /**
         * Clear staging error banner.
         */
        clearError: function () {
          this.error = "";
          this.hasError = false;
        },

        /**
         * Set staging warning banner.
         *
         * @param {string} message - Warning message.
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
         * Load staged PDFs and existing card/dangling collision slugs.
         *
         * @param {{preserveWarning?: boolean}} [options] - Options; when
         *   ``preserveWarning`` is true, an existing warning banner is kept
         *   across the reload instead of being cleared.
         */
        loadStaging: async function (options) {
          this.loading = true;
          this.clearError();
          if (!(options && options.preserveWarning === true)) {
            this.clearWarning();
          }
          try {
            const stagingResult = await window.ographApi.getJson("/api/staging");
            if (window.ographAuthFailure && window.ographAuthFailure(stagingResult)) {
              return;
            }
            if (!stagingResult.ok) {
              const message =
                stagingResult.body && stagingResult.body.error
                  ? stagingResult.body.error.message
                  : GENERIC_ACTION_ERROR;
              this.setError(message);
              return;
            }
            const cardsResult = await window.ographApi.getJson("/api/cards");
            if (window.ographAuthFailure && window.ographAuthFailure(cardsResult)) {
              return;
            }
            if (!cardsResult.ok) {
              const collisionMessage =
                "Collision checks against existing cards and dangling PDFs could not be refreshed.";
              if (this.hasWarning) {
                this.warning = this.warning + " " + collisionMessage;
              } else {
                this.setWarning(collisionMessage);
              }
            } else {
              const cardsBody = cardsResult.body || {};
              const slugMap = {};
              const cards = cardsBody.cards || [];
              const dangling = cardsBody.dangling_pdfs || [];
              cards.forEach(function (item) {
                slugMap[item.card_slug] = true;
              });
              dangling.forEach(function (item) {
                slugMap[item.card_slug] = true;
              });
              this.existingSlugs = slugMap;
            }
            const rawItems = stagingResult.body.staged_pdfs || [];
            this.stagedItems = rawItems.map(function (item) {
              let collisionLabel = "";
              if (item.collision === "card_exists") {
                collisionLabel = "Blocked: a card with this slug already exists.";
              } else if (item.collision === "dangling_pdf") {
                collisionLabel = "Blocked: a dangling PDF exists for this slug.";
              }
              return {
                cardSlug: item.card_slug,
                displayPath: "_staging/" + item.card_slug + ".pdf",
                fileUrl: item.file_url,
                sizeBytes: item.size_bytes,
                sizeLabel: (item.size_bytes / (1024 * 1024)).toFixed(1) + " MiB",
                generation: item.generation,
                hasCollision: Boolean(item.collision),
                collisionLabel: collisionLabel,
                useDisabled: Boolean(item.collision),
              };
            });
            this.visibleItems = this.stagedItems;
            this.hasItems = this.visibleItems.length > 0;
            this.emptyVisible = !this.hasItems;
            this.loaded = true;
            this.recomputeUploadState();
          } catch (error) {
            this.setError(GENERIC_ACTION_ERROR);
          } finally {
            this.loading = false;
          }
        },

        /**
         * Clear upload error banner.
         */
        clearUploadError: function () {
          this.uploadError = "";
          this.hasUploadError = false;
        },

        /**
         * Handle file-picker selection using only first five bytes for %PDF-.
         *
         * @param {Event} event - Change event.
         */
        handleFileChange: async function (event) {
          this.clearUploadError();
          this.setStatus("");
          const file = event.target && event.target.files ? event.target.files[0] : null;
          this.selectedFile = file;
          if (!file) {
            this.fileName = "";
            this.fileSizeLabel = "";
            this.recomputeUploadState();
            return;
          }
          this.fileName = file.name;
          this.fileSizeLabel = (file.size / (1024 * 1024)).toFixed(2) + " MiB";
          this.cardSlug = sanitizeSlug(file.name);
          let headerText = "";
          try {
            const header = await file.slice(0, 5).arrayBuffer();
            headerText = String.fromCharCode.apply(null, new Uint8Array(header));
          } catch (error) {
            headerText = "";
          }
          this.fileHasPdfHeader = headerText === "%PDF-";
          this.recomputeUploadState();
        },

        /**
         * Recompute upload preflight/collision/target-key/disabled state.
         */
        recomputeUploadState: function () {
          const slug = (this.cardSlug || "").trim();
          const slugValid = isValidSlug(slug);
          const file = this.selectedFile;
          let message = "";
          let collision = false;
          if (file) {
            if (file.size === 0) {
              message = "PDF file is empty.";
            } else if (file.size > MAX_PDF_BYTES) {
              message = "PDF exceeds the 20971520 byte upload limit.";
            } else if (!this.fileHasPdfHeader) {
              message = "Selected file does not start with %PDF-.";
            }
          }
          if (!message && slug && !slugValid) {
            message = "card_slug must match ^[a-z0-9-]+$.";
          }
          if (!message && file && slug && this.existingSlugs[slug]) {
            collision = true;
            message = "This card_slug already exists in cards or content; choose another slug or clean up #/cards.";
          }
          this.hasPreflightError = Boolean(message);
          this.preflightErrorText = message;
          this.collisionVisible = collision;
          this.targetKeyVisible = Boolean(slug && slugValid);
          this.targetKey = slug ? (this.namespacePrefix() + "_staging/" + slug + ".pdf") : "";
          this.uploadDisabled =
            !file || !this.fileHasPdfHeader || !slugValid || collision || this.uploading;
        },

        /**
         * Return the current namespace URL prefix from the shared store.
         *
         * @returns {string} Namespace prefix ending in /.
         */
        namespacePrefix: function () {
          const user = this.$store.ographSession.user || {};
          return user.namespace_url_prefix || "";
        },

        /**
         * React to editable card_slug input.
         */
        handleSlugInput: function () {
          this.recomputeUploadState();
        },

        /**
         * Upload selected staged PDF with bounded server validation.
         */
        uploadStaging: async function () {
          if (this.uploadDisabled || this.uploading) {
            return;
          }
          this.uploading = true;
          this.uploadAriaBusy = "true";
          this.uploadDisabled = true;
          this.clearUploadError();
          this.clearWarning();
          this.setStatus("");
          try {
            const formData = new FormData();
            formData.append("file", this.selectedFile);
            formData.append("card_slug", this.cardSlug.trim());
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postForm("/api/staging", formData, csrf);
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
              const message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              this.uploadError = message;
              this.hasUploadError = true;
              return;
            }
            this.resetUploadForm();
            this.setStatus("Staged PDF uploaded.");
            await this.loadStaging();
          } catch (error) {
            this.uploadError = GENERIC_ACTION_ERROR;
            this.hasUploadError = true;
          } finally {
            this.uploading = false;
            this.uploadAriaBusy = "false";
            this.recomputeUploadState();
          }
        },

        /**
         * Clear upload form after successful staging upload.
         */
        resetUploadForm: function () {
          this.selectedFile = null;
          this.fileName = "";
          this.fileHasPdfHeader = false;
          this.fileSizeLabel = "";
          this.cardSlug = "";
          this.targetKey = "";
          this.targetKeyVisible = false;
          this.hasPreflightError = false;
          this.preflightErrorText = "";
          this.collisionVisible = false;
          this.uploadDisabled = true;
          const input = document.getElementById("staging-file-input");
          if (input) {
            input.value = "";
          }
        },

        /**
         * Hand off a staged PDF to the Cards create panel.
         *
         * @param {Event} event - Click event from Use for card.
         */
        useForCard: function (event) {
          const slug = event.currentTarget.getAttribute("data-slug") || "";
          if (!slug || this.existingSlugs[slug]) {
            return;
          }
          this.$store.ographSession.handoffStagedSlug = slug;
          window.location.hash = "#/cards";
        },

        /**
         * Open staged-PDF delete confirmation modal.
         *
         * @param {Event} event - Click event.
         */
        openDeleteModal: function (event) {
          const slug = event.currentTarget.getAttribute("data-slug") || "";
          const item = this.stagedItems.find(function (candidate) {
            return candidate.cardSlug === slug;
          });
          if (!item) {
            return;
          }
          this.modalSlug = item.cardSlug;
          this.modalUrl = item.fileUrl;
          this.modalGeneration = item.generation;
          this.modalError = "";
          this.hasModalError = false;
          this.modalBusy = false;
          this.modalOpen = true;
          this.modalTrigger = event.currentTarget;
          window.setTimeout(function () {
            const cancel = document.getElementById("staging-modal-cancel");
            if (cancel) {
              cancel.focus();
            }
          }, 0);
        },

        /**
         * Close delete modal and restore focus.
         */
        closeDeleteModal: function () {
          if (this.modalBusy) {
            return;
          }
          this.modalOpen = false;
          this.modalError = "";
          this.hasModalError = false;
          const trigger = this.modalTrigger;
          this.modalTrigger = null;
          if (trigger && typeof trigger.focus === "function") {
            trigger.focus();
          }
        },

        /**
         * Handle Escape/Tab keyboard semantics inside the delete modal.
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
          const modal = document.getElementById("staging-delete-modal");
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
         * Focus staging heading after modal closure.
         */
        focusHeading: function () {
          const heading = document.getElementById("staging-heading");
          if (heading && typeof heading.focus === "function") {
            heading.focus();
          }
        },

        /**
         * Confirm deletion of selected staged PDF.
         */
        confirmDelete: async function () {
          if (this.modalBusy) {
            return;
          }
          this.modalBusy = true;
          this.modalError = "";
          this.hasModalError = false;
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postJson(
              "/api/staging/delete",
              {
                card_slug: this.modalSlug,
                expected_generation: this.modalGeneration,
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
              if (code === "staged_pdf_changed" || code === "missing_staged_pdf") {
                this.modalOpen = false;
                this.modalTrigger = null;
                this.setError(message);
                await this.loadStaging();
                this.focusHeading();
              } else {
                this.modalError = message;
                this.hasModalError = true;
              }
              return;
            }
            const warnings = (result.body && result.body.warnings) || [];
            this.modalOpen = false;
            this.modalTrigger = null;
            this.clearError();
            if (warnings.indexOf("cache_purge_failed") !== -1) {
              this.setWarning("Staged PDF was deleted, but the best-effort cache purge failed.");
            } else {
              this.clearWarning();
            }
            this.setStatus("Staged PDF deleted.");
            await this.loadStaging({ preserveWarning: true });
            this.focusHeading();
          } catch (error) {
            this.modalError = GENERIC_ACTION_ERROR;
            this.hasModalError = true;
          } finally {
            this.modalBusy = false;
          }
        },
      };
    });
  });
})();
