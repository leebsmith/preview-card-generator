"""Real Google Cloud Storage adapter implementing the ObjectStorage protocol."""

from __future__ import annotations

from typing import Any

from google.api_core import exceptions as google_exceptions

from ograph.adapters.gcs.protocol import (
    ObjectInfo,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.adapters.logging import get_logger

DEFAULT_GCS_TIMEOUT_SECONDS = 10.0
DEFAULT_GCS_TRANSFER_TIMEOUT_SECONDS = 60.0

logger = get_logger(__name__)


class GoogleCloudStorage:
    """ObjectStorage implementation backed by Google Cloud Storage.

    Uses Application Default Credentials via the official ``google-cloud-storage``
    client. Tests inject an offline fake bucket SDK object; no network calls are
    made by construction.
    """

    def __init__(
        self,
        bucket: Any,
        *,
        timeout_seconds: float | None = None,
        metadata_timeout_seconds: float = DEFAULT_GCS_TIMEOUT_SECONDS,
        transfer_timeout_seconds: float = DEFAULT_GCS_TRANSFER_TIMEOUT_SECONDS,
    ) -> None:
        """Initialize around a bucket-like SDK object.

        Args:
            bucket: ``google.cloud.storage.Bucket`` or an offline test double.
            timeout_seconds: Optional single timeout overriding both metadata
                and transfer operations (preserved for callers/tests).
            metadata_timeout_seconds: Timeout for head/list/delete/copy metadata.
            transfer_timeout_seconds: Timeout for object payload transfers.
        """
        self._bucket = bucket
        if timeout_seconds is not None:
            self._metadata_timeout = timeout_seconds
            self._transfer_timeout = timeout_seconds
        else:
            self._metadata_timeout = metadata_timeout_seconds
            self._transfer_timeout = transfer_timeout_seconds

    @classmethod
    def from_settings(
        cls,
        project_id: str,
        bucket_name: str,
        *,
        timeout_seconds: float | None = None,
        metadata_timeout_seconds: float = DEFAULT_GCS_TIMEOUT_SECONDS,
        transfer_timeout_seconds: float = DEFAULT_GCS_TRANSFER_TIMEOUT_SECONDS,
    ) -> GoogleCloudStorage:
        """Construct using Application Default Credentials.

        Args:
            project_id: Google Cloud project ID.
            bucket_name: Scoped bucket name (``ograph.blog`` in production).
            timeout_seconds: Optional single timeout overriding both operations.
            metadata_timeout_seconds: Timeout for metadata operations.
            transfer_timeout_seconds: Timeout for object payload transfers.

        Returns:
            Configured ``GoogleCloudStorage`` instance.
        """
        from google.cloud import storage

        client = storage.Client(project=project_id)
        return cls(
            client.bucket(bucket_name),
            timeout_seconds=timeout_seconds,
            metadata_timeout_seconds=metadata_timeout_seconds,
            transfer_timeout_seconds=transfer_timeout_seconds,
        )

    @staticmethod
    def _info(blob: Any) -> ObjectInfo:
        """Convert an SDK blob into immutable protocol metadata.

        Args:
            blob: GCS blob-like object.

        Returns:
            ``ObjectInfo`` with safely converted integer generation/size.
        """
        try:
            generation = int(getattr(blob, "generation", 0) or 0)
        except (TypeError, ValueError):
            generation = 0
        try:
            size = int(getattr(blob, "size", 0) or 0)
        except (TypeError, ValueError):
            size = 0
        content_type = str(getattr(blob, "content_type", "") or "")
        cache_control = str(getattr(blob, "cache_control", "") or "")
        return ObjectInfo(
            key=str(getattr(blob, "name", "")),
            generation=generation,
            size=size,
            content_type=content_type,
            cache_control=cache_control,
        )

    @staticmethod
    def _raise_mapped(operation: str, exc: Exception) -> None:
        """Map GCS SDK exceptions without leaking raw backend details.

        Args:
            operation: Operation name for a sanitized message.
            exc: Caught SDK/transport exception.

        Raises:
            StorageNotFound: For GCS 404.
            StoragePreconditionFailed: For GCS 412 precondition failures.
            StorageError: For other backend errors with sanitized text.
        """
        if isinstance(exc, google_exceptions.NotFound):
            raise StorageNotFound(f"object not found during {operation}") from None
        if isinstance(exc, google_exceptions.PreconditionFailed):
            raise StoragePreconditionFailed(f"precondition failed during {operation}") from None
        logger.warning("gcs %s failed: %s", operation, type(exc).__name__)
        raise StorageError(f"GCS {operation} failed") from None

    def head(self, key: str) -> ObjectInfo | None:
        """Return metadata for ``key`` or ``None`` when absent.

        Args:
            key: Object key to inspect.

        Returns:
            Object metadata or ``None``.

        Raises:
            StorageError: For sanitized backend failures.
        """
        try:
            blob = self._bucket.get_blob(key, timeout=self._metadata_timeout)
        except google_exceptions.NotFound:
            return None
        except Exception as exc:
            self._raise_mapped("head", exc)
            raise AssertionError("unreachable") from exc
        if blob is None:
            return None
        return self._info(blob)

    def read(self, key: str) -> tuple[bytes, ObjectInfo]:
        """Read object bytes and metadata.

        Args:
            key: Object key to read.

        Returns:
            Tuple of ``(data, object_info)``.

        Raises:
            StorageNotFound: If the object does not exist.
            StorageError: For sanitized backend failures.
        """
        try:
            blob = self._bucket.get_blob(key, timeout=self._metadata_timeout)
            if blob is None:
                raise StorageNotFound(f"object not found: {key}")
            data = blob.download_as_bytes(
                if_generation_match=blob.generation,
                timeout=self._transfer_timeout,
            )
            return bytes(data), self._info(blob)
        except StorageNotFound:
            raise
        except Exception as exc:
            self._raise_mapped("read", exc)
            raise AssertionError("unreachable") from exc

    def read_prefix(self, key: str, max_bytes: int) -> tuple[bytes, ObjectInfo]:
        """Read at most ``max_bytes`` leading object bytes plus metadata.

        Uses a bounded GCS range download guarded by the object's generation so
        header sniffing avoids transferring full payloads.

        Args:
            key: Object key to read.
            max_bytes: Positive maximum number of leading bytes to return.

        Returns:
            Tuple of ``(prefix_data, object_info)``.

        Raises:
            ValueError: If ``max_bytes`` is not positive.
            StorageNotFound: If the object does not exist.
            StorageError: For sanitized backend failures.
        """
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        try:
            blob = self._bucket.get_blob(key, timeout=self._metadata_timeout)
            if blob is None:
                raise StorageNotFound(f"object not found: {key}")
            info = self._info(blob)
            data = blob.download_as_bytes(
                start=0,
                end=max_bytes - 1,
                if_generation_match=blob.generation,
                timeout=self._transfer_timeout,
            )
            return bytes(data), info
        except StorageNotFound:
            raise
        except Exception as exc:
            self._raise_mapped("read_prefix", exc)
            raise AssertionError("unreachable") from exc

    def write(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
        if_generation_match: int | None = None,
    ) -> ObjectInfo:
        """Upload an object with exact metadata and optional generation precondition.

        Args:
            key: Destination object key.
            data: Object bytes.
            content_type: Stored Content-Type metadata.
            cache_control: Stored Cache-Control metadata.
            if_generation_match: Optional generation precondition (``0`` create-only).

        Returns:
            Metadata for the stored object.

        Raises:
            StoragePreconditionFailed: If the generation precondition fails.
            StorageError: For sanitized backend failures.
        """
        try:
            blob = self._bucket.blob(key)
            blob.content_type = content_type
            blob.cache_control = cache_control
            blob.upload_from_string(
                data,
                content_type=content_type,
                if_generation_match=if_generation_match,
                timeout=self._transfer_timeout,
            )
            info = self._info(blob)
            return ObjectInfo(
                key=key,
                generation=info.generation,
                size=info.size or len(data),
                content_type=content_type,
                cache_control=cache_control,
            )
        except Exception as exc:
            self._raise_mapped("write", exc)
            raise AssertionError("unreachable") from exc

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
        """Copy an object with source/destination generation preconditions.

        Uses GCS ``Bucket.copy_blob`` with ``if_source_generation_match`` and
        ``if_generation_match``; verifies source metadata and preserves exact
        Content-Type/Cache-Control metadata on the destination.

        Args:
            source_key: Source object key.
            destination_key: Destination object key.
            content_type: Expected destination Content-Type metadata.
            cache_control: Expected destination Cache-Control metadata.
            if_source_generation_match: Required source generation.
            if_generation_match: Required destination precondition.

        Returns:
            Metadata for the copied destination object.

        Raises:
            StorageNotFound: If the source does not exist.
            StoragePreconditionFailed: If either source/destination precondition fails.
            StorageError: For sanitized backend failures.
        """
        try:
            source_blob = self._bucket.get_blob(source_key, timeout=self._metadata_timeout)
            if source_blob is None:
                raise StorageNotFound(f"object not found: {source_key}")
            source_info = self._info(source_blob)
            if (
                if_source_generation_match is not None
                and source_info.generation != if_source_generation_match
            ):
                raise StoragePreconditionFailed(f"source generation mismatch for {source_key}")
            copied_blob = self._bucket.copy_blob(
                source_blob,
                self._bucket,
                new_name=destination_key,
                if_source_generation_match=if_source_generation_match,
                if_generation_match=if_generation_match,
                timeout=self._transfer_timeout,
            )
            copied_info = self._info(copied_blob)
            if (
                copied_info.content_type != content_type
                or copied_info.cache_control != cache_control
            ):
                copied_blob.content_type = content_type
                copied_blob.cache_control = cache_control
                copied_blob.patch(
                    if_generation_match=copied_info.generation,
                    timeout=self._metadata_timeout,
                )
                copied_info = self._info(copied_blob)
            return ObjectInfo(
                key=destination_key,
                generation=copied_info.generation,
                size=copied_info.size or source_info.size,
                content_type=copied_info.content_type or content_type,
                cache_control=copied_info.cache_control or cache_control,
            )
        except (StorageNotFound, StoragePreconditionFailed):
            raise
        except Exception as exc:
            self._raise_mapped("copy", exc)
            raise AssertionError("unreachable") from exc

    def delete(self, key: str, *, if_generation_match: int | None = None) -> None:
        """Delete an object with optional generation precondition.

        Args:
            key: Object key to delete.
            if_generation_match: Required generation.

        Raises:
            StorageNotFound: If the object does not exist.
            StoragePreconditionFailed: If the generation changed.
            StorageError: For sanitized backend failures.
        """
        try:
            blob = self._bucket.blob(key)
            blob.delete(if_generation_match=if_generation_match, timeout=self._metadata_timeout)
        except Exception as exc:
            self._raise_mapped("delete", exc)

    def list(self, prefix: str) -> list[ObjectInfo]:
        """List all objects matching prefix, consuming every page.

        Args:
            prefix: Object-key prefix (callers include trailing ``/``).

        Returns:
            Sorted metadata list.

        Raises:
            StorageError: For sanitized backend failures.
        """
        try:
            blobs = self._bucket.list_blobs(prefix=prefix, timeout=self._metadata_timeout)
            infos = [
                self._info(blob)
                for blob in blobs
                if str(getattr(blob, "name", "")).startswith(prefix)
            ]
            return sorted(infos, key=lambda info: info.key)
        except Exception as exc:
            self._raise_mapped("list", exc)
            raise AssertionError("unreachable") from exc
