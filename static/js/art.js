/**
 * @file Pure client-side raster preflight helpers for Card Art uploads:
 * filename rules, magic-byte/dimension sniffing, previewer pass-window checks,
 * safe basename handling, and FileReader thumbnail creation after validation.
 */

(function () {
  "use strict";

  const MAX_RASTER_BYTES = 5 * 1024 * 1024;
  const MIN_WIDTH = 600;
  const MIN_HEIGHT = 315;
  const RATIO_MIN = 1.8;
  const RATIO_MAX = 2.05;
  const SAFE_FILENAME = /^[A-Za-z0-9][A-Za-z0-9._-]*$/;
  const EXTENSION_FORMATS = {
    ".png": "PNG",
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".webp": "WEBP",
  };

  /**
   * Convert a byte array slice to an ASCII string, preserving case.
   *
   * Case preservation is required for exact RIFF/WEBP/VP8 chunk comparisons.
   *
   * @param {Uint8Array} bytes - Source bytes.
   * @returns {string} Decoded ASCII text preserving original case.
   */
  function ascii(bytes) {
    let text = "";
    for (let index = 0; index < bytes.length; index += 1) {
      text += String.fromCharCode(bytes[index]);
    }
    return text;
  }

  /**
   * Detect disguised SVG signatures in image bytes.
   *
   * @param {Uint8Array} bytes - Candidate image bytes.
   * @returns {boolean} True when bytes look like SVG.
   */
  function looksLikeSvg(bytes) {
    const headBytes = bytes.slice(0, 1024);
    let head = ascii(headBytes).trimStart().toLowerCase();
    if (head.startsWith("<svg")) {
      return true;
    }
    if (head.startsWith("<?xml")) {
      const sample = ascii(bytes.slice(0, 2048)).toLowerCase();
      return sample.indexOf("<svg") !== -1;
    }
    return false;
  }

  /**
   * Parse JPEG SOF dimensions from bytes.
   *
   * @param {Uint8Array} bytes - JPEG bytes.
   * @returns {{width: number, height: number}|null} Dimensions or null.
   */
  function jpegDimensions(bytes) {
    let index = 2;
    const length = bytes.length;
    while (index < length) {
      if (bytes[index] !== 0xff) {
        index += 1;
        continue;
      }
      while (index < length && bytes[index] === 0xff) {
        index += 1;
      }
      if (index >= length) {
        break;
      }
      const marker = bytes[index];
      index += 1;
      if (
        marker === 0x01 ||
        marker === 0xd8 ||
        marker === 0xd9 ||
        (marker >= 0xd0 && marker <= 0xd7)
      ) {
        continue;
      }
      if (marker === 0xda) {
        break;
      }
      if (index + 2 > length) {
        break;
      }
      const segmentLength = (bytes[index] << 8) | bytes[index + 1];
      if (segmentLength < 2) {
        break;
      }
      const isSof =
        (marker >= 0xc0 && marker <= 0xc3) ||
        (marker >= 0xc5 && marker <= 0xc7) ||
        (marker >= 0xc9 && marker <= 0xcb) ||
        (marker >= 0xcd && marker <= 0xcf);
      if (isSof) {
        if (index + 7 > length) {
          return null;
        }
        const height = (bytes[index + 3] << 8) | bytes[index + 4];
        const width = (bytes[index + 5] << 8) | bytes[index + 6];
        return { width: width, height: height };
      }
      index += segmentLength;
    }
    return null;
  }

  /**
   * Parse WEBP VP8/VP8L/VP8X dimensions.
   *
   * @param {Uint8Array} bytes - WEBP bytes.
   * @returns {{width: number, height: number}|null} Dimensions or null.
   */
  function webpDimensions(bytes) {
    if (bytes.length < 16) {
      return null;
    }
    const chunk = ascii(bytes.slice(12, 16));
    if (chunk === "VP8X") {
      if (bytes.length < 30) {
        return null;
      }
      const width = 1 + (bytes[24] | (bytes[25] << 8) | (bytes[26] << 16));
      const height = 1 + (bytes[27] | (bytes[28] << 8) | (bytes[29] << 16));
      return { width: width, height: height };
    }
    if (chunk === "VP8 ") {
      if (
        bytes.length < 30 ||
        bytes[23] !== 0x9d ||
        bytes[24] !== 0x01 ||
        bytes[25] !== 0x2a
      ) {
        return null;
      }
      const width = (bytes[26] | (bytes[27] << 8)) & 0x3fff;
      const height = (bytes[28] | (bytes[29] << 8)) & 0x3fff;
      return { width: width, height: height };
    }
    if (chunk === "VP8L") {
      if (bytes.length < 25 || bytes[20] !== 0x2f) {
        return null;
      }
      const bits =
        (bytes[21] | (bytes[22] << 8) | (bytes[23] << 16) | (bytes[24] << 24)) >>> 0;
      const width = (bits & 0x3fff) + 1;
      const height = ((bits >>> 14) & 0x3fff) + 1;
      return { width: width, height: height };
    }
    return null;
  }

  /**
   * Sniff raster format and dimensions from magic bytes (no size/policy checks).
   *
   * @param {Uint8Array} bytes - Candidate image bytes.
   * @returns {{format: string, width: number, height: number}|null} Sniffed info.
   */
  function sniffImage(bytes) {
    if (!bytes || bytes.length === 0) {
      return null;
    }
    if (looksLikeSvg(bytes)) {
      return null;
    }
    if (
      bytes.length >= 24 &&
      bytes[0] === 0x89 &&
      bytes[1] === 0x50 &&
      bytes[2] === 0x4e &&
      bytes[3] === 0x47 &&
      bytes[4] === 0x0d &&
      bytes[5] === 0x0a &&
      bytes[6] === 0x1a &&
      bytes[7] === 0x0a
    ) {
      const width =
        ((bytes[16] << 24) | (bytes[17] << 16) | (bytes[18] << 8) | bytes[19]) >>> 0;
      const height =
        ((bytes[20] << 24) | (bytes[21] << 16) | (bytes[22] << 8) | bytes[23]) >>> 0;
      if (width > 0 && height > 0) {
        return { format: "PNG", width: width, height: height };
      }
      return null;
    }
    if (bytes[0] === 0xff && bytes[1] === 0xd8) {
      const dims = jpegDimensions(bytes);
      if (dims && dims.width > 0 && dims.height > 0) {
        return { format: "JPEG", width: dims.width, height: dims.height };
      }
      return null;
    }
    if (
      bytes.length >= 12 &&
      ascii(bytes.slice(0, 4)) === "RIFF" &&
      ascii(bytes.slice(8, 12)) === "WEBP"
    ) {
      const dims = webpDimensions(bytes);
      if (dims && dims.width > 0 && dims.height > 0) {
        return { format: "WEBP", width: dims.width, height: dims.height };
      }
      return null;
    }
    return null;
  }

  /**
   * Extract the final path segment from a browser-supplied filename.
   *
   * @param {string} filename - Raw filename.
   * @returns {string} Basename after stripping / and \ directories.
   */
  function basename(filename) {
    if (!filename) {
      return "";
    }
    const normalized = filename.replace(/\\/g, "/");
    const parts = normalized.split("/");
    return parts[parts.length - 1] || "";
  }

  /**
   * Validate a target art filename with the same rules as domain/cards.py.
   *
   * @param {string} filename - Candidate target filename.
   * @returns {string|null} Error message or null when valid.
   */
  function validateArtFilename(filename) {
    if (!filename) {
      return "Art filename is required.";
    }
    if (
      filename.indexOf("/") !== -1 ||
      filename.indexOf("\\") !== -1 ||
      filename.indexOf("..") !== -1 ||
      filename.indexOf("?") !== -1 ||
      filename.indexOf("#") !== -1 ||
      filename.indexOf("\u0000") !== -1
    ) {
      return "Art filename must not contain path separators, traversal, or query characters.";
    }
    if (filename === "_namespace.json" || filename.startsWith("_")) {
      return "Art filename uses a reserved name.";
    }
    if (!SAFE_FILENAME.test(filename)) {
      return "Art filename must match ^[A-Za-z0-9][A-Za-z0-9._-]*$.";
    }
    const lower = filename.toLowerCase();
    const extensions = Object.keys(EXTENSION_FORMATS);
    let hasKnownExtension = false;
    for (let index = 0; index < extensions.length; index += 1) {
      if (lower.endsWith(extensions[index])) {
        hasKnownExtension = true;
      }
    }
    if (!hasKnownExtension) {
      return "Art filename must end with .png, .jpg, .jpeg, or .webp.";
    }
    return null;
  }

  /**
   * Extract the expected format from a filename extension.
   *
   * @param {string} filename - Art filename.
   * @returns {string|null} Expected format or null.
   */
  function extensionFormat(filename) {
    const dot = filename.lastIndexOf(".");
    if (dot === -1) {
      return null;
    }
    const extension = filename.slice(dot).toLowerCase();
    return EXTENSION_FORMATS[extension] || null;
  }

  /**
   * Run full client preflight against an uploaded file and target filename.
   *
   * @param {{size: number}} file - Browser File object.
   * @param {string} targetFilename - Editable target filename.
   * @param {Uint8Array} bytes - File bytes (only read after size check).
   * @returns {{ok: boolean, errors: Array<string>, info: Object|null}} Preflight result.
   */
  function validateSelection(file, targetFilename, bytes) {
    const errors = [];
    if (file.size > MAX_RASTER_BYTES) {
      errors.push("Image exceeds the 5242880 byte upload limit.");
      return { ok: false, errors: errors, info: null };
    }
    if (!bytes || bytes.length === 0) {
      errors.push("Image file is empty.");
      return { ok: false, errors: errors, info: null };
    }
    if (looksLikeSvg(bytes)) {
      errors.push("SVG preview images are not supported.");
      return { ok: false, errors: errors, info: null };
    }
    const info = sniffImage(bytes);
    if (!info) {
      errors.push("Only complete PNG, JPEG, and WEBP raster images are supported.");
      return { ok: false, errors: errors, info: null };
    }
    const filenameError = validateArtFilename(targetFilename);
    if (filenameError) {
      errors.push(filenameError);
    }
    const expected = extensionFormat(targetFilename);
    if (expected && expected !== info.format) {
      errors.push("File extension does not match the sniffed " + info.format + " content.");
    }
    if (info.width < MIN_WIDTH || info.height < MIN_HEIGHT) {
      errors.push("Image must be at least 600x315 pixels.");
    }
    const ratio = info.width / info.height;
    if (ratio < RATIO_MIN || ratio > RATIO_MAX) {
      errors.push("Image aspect ratio must be between 1.80 and 2.05.");
    }
    return { ok: errors.length === 0, errors: errors, info: info };
  }

  /**
   * Read file bytes as a Uint8Array.
   *
   * @param {File} file - Browser File object.
   * @returns {Promise<Uint8Array>} File bytes.
   * @throws {Error} When ArrayBuffer reading fails.
   */
  async function readBytes(file) {
    return new Uint8Array(await file.arrayBuffer());
  }

  /**
   * Read a data-URL thumbnail with FileReader after preflight validation passes.
   *
   * @param {File} file - Validated browser File object.
   * @returns {Promise<string>} Data URL string.
   * @throws {Error} When FileReader fails.
   */
  function readThumbnail(file) {
    return new Promise(function (resolve, reject) {
      const reader = new FileReader();
      reader.onload = function () {
        resolve(String(reader.result || ""));
      };
      reader.onerror = function () {
        reject(new Error("Unable to read preview image."));
      };
      reader.readAsDataURL(file);
    });
  }

  window.ographArt = {
    MAX_RASTER_BYTES: MAX_RASTER_BYTES,
    MIN_WIDTH: MIN_WIDTH,
    MIN_HEIGHT: MIN_HEIGHT,
    RATIO_MIN: RATIO_MIN,
    RATIO_MAX: RATIO_MAX,
    sniffImage: sniffImage,
    validateSelection: validateSelection,
    validateArtFilename: validateArtFilename,
    basename: basename,
    readBytes: readBytes,
    readThumbnail: readThumbnail,
  };
})();
