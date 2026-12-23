"""Health check route."""

from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Return a simple liveness response.

    Returns:
        JSON object ``{"status": "ok"}``.
    """
    return {"status": "ok"}
