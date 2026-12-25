"""Publish, cleanup, and account-deletion execution over ObjectStorage."""

from __future__ import annotations

from dataclasses import dataclass, replace

from ograph.adapters.gcs.protocol import (
    ObjectInfo,
    ObjectStorage,
    PurgeFn,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.adapters.logging import get_logger
from ograph.domain.account import AccountDeletionError, AccountDeletionPlan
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

logger = get_logger(__name__)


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
            except Exception as exc:
                logger.warning("rollback delete failed: %s", type(exc).__name__)
                warnings.append("rollback_delete_failed")
        elif isinstance(effect, PurgeUrls):
            if purge is not None:
                try:
                    purge(effect.urls)
                except Exception:
                    logger.warning("rollback cache purge failed")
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
        except Exception as exc:
            logger.warning("publish recovery head check failed: %s", type(exc).__name__)
            return progress
        if committed is not None:
            return replace(progress, content_pdf_generation=committed.generation)
    elif isinstance(step, WriteCardHtml) and progress.card_html_generation is None:
        try:
            committed = storage.head(step.key)
        except Exception as exc:
            logger.warning("publish recovery head check failed: %s", type(exc).__name__)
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
                    logger.warning("cache purge failed after publish")
                    warnings.append("cache_purge_failed")
                else:
                    logger.warning("staged PDF cleanup failed after publish")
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


def _delete_conflict(
    plan: CardDeletePlan | DanglingPdfCleanupPlan | StagedPdfDeletePlan,
    key: str,
) -> tuple[str, str]:
    """Return a specific conflict code/message for a delete precondition failure.

    Args:
        plan: Active cleanup plan.
        key: Object key whose generation precondition failed.

    Returns:
        Tuple ``(code, message)``.
    """
    if isinstance(plan, StagedPdfDeletePlan):
        return ("staged_pdf_changed", "Staged PDF changed; refresh and try again.")
    if isinstance(plan, CardDeletePlan):
        if key == plan.content_pdf_key:
            return ("pdf_changed", "The linked PDF changed; refresh and try again.")
        if key == plan.card_html_key:
            return ("card_changed", "Card changed; refresh and try again.")
    if isinstance(plan, DanglingPdfCleanupPlan):
        return ("pdf_changed", "The dangling PDF changed; refresh and try again.")
    return ("conflict", "Resource changed during deletion; refresh and try again.")


def execute_account_deletion_plan(
    storage: ObjectStorage,
    plan: AccountDeletionPlan,
    *,
    purge: PurgeFn | None = None,
) -> CleanupOutcome:
    """Execute marker-last account teardown with a verification list pass.

    Deletes non-marker objects, then performs a second full prefix listing
    before deleting ``_namespace.json`` last. Any concurrent/unexpected object
    aborts with the marker and session preserved for retry. Purge failures are
    non-fatal ``cache_purge_failed`` warnings.

    Args:
        storage: Object storage implementation.
        plan: Account teardown plan.
        purge: Optional cache-purge callback.

    Returns:
        ``CleanupOutcome`` with removed keys and warnings.

    Raises:
        AccountDeletionError: If any storage operation or verification fails.
    """
    removed: list[str] = []
    warnings: list[str] = []

    for key, generation in plan.delete_steps:
        try:
            storage.delete(key, if_generation_match=generation)
            removed.append(key)
        except StorageNotFound:
            continue
        except StoragePreconditionFailed as exc:
            raise AccountDeletionError(
                "Account deletion failed: an object changed; refresh and retry.",
                removed_count=len(removed),
            ) from exc
        except Exception as exc:
            logger.warning("account deletion delete failed: %s", type(exc).__name__)
            raise AccountDeletionError(
                "Account deletion failed; retry to finish cleaning up.",
                removed_count=len(removed),
            ) from exc

    try:
        remaining = storage.list(plan.prefix)
    except Exception as exc:
        logger.warning("account deletion verification failed: %s", type(exc).__name__)
        raise AccountDeletionError(
            "Account deletion verification failed; retry to finish cleaning up.",
            removed_count=len(removed),
        ) from exc

    marker_info = None
    unexpected: list[str] = []
    for info in remaining:
        if (
            info.key == plan.marker_key
            and plan.marker_generation is not None
            and info.generation == plan.marker_generation
        ):
            marker_info = info
            continue
        unexpected.append(info.key)
    if unexpected:
        logger.warning("account deletion aborted: unexpected objects remain")
        raise AccountDeletionError(
            "Account deletion aborted: namespace contents changed concurrently; retry.",
            removed_count=len(removed),
        )

    if plan.marker_generation is not None and marker_info is not None:
        try:
            storage.delete(plan.marker_key, if_generation_match=marker_info.generation)
            removed.append(plan.marker_key)
        except StorageNotFound:
            pass
        except StoragePreconditionFailed as exc:
            raise AccountDeletionError(
                "Account deletion failed: namespace marker changed; retry.",
                removed_count=len(removed),
            ) from exc
        except Exception as exc:
            try:
                still_marker = storage.head(plan.marker_key)
            except Exception:
                still_marker = object()
            if still_marker is not None:
                logger.warning("account deletion marker delete failed: %s", type(exc).__name__)
                raise AccountDeletionError(
                    "Account deletion failed; retry to finish cleaning up.",
                    removed_count=len(removed),
                ) from exc
            removed.append(plan.marker_key)

    if purge is not None and plan.purge_urls:
        try:
            purge(plan.purge_urls)
        except Exception:
            logger.warning("account deletion cache purge failed")
            warnings.append("cache_purge_failed")
    return CleanupOutcome(removed_keys=tuple(removed), warnings=tuple(warnings))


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
                    code, message = _delete_conflict(plan, step.key)
                    raise CleanupConflict(code, message) from exc
            elif isinstance(step, PurgeUrls):
                if purge is not None:
                    try:
                        purge(step.urls)
                    except Exception:
                        logger.warning("cleanup cache purge failed")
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
