"""Storage protocol, in-memory fake, and publish-plan executor for cards.

The real GCS client is introduced in a later milestone. This module defines the
narrow object-storage protocol the domain publish plan depends on, an offline
fake with generation preconditions and scripted failure injection, and the
adapter-side executor that applies effects and generation-scoped rollbacks.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from typing import Literal, Protocol

from ograph.domain.deletion import (
    CardDeletePlan,
    CleanupConflict,
    DanglingPdfCleanupPlan,
    StagedPdfDeletePlan,
    VerifyContentPdfState,
    VerifyObjectAbsence,
    VerifyObjectGeneration,
)
from ograph.domain.publishing import (
    CopyPdf,
    DeleteObject,
    Effect,
    PublishPlan,
    PurgeUrls,
    RunProgress,
    VerifyArtGeneration,
    WriteCardHtml,
    failure_is_fatal,
    rollback_effects,
)

PurgeFn = Callable[[tuple[str, ...]], None]
FailureTiming = Literal["before", "after"]
OperationName = Literal["head", "read", "write", "copy", "delete"]


class StorageError(Exception):
    """Base class for storage adapter errors."""


class StorageNotFound(StorageError):
    """Raised when an object does not exist for a read, copy source, or delete."""


class StoragePreconditionFailed(StorageError):
    """Raised when a generation precondition is not satisfied."""


class InjectedStorageFailure(RuntimeError):
    """Raised by the in-memory fake when a scripted failure hook triggers."""


class PublishExecutionError(Exception):
    """Raised when a fatal effect failure aborts publish after rollback.

    Attributes:
        code: Stable machine-readable error code for API mapping.
        message: Human-readable failure explanation.
        warnings: Non-fatal warnings collected before the fatal failure.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        warnings: tuple[str, ...] = (),
    ) -> None:
        """Initialize the publish execution error.

        Args:
            code: Stable machine-readable error code.
            message: Human-readable failure explanation.
            warnings: Non-fatal warnings collected during the attempt.
        """
        super().__init__(message)
        self.code = code
        self.message = message
        self.warnings = warnings


class PublishConflictError(PublishExecutionError):
    """Raised when a storage race causes a create-only precondition to fail."""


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


@dataclass(frozen=True)
class PublishOutcome:
    """Result of executing a successful publish plan.

    Attributes:
        card_html: Stored metadata for the committed card HTML object.
        content_pdf: Stored metadata for the published PDF object.
        warnings: Non-fatal warnings from purge or staged cleanup.
    """

    card_html: ObjectInfo
    content_pdf: ObjectInfo
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class FailureRule:
    """Scripted failure injection rule for the in-memory storage fake.

    Attributes:
        operation: Storage operation to match (``head``, ``read``, ``write``,
            ``copy``, or ``delete``).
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
    cache_control: str = "public, max-age=60, s-maxage=86400"


ObjectHook = RemoveObjectHook | AddObjectHook


class CleanupExecutionError(Exception):
    """Fatal cleanup execution/storage error.

    Attributes:
        code: Stable API error code.
        message: Human-readable message.
    """

    def __init__(self, code: str, message: str) -> None:
        """Initialize the cleanup error.

        Args:
            code: Stable machine-readable error code.
            message: Human-readable error message.
        """
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class CleanupOutcome:
    """Result of executing a delete/cleanup plan.

    Attributes:
        removed_keys: Keys actually deleted by this run.
        warnings: Non-fatal warnings (e.g. ``cache_purge_failed``).
    """

    removed_keys: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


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


def _run_rollback(
    storage: ObjectStorage,
    effects: tuple[Effect, ...],
    purge: PurgeFn | None,
) -> tuple[str, ...]:
    """Apply rollback effects best-effort and collect non-fatal warnings.

    Args:
        storage: Storage implementation used for delete effects.
        effects: Ordered rollback effects from the pure domain helper.
        purge: Optional cache-purge callback.

    Returns:
        Warnings for rollback steps that failed.
    """
    warnings: list[str] = []
    for effect in effects:
        if isinstance(effect, DeleteObject):
            try:
                storage.delete(effect.key, if_generation_match=effect.if_generation_match)
            except StorageNotFound:
                continue
            except Exception:
                warnings.append("rollback_delete_failed")
        elif isinstance(effect, PurgeUrls):
            if purge is not None:
                try:
                    purge(effect.urls)
                except Exception:
                    warnings.append("cache_purge_failed")
    return tuple(warnings)


def _translate_fatal_error(
    exc: Exception,
    warnings: tuple[str, ...],
) -> PublishExecutionError:
    """Map a raw fatal execution exception to a typed publish error.

    Args:
        exc: Underlying exception raised by a storage step or verification.
        warnings: Warnings collected so far in the attempt.

    Returns:
        A typed ``PublishExecutionError`` (or ``PublishConflictError``).
    """
    if isinstance(exc, PublishExecutionError):
        return PublishExecutionError(exc.code, exc.message, warnings=warnings)
    if isinstance(exc, StoragePreconditionFailed):
        return PublishConflictError("conflict", str(exc), warnings=warnings)
    if isinstance(exc, StorageNotFound):
        return PublishExecutionError("missing_resource", str(exc), warnings=warnings)
    return PublishExecutionError("storage_failure", str(exc), warnings=warnings)


def _recover_committed_write(
    storage: ObjectStorage,
    step: Effect,
    exc: Exception,
    progress: RunProgress,
) -> RunProgress:
    """Detect a write that committed server-side despite an adapter error.

    When ``CopyPdf`` or ``WriteCardHtml`` raises anything other than a
    precondition failure, the object may nonetheless exist from this run. The
    executor checks with ``head`` and records that generation so rollback deletes
    only this run's object. Precondition failures are never adopted because an
    existing object predates this run.

    Args:
        storage: Storage implementation used for the recovery metadata read.
        step: Effect whose execution raised.
        exc: Exception raised by the storage call.
        progress: Generations recorded so far.

    Returns:
        Updated progress with a recovered generation when applicable.
    """
    if isinstance(exc, StoragePreconditionFailed):
        return progress
    if isinstance(step, CopyPdf) and progress.content_pdf_generation is None:
        try:
            committed = storage.head(step.destination_key)
        except Exception:
            return progress
        if committed is not None:
            return replace(progress, content_pdf_generation=committed.generation)
    elif isinstance(step, WriteCardHtml) and progress.card_html_generation is None:
        try:
            committed = storage.head(step.key)
        except Exception:
            return progress
        if committed is not None:
            return replace(progress, card_html_generation=committed.generation)
    return progress


def execute_publish_plan(
    storage: ObjectStorage,
    plan: PublishPlan,
    *,
    purge: PurgeFn | None = None,
) -> PublishOutcome:
    """Execute a publish plan with rollback on fatal failures.

    Effect failures are classified using the pure domain rules. Fatal failures
    trigger generation-scoped rollback of only objects created by this run and
    raise a typed error; purge and final staged-PDF deletion failures after
    commit are non-fatal warnings while the card remains live.

    Args:
        storage: Storage implementation used for all object effects.
        plan: Ordered effects produced by ``plan_publish``.
        purge: Optional callback receiving public URLs to purge. ``None`` skips
            cache invalidation for offline Milestone 1 execution.

    Returns:
        ``PublishOutcome`` with stored card/PDF metadata and warnings.

    Raises:
        PublishConflictError: If a create-only race causes a precondition failure.
        PublishExecutionError: If a fatal step fails after rollback.
    """
    progress = RunProgress()
    card_html_info: ObjectInfo | None = None
    content_pdf_info: ObjectInfo | None = None
    warnings: list[str] = []

    for index, step in enumerate(plan.steps):
        try:
            if isinstance(step, CopyPdf):
                content_pdf_info = storage.copy(
                    step.source_key,
                    step.destination_key,
                    content_type=step.content_type,
                    cache_control=step.cache_control,
                    if_source_generation_match=step.if_source_generation_match,
                    if_generation_match=step.if_generation_match,
                )
                progress = replace(
                    progress,
                    content_pdf_generation=content_pdf_info.generation,
                )
            elif isinstance(step, VerifyArtGeneration):
                art_info = storage.head(step.key)
                if art_info is None or art_info.generation != step.expected_generation:
                    raise PublishExecutionError(
                        "art_missing",
                        "referenced card art changed or disappeared during publish",
                    )
            elif isinstance(step, WriteCardHtml):
                card_html_info = storage.write(
                    step.key,
                    step.body.encode("utf-8"),
                    content_type=step.content_type,
                    cache_control=step.cache_control,
                    if_generation_match=step.if_generation_match,
                )
                progress = replace(
                    progress,
                    card_html_generation=card_html_info.generation,
                )
            elif isinstance(step, PurgeUrls):
                if purge is not None:
                    purge(step.urls)
            elif isinstance(step, DeleteObject):
                storage.delete(step.key, if_generation_match=step.if_generation_match)
        except Exception as exc:
            if not failure_is_fatal(plan, index):
                if isinstance(step, PurgeUrls):
                    warnings.append("cache_purge_failed")
                else:
                    warnings.append("staged_pdf_cleanup_failed")
                continue
            progress = _recover_committed_write(storage, step, exc, progress)
            rollback = rollback_effects(plan, progress, index)
            rollback_warnings = _run_rollback(storage, rollback, purge)
            all_warnings = tuple(warnings) + rollback_warnings
            raise _translate_fatal_error(exc, all_warnings) from exc

    if card_html_info is None or content_pdf_info is None:
        raise PublishExecutionError(
            "storage_failure",
            "publish plan completed without creating required objects",
            warnings=tuple(warnings),
        )
    return PublishOutcome(
        card_html=card_html_info,
        content_pdf=content_pdf_info,
        warnings=tuple(warnings),
    )


def execute_cleanup_plan(
    storage: ObjectStorage,
    plan: CardDeletePlan | DanglingPdfCleanupPlan | StagedPdfDeletePlan,
    *,
    purge: PurgeFn | None = None,
) -> CleanupOutcome:
    """Execute a card delete, dangling cleanup, or staged delete plan.

    Verification effects re-check live storage state before deletes; missing
    delete targets are tolerated for idempotent card deletion. Purge failures
    are non-fatal warnings (``cache_purge_failed``) and never roll back deletes.

    Args:
        storage: Object storage implementation.
        plan: Ordered cleanup plan from ``domain.deletion``.
        purge: Optional cache-purge callback.

    Returns:
        ``CleanupOutcome`` with actually removed keys and warnings.

    Raises:
        CleanupConflict: If a verification effect detects a concurrent change.
        CleanupExecutionError: If storage deletion/verification fails fatally.
    """
    removed: list[str] = []
    warnings: list[str] = []
    for step in plan.steps:
        try:
            if isinstance(step, VerifyContentPdfState):
                info = storage.head(step.key)
                if step.expected_pdf_absent:
                    if info is not None:
                        raise CleanupConflict(
                            "pdf_appeared",
                            "A PDF appeared for this card; refresh and try again.",
                        )
                elif step.expected_pdf_generation is not None:
                    if info is None or info.generation != step.expected_pdf_generation:
                        raise CleanupConflict(
                            "pdf_changed",
                            "The linked PDF changed or disappeared; refresh and try again.",
                        )
            elif isinstance(step, VerifyObjectAbsence):
                if storage.head(step.key) is not None:
                    raise CleanupConflict(step.conflict_code, step.message)
            elif isinstance(step, VerifyObjectGeneration):
                info = storage.head(step.key)
                if info is None or info.generation != step.expected_generation:
                    raise CleanupConflict(step.conflict_code, step.message)
            elif isinstance(step, DeleteObject):
                try:
                    storage.delete(step.key, if_generation_match=step.if_generation_match)
                    removed.append(step.key)
                except StorageNotFound:
                    continue
                except StoragePreconditionFailed as exc:
                    raise CleanupConflict(
                        "conflict",
                        "Resource changed during deletion; refresh and try again.",
                    ) from exc
            elif isinstance(step, PurgeUrls):
                if purge is not None:
                    try:
                        purge(step.urls)
                    except Exception:
                        warnings.append("cache_purge_failed")
            else:
                # Cleanup plans never contain publish-only effects.
                continue
        except CleanupConflict:
            raise
        except CleanupExecutionError:
            raise
        except StorageError as exc:
            raise CleanupExecutionError("storage_failure", str(exc)) from exc
    return CleanupOutcome(removed_keys=tuple(removed), warnings=tuple(warnings))
