"""Storage protocol, exceptions, and value types for card-storage adapters."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol

PurgeFn = Callable[[tuple[str, ...]], None]
FailureTiming = Literal["before", "after"]
OperationName = Literal["head", "read", "read_prefix", "write", "copy", "delete"]


class StorageError(Exception):
    """Base class for storage adapter errors."""


class StorageNotFound(StorageError):
    """Raised when an object does not exist for a read, copy source, or delete."""


class StoragePreconditionFailed(StorageError):
    """Raised when a generation precondition is not satisfied."""


class InjectedStorageFailure(RuntimeError):
    """Raised by the in-memory fake when a scripted failure hook triggers."""


@dataclass(frozen=True)
class ObjectInfo:
    """Metadata snapshot for one stored object.

    Attributes:
        key: Object key within the bucket.
        generation: Monotonic generation used for preconditions.
        size: Object byte size.
        content_type: Stored Content-Type metadata.
        cache_control: Stored Cache-Control metadata.
    """

    key: str
    generation: int
    size: int
    content_type: str
    cache_control: str


class ObjectStorage(Protocol):
    """Narrow synchronous object-storage protocol used by publish execution."""

    def head(self, key: str) -> ObjectInfo | None:
        """Return metadata for ``key`` or ``None`` when it does not exist.

        Args:
            key: Object key to inspect.

        Returns:
            Object metadata, or ``None`` if absent.
        """
        ...

    def read(self, key: str) -> tuple[bytes, ObjectInfo]:
        """Read object bytes and metadata together.

        Args:
            key: Object key to read.

        Returns:
            Tuple of ``(data, object_info)``.

        Raises:
            StorageNotFound: If the object does not exist.
        """
        ...

    def read_prefix(self, key: str, max_bytes: int) -> tuple[bytes, ObjectInfo]:
        """Read at most ``max_bytes`` leading object bytes plus metadata.

        Used for header sniffing of large immutable objects without downloading
        full payloads. The read remains generation-guarded against concurrent
        replacement.

        Args:
            key: Object key to read.
            max_bytes: Positive maximum number of leading bytes to return.

        Returns:
            Tuple of ``(prefix_data, object_info)`` where ``prefix_data`` has
            at most ``max_bytes`` bytes (fewer when the object is smaller).

        Raises:
            ValueError: If ``max_bytes`` is not positive.
            StorageNotFound: If the object does not exist.
        """
        ...

    def write(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
        if_generation_match: int | None = None,
    ) -> ObjectInfo:
        """Create or replace an object subject to a generation precondition.

        Args:
            key: Destination object key.
            data: Object bytes to store.
            content_type: Stored Content-Type metadata.
            cache_control: Stored Cache-Control metadata.
            if_generation_match: Required precondition; ``0`` means create only.

        Returns:
            Metadata for the stored object including its new generation.

        Raises:
            StoragePreconditionFailed: If the precondition is not satisfied.
        """
        ...

    def copy(
        self,
        source_key: str,
        destination_key: str,
        *,
        content_type: str,
        cache_control: str,
        if_source_generation_match: int | None = None,
        if_generation_match: int | None = None,
    ) -> ObjectInfo:
        """Copy an object to a new key subject to source and destination preconditions.

        Args:
            source_key: Source object key.
            destination_key: Destination object key.
            content_type: Stored Content-Type metadata on the destination.
            cache_control: Stored Cache-Control metadata on the destination.
            if_source_generation_match: Required source generation, if any.
            if_generation_match: Required destination precondition; ``0`` means create only.

        Returns:
            Metadata for the copied destination object.

        Raises:
            StorageNotFound: If the source object does not exist.
            StoragePreconditionFailed: If either generation precondition fails.
        """
        ...

    def delete(self, key: str, *, if_generation_match: int | None = None) -> None:
        """Delete an object, optionally requiring a generation match.

        Args:
            key: Object key to delete.
            if_generation_match: Required generation that must still match.

        Raises:
            StorageNotFound: If the object does not exist.
            StoragePreconditionFailed: If the recorded generation no longer matches.
        """
        ...

    def list(self, prefix: str) -> list[ObjectInfo]:
        """List metadata for objects whose keys start with ``prefix``.

        Args:
            prefix: Object-key prefix to list (callers include a trailing ``/``
                for direct-child listings).

        Returns:
            Sorted list of ``ObjectInfo`` metadata entries.
        """
        ...
