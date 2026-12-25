"""Standard JSON error envelope and FastAPI exception handlers."""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from ograph.adapters.api.security import clear_session_cookie
from ograph.adapters.gcs import (
    CleanupExecutionError,
    NamespaceLockBusyError,
    PublishConflictError,
    PublishExecutionError,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.domain.account import AccountDeletionError
from ograph.domain.art import ArtReferencedError
from ograph.domain.cards import CardValidationError
from ograph.domain.deletion import CleanupConflict
from ograph.domain.publishing import CardPublishConflict, CardPublishResourceMissing


class ApiError(Exception):
    """Typed API error mapped to the standard JSON error envelope.

    Attributes:
        status_code: HTTP status code.
        code: Stable machine-readable error code.
        message: Human-readable error message.
        clear_session_cookie: Whether the error response should clear the
            signed session cookie.
    """

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        clear_session_cookie: bool = False,
    ) -> None:
        """Initialize the API error.

        Args:
            status_code: HTTP status code.
            code: Stable machine-readable error code.
            message: Human-readable error message.
            clear_session_cookie: Whether the exception handler should clear
                the signed session cookie on the emitted response.
        """
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.clear_session_cookie = clear_session_cookie


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    """Build the standard JSON error envelope.

    Args:
        status_code: HTTP status code.
        code: Stable machine-readable error code.
        message: Human-readable error message.

    Returns:
        JSON response shaped as ``{"error": {"code": ..., "message": ...}}``.
    """
    return JSONResponse(
        status_code=status_code,
        content={"error": {"code": code, "message": message}},
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Register all standard exception handlers on the application.

    Args:
        app: FastAPI application instance.
    """

    @app.exception_handler(RequestValidationError)
    def handle_request_validation(
        request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        """Translate FastAPI payload validation errors into HTTP 400 envelopes.

        Args:
            request: Incoming request.
            exc: Pydantic/FastAPI request validation error.

        Returns:
            HTTP 400 JSON error envelope.
        """
        del request
        details = []
        for error in exc.errors():
            location = ".".join(str(part) for part in error.get("loc", ()))
            details.append(f"{location}: {error.get('msg', 'invalid value')}")
        return error_response(
            400,
            "invalid_request",
            "; ".join(details) or "invalid request",
        )

    @app.exception_handler(ApiError)
    def handle_api_error(request: Request, exc: ApiError) -> JSONResponse:
        """Translate explicit API errors into their configured envelopes.

        Args:
            request: Incoming request.
            exc: API error.

        Returns:
            JSON error response with the configured status and code.
        """
        response = error_response(exc.status_code, exc.code, exc.message)
        if exc.clear_session_cookie:
            clear_session_cookie(response, request.app.state.settings)
        return response

    @app.exception_handler(CardValidationError)
    def handle_card_validation(
        request: Request,
        exc: CardValidationError,
    ) -> JSONResponse:
        """Translate domain validation errors into HTTP 400 envelopes.

        Args:
            request: Incoming request.
            exc: Domain validation error.

        Returns:
            HTTP 400 JSON error envelope.
        """
        del request
        status_code = 413 if exc.code == "pdf_too_large" else 400
        return error_response(status_code, exc.code, exc.message)

    @app.exception_handler(NamespaceLockBusyError)
    def handle_namespace_lock_busy(
        request: Request,
        exc: NamespaceLockBusyError,
    ) -> JSONResponse:
        """Translate namespace mutation lock contention into HTTP 409.

        Args:
            request: Incoming request.
            exc: Namespace lock busy error.

        Returns:
            HTTP 409 JSON error envelope with code ``namespace_busy``.
        """
        del request, exc
        return error_response(
            409,
            "namespace_busy",
            "Another namespace operation is in progress. Please retry.",
        )

    @app.exception_handler(AccountDeletionError)
    def handle_account_deletion_error(
        request: Request,
        exc: AccountDeletionError,
    ) -> JSONResponse:
        """Translate account teardown failures into HTTP 500 envelopes.

        Args:
            request: Incoming request.
            exc: Account deletion failure with stable error code.

        Returns:
            HTTP 500 JSON error envelope with session retained.
        """
        del request
        return error_response(500, exc.code, exc.message)

    @app.exception_handler(CleanupConflict)
    def handle_cleanup_conflict(request: Request, exc: CleanupConflict) -> JSONResponse:
        """Translate delete/cleanup precondition conflicts into 409 envelopes.

        Args:
            request: Incoming request.
            exc: Cleanup conflict with stable code.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return error_response(409, exc.code, exc.message)

    @app.exception_handler(ArtReferencedError)
    def handle_art_referenced(request: Request, exc: ArtReferencedError) -> JSONResponse:
        """Translate referenced-art delete conflicts into HTTP 409 envelopes.

        Args:
            request: Incoming request.
            exc: Referenced-art error with card slugs.

        Returns:
            HTTP 409 JSON error envelope with code ``art_referenced``.
        """
        del request
        return error_response(409, "art_referenced", exc.message)

    @app.exception_handler(CardPublishConflict)
    def handle_publish_conflict(
        request: Request,
        exc: CardPublishConflict,
    ) -> JSONResponse:
        """Translate domain publish conflicts into HTTP 409 envelopes.

        Args:
            request: Incoming request.
            exc: Domain conflict error.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return error_response(409, exc.code, exc.message)

    @app.exception_handler(CardPublishResourceMissing)
    def handle_missing_publish_resource(
        request: Request,
        exc: CardPublishResourceMissing,
    ) -> JSONResponse:
        """Translate missing publish inputs into HTTP 404 envelopes.

        Args:
            request: Incoming request.
            exc: Missing resource error.

        Returns:
            HTTP 404 JSON error envelope.
        """
        del request
        return error_response(404, exc.code, exc.message)

    @app.exception_handler(CleanupExecutionError)
    def handle_cleanup_execution_error(
        request: Request,
        exc: CleanupExecutionError,
    ) -> JSONResponse:
        """Translate fatal cleanup storage errors into HTTP 500 envelopes.

        Args:
            request: Incoming request.
            exc: Cleanup execution error.

        Returns:
            HTTP 500 JSON error envelope.
        """
        del request
        return error_response(500, exc.code, exc.message)

    @app.exception_handler(PublishConflictError)
    def handle_executor_conflict(
        request: Request,
        exc: PublishConflictError,
    ) -> JSONResponse:
        """Translate execution-time storage races into HTTP 409 envelopes.

        Args:
            request: Incoming request.
            exc: Execution conflict error.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return error_response(409, exc.code, exc.message)

    @app.exception_handler(PublishExecutionError)
    def handle_executor_error(
        request: Request,
        exc: PublishExecutionError,
    ) -> JSONResponse:
        """Translate fatal publish execution failures into HTTP 500 envelopes.

        Args:
            request: Incoming request.
            exc: Publish execution error.

        Returns:
            HTTP 500 JSON error envelope.
        """
        del request
        return error_response(500, exc.code, exc.message)

    @app.exception_handler(StorageNotFound)
    def handle_storage_not_found(request: Request, exc: StorageNotFound) -> JSONResponse:
        """Translate raw storage-missing errors into HTTP 404 envelopes.

        Args:
            request: Incoming request.
            exc: Storage not-found error.

        Returns:
            HTTP 404 JSON error envelope.
        """
        del request
        return error_response(404, "missing_resource", str(exc))

    @app.exception_handler(StoragePreconditionFailed)
    def handle_storage_precondition(
        request: Request,
        exc: StoragePreconditionFailed,
    ) -> JSONResponse:
        """Translate raw storage precondition races into HTTP 409 envelopes.

        Args:
            request: Incoming request.
            exc: Storage precondition failure.

        Returns:
            HTTP 409 JSON error envelope.
        """
        del request
        return error_response(409, "conflict", str(exc))

    @app.exception_handler(StorageError)
    def handle_storage_error(request: Request, exc: StorageError) -> JSONResponse:
        """Translate remaining storage adapter errors into HTTP 500 envelopes.

        Args:
            request: Incoming request.
            exc: Storage error.

        Returns:
            HTTP 500 JSON error envelope.
        """
        del request
        return error_response(500, "storage_failure", str(exc))
