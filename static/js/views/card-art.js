/**
 * @file Card Art view Alpine component: validated upload preflight, listing,
 * orphan filter, copy URL, and orphan deletion modal.
 */

(function () {
  "use strict";

  const DUPLICATE_ART_MESSAGE =
    "An art file named {filename} already exists. Filenames are immutable; choose a different filename, or delete the existing file if it is unreferenced.";
  const ART_COPY_FALLBACK_MESSAGE =
    "Clipboard access failed. Select and copy the art URL manually.";
  const GENERIC_ACTION_ERROR = "The action could not be completed. Please try again.";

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
     * Register Card Art view component via Alpine.data().
     *
     * @returns {Object} Reactive state and methods.
     */
    Alpine.data("cardArtView", function () {
      return {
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
         * Wire route event listener, modal keyboard handling, and file input.
         */
        init: function () {
          const self = this;
          window.addEventListener("ograph:route-changed", function (event) {
            self.handleRoute(event.detail);
          });
          document.addEventListener("keydown", function (event) {
            if (self.artModalOpen) {
              self.handleModalKeydown(event);
            }
          });
          const fileInput = document.getElementById("art-file-input");
          if (fileInput) {
            fileInput.addEventListener("change", function (event) {
              self.handleArtFileChange(event);
            });
          }
        },

        /**
         * React to authenticated route changes.
         *
         * @param {{route: string, authenticated: boolean}} detail - Route detail.
         */
        handleRoute: function (detail) {
          if (!detail.authenticated) {
            this.reset();
            return;
          }
          if (detail.route === "#/card-art") {
            this.loadArt();
          }
        },

        /**
         * Clear all in-memory Card Art state, upload draft, modals, and input.
         */
        reset: function () {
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
         * Set inline Card Art error banner.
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
         * Set inline Card Art warning banner.
         *
         * @param {string} message - Warning message.
         */
        setArtWarning: function (message) {
          this.artWarning = message;
          this.artHasWarning = true;
        },

        /**
         * Clear inline Card Art warning banner.
         */
        clearArtWarning: function () {
          this.artWarning = "";
          this.artHasWarning = false;
        },

        /**
         * Set polite Card Art status message.
         *
         * @param {string} message - Status message.
         */
        setArtStatus: function (message) {
          this.artStatus = message;
          this.artHasStatus = Boolean(message);
        },

        /**
         * Clear upload error banner.
         */
        clearArtUploadError: function () {
          this.artUploadError = "";
          this.artUploadHasError = false;
        },

        /**
         * Load owned card art and reference/orphan state from the API.
         */
        loadArt: async function () {
          this.artLoading = true;
          this.artOrphanCountAvailable = false;
          this.artOrphanCountUnavailable = false;
          this.clearArtError();
          try {
            const result = await window.ographApi.getJson("/api/art");
            if (window.ographAuthFailure && window.ographAuthFailure(result)) {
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
         * Recompute sorted/filtered Card Art rows and counts.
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
            orphans.length === 1
              ? "1 orphan art file"
              : String(orphans.length) + " orphan art files";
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
              referenceSummary: "Used by " + String(referenced.length) + " card(s)",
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
         * Apply orphan-only filter.
         */
        applyArtFilter: function () {
          this.recomputeArtView();
        },

        /**
         * Handle file-picker selection with size guard before reading bytes.
         *
         * @param {Event} event - Change event.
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
         * @param {boolean} allowThumbnail - Whether to read thumbnail when valid.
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
         * Re-run preflight when editable target filename changes.
         */
        handleArtFilenameInput: async function () {
          const hadPreview = this.artPreviewVisible;
          await this.refreshArtPreflight(!hadPreview);
        },

        /**
         * Upload selected art using shared multipart helper.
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
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postForm("/api/art", formData, csrf);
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
              const code = result.body && result.body.error ? result.body.error.code : "";
              let message =
                result.body && result.body.error && result.body.error.message
                  ? result.body.error.message
                  : GENERIC_ACTION_ERROR;
              if (code === "art_exists") {
                message = DUPLICATE_ART_MESSAGE.replace("{filename}", this.artFilename.trim());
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
         * Clear only the upload form/preview after success.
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
         * Open delete confirmation modal for orphan art.
         *
         * @param {Event} event - Click event.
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
         * Close delete modal and restore focus to trigger.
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
         * Handle Escape/Tab keyboard semantics for the delete modal.
         *
         * @param {KeyboardEvent} event - Keydown event.
         */
        handleModalKeydown: function (event) {
          if (event.key === "Escape") {
            this.closeArtModal();
            return;
          }
          if (event.key !== "Tab") {
            return;
          }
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
         * Move focus to Card Art heading after modal closure.
         */
        focusCardArtHeading: function () {
          const heading = document.getElementById("card-art-heading");
          if (heading && typeof heading.focus === "function") {
            heading.focus();
          }
        },

        /**
         * Confirm deletion of selected orphan art.
         */
        confirmArtDelete: async function () {
          if (this.artModalDeleting) {
            return;
          }
          this.artModalDeleting = true;
          this.artModalHasError = false;
          this.artModalError = "";
          try {
            const csrf = this.$store.ographSession.csrfToken;
            const result = await window.ographApi.postJson(
              "/api/art/delete",
              {
                filename: this.artModalFilename,
                expected_generation: this.artModalGeneration,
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
         * Copy art URL to clipboard with selectable fallback.
         *
         * @param {Event} event - Click event.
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
      };
    });
  });
})();
