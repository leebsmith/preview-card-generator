"""Short-lived per-namespace mutation lock using GCS generation preconditions.

The lock object lives under the reserved ``_locks/<user>.lock`` prefix so it is
outside the user namespace prefix (account deletion never lists it) and is
ignored by public catalog/listing filters. ``_namespace.json`` remains the
onboarding marker deleted last by account teardown.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from ograph.adapters.gcs.protocol import (
    ObjectStorage,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.adapters.logging import get_logger
from ograph.domain.namespace import namespace_lock_key

NAMESPACE_LOCK_TTL_SECONDS = 180.0

logger = get_logger(__name__)


class NamespaceLockBusyError(RuntimeError):
    """Raised when another mutation currently holds the namespace lock."""


@dataclass(frozen=True)
class NamespaceLockHandle:
    """Generation-guarded handle for one acquired namespace lock.

    Attributes:
        key: Lock object key.
        generation: Generation of the acquired lock object.
    """

    key: str
    generation: int


def _lock_payload(owner: str, expires_at: float) -> bytes:
    """Serialize lock owner/expiry metadata.

    Args:
        owner: Random process/request owner token.
        expires_at: Unix expiry timestamp.

    Returns:
        UTF-8 JSON bytes.
    """
    return json.dumps({"owner": owner, "expires_at": expires_at}, sort_keys=True).encode("utf-8")


def acquire_namespace_lock(
    storage: ObjectStorage,
    namespace_slug: str,
    *,
    owner: str | None = None,
    ttl_seconds: float = NAMESPACE_LOCK_TTL_SECONDS,
    now: float | None = None,
) -> NamespaceLockHandle:
    """Acquire a generation-guarded short-lived namespace mutation lock.

    Args:
        storage: Object storage implementation.
        namespace_slug: Validated namespace slug.
        owner: Optional owner token for tests; random hex token by default.
        ttl_seconds: Lease duration in seconds.
        now: Optional current time override for tests.

    Returns:
        Acquired ``NamespaceLockHandle``.

    Raises:
        NamespaceLockBusyError: If a live lock is already held.
        StorageError: If storage operations fail unexpectedly.
    """
    key = namespace_lock_key(namespace_slug)
    owner_token = owner or secrets.token_hex(16)
    current = time.time() if now is None else now
    expires_at = current + ttl_seconds
    payload = _lock_payload(owner_token, expires_at)
    for _ in range(3):
        info = storage.head(key)
        if info is None:
            try:
                written = storage.write(
                    key,
                    payload,
                    content_type="application/json",
                    cache_control="no-store",
                    if_generation_match=0,
                )
                return NamespaceLockHandle(key=key, generation=written.generation)
            except StoragePreconditionFailed:
                continue
        try:
            raw, read_info = storage.read(key)
        except StorageNotFound:
            continue
        except StoragePreconditionFailed:
            continue
        try:
            parsed = json.loads(raw.decode("utf-8"))
            existing_expiry = float(parsed.get("expires_at", 0))
        except (ValueError, TypeError, UnicodeDecodeError, AttributeError):
            existing_expiry = 0.0
        if existing_expiry > current:
            raise NamespaceLockBusyError("namespace mutation lock is held")
        try:
            written = storage.write(
                key,
                payload,
                content_type="application/json",
                cache_control="no-store",
                if_generation_match=read_info.generation,
            )
            return NamespaceLockHandle(key=key, generation=written.generation)
        except StoragePreconditionFailed:
            continue
    raise NamespaceLockBusyError("namespace mutation lock contention")


def release_namespace_lock(storage: ObjectStorage, handle: NamespaceLockHandle) -> None:
    """Best-effort release of a held namespace lock by generation.

    Args:
        storage: Object storage implementation.
        handle: Lock handle returned by ``acquire_namespace_lock``.
    """
    try:
        storage.delete(handle.key, if_generation_match=handle.generation)
    except (StorageNotFound, StoragePreconditionFailed):
        return
    except StorageError:
        # Busy/expired lock cleanup is best-effort; TTL prevents permanent lockout.
        logger.warning("namespace lock release failed")
        return


@contextmanager
def namespace_lock(
    storage: ObjectStorage,
    namespace_slug: str,
    *,
    ttl_seconds: float = NAMESPACE_LOCK_TTL_SECONDS,
) -> Iterator[NamespaceLockHandle]:
    """Hold a namespace mutation lock for the duration of a storage mutation.

    Args:
        storage: Object storage implementation.
        namespace_slug: Validated namespace slug.
        ttl_seconds: Lease duration in seconds.

    Yields:
        Acquired ``NamespaceLockHandle``.

    Raises:
        NamespaceLockBusyError: If another mutation holds the lock.
    """
    handle = acquire_namespace_lock(storage, namespace_slug, ttl_seconds=ttl_seconds)
    try:
        yield handle
    finally:
        release_namespace_lock(storage, handle)
