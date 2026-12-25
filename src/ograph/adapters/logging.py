"""Standard-library logging boundary for adapter and runtime diagnostics."""

from __future__ import annotations

import logging

ROOT_LOGGER_NAME = "ograph"


def get_logger(name: str) -> logging.Logger:
    """Return a logger under the shared ``ograph`` namespace.

    Uses Python's standard ``logging`` utilities only; handlers, formatting,
    and runtime configuration remain with the host process/Cloud Run.

    Args:
        name: Module or subsystem name (for example ``__name__``).

    Returns:
        Standard-library ``logging.Logger`` under ``ograph.*``.
    """
    cleaned = (name or "").strip()
    if not cleaned or cleaned == ROOT_LOGGER_NAME:
        return logging.getLogger(ROOT_LOGGER_NAME)
    if cleaned.startswith(f"{ROOT_LOGGER_NAME}."):
        suffix = cleaned[len(ROOT_LOGGER_NAME) + 1 :]
    else:
        suffix = cleaned
    return logging.getLogger(f"{ROOT_LOGGER_NAME}.{suffix}" if suffix else ROOT_LOGGER_NAME)
