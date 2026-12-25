"""Offline in-memory object-storage fake with fault injection hooks."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from ograph.adapters.gcs.protocol import (
    FailureTiming,
    InjectedStorageFailure,
    ObjectInfo,
    OperationName,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.domain.cards import TARGET_CACHE_CONTROL


@dataclass(frozen=True)
class FailureRule:
    """Scripted failure injection rule for the in-memory storage fake.

    Attributes:
        operation: Storage operation to match (``head``, ``read``,
            ``read_prefix``, ``write``, ``copy``, or ``delete``).
        key: Primary object key to match; for ``copy`` this is the destination key.
        timing: Raise ``before`` performing the operation or ``after`` it succeeds.
        remaining: Number of matching calls that should raise before the rule expires.
    """

    operation: OperationName
    key: str
    timing: FailureTiming = "after"
    remaining: int = 1


@dataclass(frozen=True)
class RemoveObjectHook:
    """Hook removing another object after a matching successful operation.

    Used by offline tests to simulate concurrent art deletion between publish
    steps.

    Attributes:
        operation: Operation whose success triggers the hook.
        key: Primary object key the operation must target.
        target_key: Object key to remove bypassing generation preconditions.
    """

    operation: OperationName
    key: str
    target_key: str


@dataclass(frozen=True)
class AddObjectHook:
    """Hook adding an object after a matching successful operation.

    Used by offline tests to simulate concurrent PDF appearance/dangling
    conflicts between observation and cleanup execution.

    Attributes:
        operation: Operation whose success triggers the hook.
        key: Primary object key the operation must target.
        target_key: Object key to create bypassing preconditions.
        data: Object bytes to store.
        content_type: Stored Content-Type metadata.
        cache_control: Stored Cache-Control metadata.
    """

    operation: OperationName
    key: str
    target_key: str
    data: bytes = b""
    content_type: str = "application/pdf"
    cache_control: str = TARGET_CACHE_CONTROL


ObjectHook = RemoveObjectHook | AddObjectHook


class InMemoryObjectStorage:
    """Offline in-memory implementation of ``ObjectStorage`` with fault injection.

    Supports create-only and generation-matched writes, deterministic generation
    counters, scripted before/after failures, and post-operation hooks that
    remove another key to simulate concurrent mutation.
    """

    def __init__(
        self,
        *,
        failures: Iterable[FailureRule] = (),
        hooks: Iterable[ObjectHook] = (),
    ) -> None:
        """Initialize an empty in-memory bucket.

        Args:
            failures: Scripted failure rules consumed in declaration order.
            hooks: Scripted hooks that run after matching successful operations.
        """
        self._objects: dict[str, tuple[bytes, ObjectInfo]] = {}
        self._next_generation = 1
        self._failures = list(failures)
        self._failure_counts = [rule.remaining for rule in self._failures]
        self._hooks: list[ObjectHook] = list(hooks)

    def add_failure(self, rule: FailureRule) -> None:
        """Register a scripted failure rule for subsequent matching calls.

        Args:
            rule: Failure rule to append to the active rule list.
        """
        self._failures.append(rule)
        self._failure_counts.append(rule.remaining)

    def add_hook(self, hook: ObjectHook) -> None:
        """Register a post-operation hook for subsequent matching calls.

        Args:
            hook: Remove or add hook to append to the active hook list.
        """
        self._hooks.append(hook)

    def _maybe_fail(self, operation: OperationName, key: str, timing: FailureTiming) -> None:
        """Raise an injected failure when a scripted rule matches this call.

        Args:
            operation: Storage operation currently running.
            key: Primary object key for operation matching.
            timing: Current phase (``before`` or ``after`` the operation).

        Raises:
            InjectedStorageFailure: If a matching rule has remaining uses.
        """
        for index, rule in enumerate(self._failures):
            if (
                rule.operation == operation
                and rule.key == key
                and rule.timing == timing
                and self._failure_counts[index] > 0
            ):
                self._failure_counts[index] -= 1
                raise InjectedStorageFailure(f"injected failure {timing} {operation} on {key}")

    def _run_hooks(self, operation: OperationName, key: str) -> None:
        """Run hooks registered for a successful operation on a key.

        Args:
            operation: Completed storage operation.
            key: Primary object key that was targeted.
        """
        for hook in self._hooks:
            if hook.operation == operation and hook.key == key:
                if isinstance(hook, RemoveObjectHook):
                    self._objects.pop(hook.target_key, None)
                elif isinstance(hook, AddObjectHook):
                    self._store(
                        hook.target_key,
                        hook.data,
                        content_type=hook.content_type,
                        cache_control=hook.cache_control,
                    )

    def _check_precondition(self, key: str, if_generation_match: int | None) -> None:
        """Validate a destination precondition against current object state.

        Args:
            key: Object key being created or replaced.
            if_generation_match: Expected current generation, or ``0`` for create-only.

        Raises:
            StoragePreconditionFailed: If the current state does not satisfy the precondition.
        """
        if if_generation_match is None:
            return
        existing = self._objects.get(key)
        if if_generation_match == 0:
            if existing is not None:
                raise StoragePreconditionFailed(f"object already exists: {key}")
            return
        if existing is None or existing[1].generation != if_generation_match:
            raise StoragePreconditionFailed(
                f"generation mismatch for {key}: expected {if_generation_match}"
            )

    def _store(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
    ) -> ObjectInfo:
        """Store bytes under a fresh generation and return the metadata.

        Args:
            key: Destination object key.
            data: Object bytes.
            content_type: Stored Content-Type metadata.
            cache_control: Stored Cache-Control metadata.

        Returns:
            Metadata for the newly stored object.
        """
        generation = self._next_generation
        self._next_generation += 1
        info = ObjectInfo(
            key=key,
            generation=generation,
            size=len(data),
            content_type=content_type,
            cache_control=cache_control,
        )
        self._objects[key] = (bytes(data), info)
        return info

    def seed(
        self,
        key: str,
        data: bytes,
        *,
        content_type: str,
        cache_control: str,
    ) -> ObjectInfo:
        """Seed a fresh object for offline tests using create-only semantics.

        Args:
            key: Object key to create.
            data: Object bytes.
            content_type: Stored Content-Type metadata.
            cache_control: Stored Cache-Control metadata.

        Returns:
            Metadata for the seeded object.

        Raises:
            StoragePreconditionFailed: If the key already exists.
        """
        return self.write(
            key,
            data,
            content_type=content_type,
            cache_control=cache_control,
            if_generation_match=0,
        )

    def head(self, key: str) -> ObjectInfo | None:
        """Return metadata for ``key`` or ``None`` when it does not exist.

        Args:
            key: Object key to inspect.

        Returns:
            Object metadata, or ``None`` if absent.
        """
        self._maybe_fail("head", key, "before")
        existing = self._objects.get(key)
        info = existing[1] if existing is not None else None
        self._run_hooks("head", key)
        self._maybe_fail("head", key, "after")
        return info

    def read(self, key: str) -> tuple[bytes, ObjectInfo]:
        """Read object bytes and metadata together.

        Args:
            key: Object key to read.

        Returns:
            Tuple of ``(data, object_info)``.

        Raises:
            StorageNotFound: If the object does not exist.
        """
        self._maybe_fail("read", key, "before")
        existing = self._objects.get(key)
        if existing is None:
            raise StorageNotFound(f"object not found: {key}")
        data, info = existing
        self._maybe_fail("read", key, "after")
        return data, info

    def read_prefix(self, key: str, max_bytes: int) -> tuple[bytes, ObjectInfo]:
        """Read at most ``max_bytes`` leading object bytes plus metadata.

        Args:
            key: Object key to read.
            max_bytes: Positive maximum number of leading bytes to return.

        Returns:
            Tuple of ``(prefix_data, object_info)``.

        Raises:
            ValueError: If ``max_bytes`` is not positive.
            StorageNotFound: If the object does not exist.
            InjectedStorageFailure: If a scripted failure rule triggers.
        """
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        self._maybe_fail("read_prefix", key, "before")
        existing = self._objects.get(key)
        if existing is None:
            raise StorageNotFound(f"object not found: {key}")
        data, info = existing
        self._maybe_fail("read_prefix", key, "after")
        return data[:max_bytes], info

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
            InjectedStorageFailure: If a scripted failure rule triggers.
        """
        self._maybe_fail("write", key, "before")
        self._check_precondition(key, if_generation_match)
        info = self._store(
            key,
            data,
            content_type=content_type,
            cache_control=cache_control,
        )
        self._run_hooks("write", key)
        self._maybe_fail("write", key, "after")
        return info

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
            InjectedStorageFailure: If a scripted failure rule triggers.
        """
        self._maybe_fail("copy", destination_key, "before")
        source = self._objects.get(source_key)
        if source is None:
            raise StorageNotFound(f"source object not found: {source_key}")
        source_data, source_info = source
        if (
            if_source_generation_match is not None
            and source_info.generation != if_source_generation_match
        ):
            raise StoragePreconditionFailed(
                f"source generation mismatch for {source_key}: "
                f"expected {if_source_generation_match}"
            )
        self._check_precondition(destination_key, if_generation_match)
        info = self._store(
            destination_key,
            source_data,
            content_type=content_type,
            cache_control=cache_control,
        )
        self._run_hooks("copy", destination_key)
        self._maybe_fail("copy", destination_key, "after")
        return info

    def delete(self, key: str, *, if_generation_match: int | None = None) -> None:
        """Delete an object, optionally requiring a generation match.

        Args:
            key: Object key to delete.
            if_generation_match: Required generation that must still match.

        Raises:
            StorageNotFound: If the object does not exist.
            StoragePreconditionFailed: If the recorded generation no longer matches.
            InjectedStorageFailure: If a scripted failure rule triggers.
        """
        self._maybe_fail("delete", key, "before")
        existing = self._objects.get(key)
        if existing is None:
            raise StorageNotFound(f"object not found: {key}")
        if if_generation_match is not None and existing[1].generation != if_generation_match:
            raise StoragePreconditionFailed(
                f"generation mismatch for {key}: expected {if_generation_match}"
            )
        del self._objects[key]
        self._run_hooks("delete", key)
        self._maybe_fail("delete", key, "after")

    def list(self, prefix: str) -> list[ObjectInfo]:
        """List metadata for objects whose keys start with ``prefix``.

        Args:
            prefix: Object-key prefix to match.

        Returns:
            Sorted list of ``ObjectInfo`` metadata entries.
        """
        return [self._objects[key][1] for key in sorted(self._objects) if key.startswith(prefix)]
