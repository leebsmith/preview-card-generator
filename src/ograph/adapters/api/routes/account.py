"""Account deletion route with typed confirmation and marker-last teardown."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import (
    SessionContext,
    namespace_write_lock,
    require_session,
)
from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import (
    AccountDeleteRequest,
    AccountDeleteResponse,
    DeletedAccountSummary,
)
from ograph.adapters.api.security import clear_session_cookie
from ograph.adapters.gcs import (
    NamespaceLockHandle,
    ObjectStorage,
    PurgeFn,
    StorageError,
    execute_account_deletion_plan,
)
from ograph.adapters.namespace_directory import NamespaceDirectoryStorageError
from ograph.domain.account import (
    AccountDeletionError,
    plan_account_deletion,
)

router = APIRouter()

CONFIRMATION_MISMATCH_MESSAGE = (
    "Type your namespace slug exactly as shown to confirm account deletion."
)
ACCOUNT_DELETION_FAILED_MESSAGE = (
    "Account deletion did not finish. Your session is still active; retry to clean up."
)


@router.post("/api/account/delete", response_model=AccountDeleteResponse)
def delete_account(
    request: Request,
    response: Response,
    payload: AccountDeleteRequest,
    session: Annotated[SessionContext, Depends(require_session)],
    _lock: Annotated[NamespaceLockHandle, Depends(namespace_write_lock)],
) -> AccountDeleteResponse:
    """Delete all owned namespace objects, clearing the session on success.

    Lists the exact trailing-slash owned prefix, requires the typed
    ``namespace_slug`` to match the authenticated session, executes marker-last
    teardown with a second prefix-listing verification pass, and clears the
    session cookie only after storage deletion commits. Purge failures are
    non-fatal warnings; partial storage failures retain the session and marker
    for idempotent retry.

    Args:
        request: Incoming HTTP request carrying storage/purge/settings state.
        response: Response used to clear the session cookie on success.
        payload: Typed namespace confirmation body.
        session: Validated authenticated session context.
        _lock: Acquired per-namespace mutation lock.

    Returns:
        Deleted summary and non-fatal warnings.

    Raises:
        ApiError: HTTP 400 on confirmation mismatch; HTTP 500 on listing,
            planning, or teardown failure with the session retained.
    """
    user = session.namespace_slug
    if payload.namespace_slug != user:
        raise ApiError(400, "confirmation_mismatch", CONFIRMATION_MISMATCH_MESSAGE)
    settings: ApiSettings = request.app.state.settings
    storage: ObjectStorage = request.app.state.storage
    purge: PurgeFn | None = request.app.state.purge
    try:
        infos = storage.list(f"{user}/")
    except StorageError as exc:
        raise ApiError(500, "account_deletion_failed", ACCOUNT_DELETION_FAILED_MESSAGE) from exc
    try:
        plan = plan_account_deletion(
            user,
            [(info.key, info.generation) for info in infos],
            settings.base_url,
        )
    except AccountDeletionError as exc:
        raise ApiError(500, exc.code, exc.message) from exc
    try:
        outcome = execute_account_deletion_plan(storage, plan, purge=purge)
    except AccountDeletionError as exc:
        raise ApiError(500, exc.code, exc.message) from exc
    directory = request.app.state.namespace_directory
    try:
        directory.delete_by_owner(session.sub)
    except NamespaceDirectoryStorageError as exc:
        raise ApiError(500, "account_deletion_failed", ACCOUNT_DELETION_FAILED_MESSAGE) from exc
    clear_session_cookie(response, settings)
    return AccountDeleteResponse(
        deleted=DeletedAccountSummary(
            namespace_slug=user,
            object_count=len(outcome.removed_keys),
        ),
        warnings=list(outcome.warnings),
    )
