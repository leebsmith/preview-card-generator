"""Private namespace ownership directory adapter.

Stores the namespace directory as one JSON object in a private object-storage
bucket. Optimistic generation preconditions serialize concurrent first-sign-in
claims without exposing ownership data in the public content bucket.
"""

from __future__ import annotations

import time
from typing import Protocol

from ograph.adapters.gcs.protocol import (
    ObjectStorage,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.domain.namespace_directory import (
    NamespaceDirectoryError,
    NamespaceRecord,
    decode_namespace_directory,
    encode_namespace_directory,
    find_namespace_by_owner,
    plan_namespace_creation,
    plan_namespace_deletion,
)

NAMESPACE_DIRECTORY_KEY = "namespaces/directory.json"
DIRECTORY_MAX_ATTEMPTS = 5
DIRECTORY_CONTENT_TYPE = "application/json"
DIRECTORY_CACHE_CONTROL = "no-store"


class NamespaceDirectoryStorageError(RuntimeError):
    """Raised when the private namespace directory cannot be read or written."""


class NamespaceDirectory(Protocol):
    """Narrow namespace ownership directory interface."""

    def get_by_owner(self, owner_sub: str) -> NamespaceRecord | None:
        """Return the namespace owned by ``owner_sub`` or ``None``.

        Args:
            owner_sub: Verified Google subject identifier.

        Returns:
            Matching namespace record, or ``None`` when absent.
        """
        ...

    def get_by_slug(self, slug: str) -> NamespaceRecord | None:
        """Return the namespace record for ``slug`` or ``None``.

        Args:
            slug: Public namespace slug.

        Returns:
            Matching namespace record, or ``None`` when absent.
        """
        ...

    def create(
        self, *, slug: str, owner_sub: str, created_at: float | None = None
    ) -> NamespaceRecord:
        """Create a namespace enforcing unique slug and unique owner.

        Args:
            slug: Proposed namespace slug.
            owner_sub: Verified Google subject that will own the namespace.
            created_at: Optional timestamp override for tests.

        Returns:
            The created namespace record.

        Raises:
            NamespaceValidationError: If the slug or owner is invalid.
            NamespaceConflictError: If the slug or owner is already registered.
            NamespaceDirectoryStorageError: If the directory storage fails.
        """
        ...

    def delete_by_owner(self, owner_sub: str) -> bool:
        """Remove the namespace owned by ``owner_sub`` if present.

        Args:
            owner_sub: Verified Google subject identifier.

        Returns:
            ``True`` when a record was removed, ``False`` when none existed.

        Raises:
            NamespaceDirectoryStorageError: If the directory storage fails.
        """
        ...


class ObjectStorageNamespaceDirectory:
    """Namespace directory backed by a private ``ObjectStorage`` implementation."""

    def __init__(
        self,
        storage: ObjectStorage,
        *,
        key: str = NAMESPACE_DIRECTORY_KEY,
    ) -> None:
        """Initialize the directory adapter.

        Args:
            storage: Private object storage implementation.
            key: Object key holding the directory JSON payload.
        """
        self._storage = storage
        self._key = key

    def _read_with_generation(self) -> tuple[dict[str, NamespaceRecord], int | None]:
        """Read the directory and its generation, treating absence as empty.

        Returns:
            Tuple of parsed records and the object generation, or ``None`` when absent.

        Raises:
            NamespaceDirectoryStorageError: If storage fails or payload is malformed.
        """
        try:
            info = self._storage.head(self._key)
        except StorageError as exc:
            raise NamespaceDirectoryStorageError("namespace directory head failed") from exc
        if info is None:
            return {}, None
        try:
            data, read_info = self._storage.read(self._key)
        except StorageNotFound:
            return {}, None
        except StorageError as exc:
            raise NamespaceDirectoryStorageError("namespace directory read failed") from exc
        try:
            records = decode_namespace_directory(data)
        except NamespaceDirectoryError as exc:
            raise NamespaceDirectoryStorageError("namespace directory payload is invalid") from exc
        return records, read_info.generation

    def _write(self, records: dict[str, NamespaceRecord], generation: int | None) -> None:
        """Write the directory with a create-only or generation precondition.

        Args:
            records: Directory records to persist.
            generation: Current generation, or ``None`` for create-only.

        Raises:
            StoragePreconditionFailed: If a concurrent writer won.
            NamespaceDirectoryStorageError: If storage fails.
        """
        precondition = 0 if generation is None else generation
        try:
            self._storage.write(
                self._key,
                encode_namespace_directory(records),
                content_type=DIRECTORY_CONTENT_TYPE,
                cache_control=DIRECTORY_CACHE_CONTROL,
                if_generation_match=precondition,
            )
        except StoragePreconditionFailed:
            raise
        except StorageError as exc:
            raise NamespaceDirectoryStorageError("namespace directory write failed") from exc

    def get_by_owner(self, owner_sub: str) -> NamespaceRecord | None:
        """Return the namespace owned by ``owner_sub`` or ``None``.

        Args:
            owner_sub: Verified Google subject identifier.

        Returns:
            Matching namespace record, or ``None`` when absent.

        Raises:
            NamespaceDirectoryStorageError: If storage fails or payload is malformed.
        """
        records, _ = self._read_with_generation()
        return find_namespace_by_owner(records, owner_sub)

    def get_by_slug(self, slug: str) -> NamespaceRecord | None:
        """Return the namespace record for ``slug`` or ``None``.

        Args:
            slug: Public namespace slug.

        Returns:
            Matching namespace record, or ``None`` when absent.

        Raises:
            NamespaceDirectoryStorageError: If storage fails or payload is malformed.
        """
        records, _ = self._read_with_generation()
        return records.get(slug)

    def create(
        self, *, slug: str, owner_sub: str, created_at: float | None = None
    ) -> NamespaceRecord:
        """Create a namespace enforcing unique slug and unique owner.

        Reads the current directory, checks both uniqueness constraints in the
        pure domain, and writes back with a generation precondition. Contention
        retries the read-check-write loop a bounded number of times.

        Args:
            slug: Proposed namespace slug.
            owner_sub: Verified Google subject that will own the namespace.
            created_at: Optional timestamp override for tests.

        Returns:
            The created namespace record.

        Raises:
            NamespaceValidationError: If the slug or owner is invalid.
            NamespaceConflictError: If the slug or owner is already registered.
            NamespaceDirectoryStorageError: If storage fails or contention persists.
        """
        timestamp = time.time() if created_at is None else float(created_at)
        for _ in range(DIRECTORY_MAX_ATTEMPTS):
            records, generation = self._read_with_generation()
            updated = plan_namespace_creation(
                records,
                slug=slug,
                owner_sub=owner_sub,
                created_at=timestamp,
            )
            try:
                self._write(updated, generation)
            except StoragePreconditionFailed:
                continue
            return updated[slug]
        raise NamespaceDirectoryStorageError("namespace directory contention")

    def delete_by_owner(self, owner_sub: str) -> bool:
        """Remove the namespace owned by ``owner_sub`` if present.

        Args:
            owner_sub: Verified Google subject identifier.

        Returns:
            ``True`` when a record was removed, ``False`` when none existed.

        Raises:
            NamespaceDirectoryStorageError: If storage fails or contention persists.
        """
        for _ in range(DIRECTORY_MAX_ATTEMPTS):
            records, generation = self._read_with_generation()
            updated = plan_namespace_deletion(records, owner_sub)
            if len(updated) == len(records):
                return False
            try:
                self._write(updated, generation)
            except StoragePreconditionFailed:
                continue
            return True
        raise NamespaceDirectoryStorageError("namespace directory contention")
