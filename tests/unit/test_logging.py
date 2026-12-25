"""Unit tests for the standard-library logging boundary helper."""

from __future__ import annotations

import logging

from ograph.adapters.logging import ROOT_LOGGER_NAME, get_logger


def test_get_logger_namespaces_names_under_ograph() -> None:
    assert ROOT_LOGGER_NAME == "ograph"
    assert isinstance(get_logger("anything"), logging.Logger)
    assert get_logger("") is logging.getLogger("ograph")
    assert get_logger("ograph") is logging.getLogger("ograph")
    assert get_logger("ograph.adapters.gcs.client") is logging.getLogger(
        "ograph.adapters.gcs.client"
    )
    assert get_logger("adapters.gcs.client") is logging.getLogger("ograph.adapters.gcs.client")
    assert get_logger("custom") is logging.getLogger("ograph.custom")
