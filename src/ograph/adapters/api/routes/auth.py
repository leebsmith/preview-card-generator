"""Authentication, session, config, and onboarding routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import (
    SessionContext,
    resolve_session,
    session_context_for,
)
from ograph.adapters.api.errors import ApiError
from ograph.adapters.api.schemas import (
    AuthConfigResponse,
    GoogleSignInRequest,
    SessionResponse,
    SessionUser,
)
from ograph.adapters.api.security import (
    SessionPayload,
    clear_session_cookie,
    create_session_token,
    new_csrf_token,
    set_session_cookie,
)
from ograph.adapters.gcs import (
    ObjectStorage,
    StorageError,
    StorageNotFound,
    StoragePreconditionFailed,
)
from ograph.adapters.gis import GisServiceUnavailable, GisTokenInvalid, GoogleTokenVerifier
from ograph.adapters.logging import get_logger
from ograph.adapters.namespace_directory import (
    NamespaceDirectory,
    NamespaceDirectoryStorageError,
)
from ograph.domain.identity import AllowlistEntry, resolve_admission
from ograph.domain.namespace import (
    NAMESPACE_MARKER_CACHE_CONTROL,
    NAMESPACE_MARKER_CONTENT_TYPE,
    NamespaceMarkerError,
    namespace_marker_key,
    namespace_marker_payload,
    validate_namespace_marker,
)
from ograph.domain.namespace_directory import (
    NamespaceConflictError,
    NamespaceValidationError,
)

router = APIRouter()
logger = get_logger(__name__)

NOT_AUTHORIZED_MESSAGE = "This Google account is not authorized to access this app."
TOKEN_INVALID_MESSAGE = "Your Google sign-in token could not be verified. Please try again."
SERVICE_UNAVAILABLE_MESSAGE = "Google sign-in is temporarily unavailable. Please try again."
NAMESPACE_INVALID_MESSAGE = "Namespace marker is invalid or uses an unsupported schema."
ONBOARDING_FAILED_MESSAGE = "Namespace initialization is temporarily unavailable. Please try again."
NAMESPACE_TAKEN_MESSAGE = "That namespace is already in use. Choose another."
INVALID_NAMESPACE_MESSAGE = "Namespace must use lowercase letters, numbers, and hyphens."
NAMESPACE_CONFLICT_MESSAGE = "Namespace setup conflict. Please contact the administrator."
NAMESPACE_ALREADY_SET_MESSAGE = "A namespace is already assigned to this account."


def _session_user(context: SessionContext, settings: ApiSettings) -> SessionUser:
    """Build public session user details from a validated context.

    Args:
        context: Validated session context.
        settings: Runtime settings for public URL prefix.

    Returns:
        Public ``SessionUser`` response model.
    """
    return SessionUser(
        email=context.email,
        namespace_slug=context.namespace_slug,
        namespace_url_prefix=f"{settings.base_url}/{context.namespace_slug}/",
        allowlist_active=True,
    )


def ensure_namespace_initialized(storage: ObjectStorage, namespace_slug: str) -> None:
    """Non-destructively verify or create the namespace marker.

    Creates only ``<namespace_slug>/_namespace.json`` with create-only
    preconditions. Existing markers are read and schema-validated; a concurrent
    412 race is resolved by reading and validating the winning marker. No other
    objects are listed, modified, or deleted.

    Args:
        storage: Object storage implementation.
        namespace_slug: Authorized namespace slug.

    Raises:
        NamespaceMarkerError: If an existing/winning marker is malformed or
            uses an unsupported schema.
        StorageError: If storage operations fail.
    """
    marker_key = namespace_marker_key(namespace_slug)
    existing = storage.head(marker_key)
    if existing is not None:
        data, _ = storage.read(marker_key)
        validate_namespace_marker(data)
        return

    try:
        storage.write(
            marker_key,
            namespace_marker_payload(),
            content_type=NAMESPACE_MARKER_CONTENT_TYPE,
            cache_control=NAMESPACE_MARKER_CACHE_CONTROL,
            if_generation_match=0,
        )
        return
    except StoragePreconditionFailed:
        try:
            data, _ = storage.read(marker_key)
        except StorageNotFound as exc:
            raise StorageError("winning namespace marker disappeared") from exc
        validate_namespace_marker(data)


def _rollback_created_namespace(directory: NamespaceDirectory, owner_sub: str) -> None:
    """Best-effort removal of a just-created directory record after marker failure.

    Args:
        directory: Namespace directory adapter.
        owner_sub: Verified Google subject whose new record should be removed.
    """
    try:
        directory.delete_by_owner(owner_sub)
    except NamespaceDirectoryStorageError:
        logger.warning("namespace directory rollback failed")


def _lookup_or_create_namespace(
    *,
    entry: AllowlistEntry,
    payload: GoogleSignInRequest,
    identity_sub: str,
    directory: NamespaceDirectory,
) -> tuple[str | None, bool]:
    """Resolve or create the principal's single namespace.

    Args:
        entry: Matched admission allowlist entry.
        payload: Sign-in request including an optional chosen slug.
        identity_sub: Verified Google subject identifier.
        directory: Private namespace directory adapter.

    Returns:
        Tuple ``(namespace_slug, created)``. ``namespace_slug`` is ``None`` when
        onboarding is required and no slug has been chosen yet.

    Raises:
        ApiError: On invalid or conflicting slugs, existing namespace
            mismatch, or directory storage failure.
    """
    try:
        existing = directory.get_by_owner(identity_sub)
    except NamespaceDirectoryStorageError as exc:
        raise ApiError(503, "onboarding_failed", ONBOARDING_FAILED_MESSAGE) from exc

    proposed = (payload.namespace_slug or "").strip()
    if existing is not None:
        if proposed and proposed != existing.slug:
            raise ApiError(400, "namespace_already_set", NAMESPACE_ALREADY_SET_MESSAGE)
        return existing.slug, False

    legacy_slug = entry.legacy_namespace_slug or ""
    chosen = proposed or legacy_slug
    if not chosen:
        return None, False
    try:
        record = directory.create(slug=chosen, owner_sub=identity_sub)
    except NamespaceValidationError as exc:
        raise ApiError(400, "invalid_namespace", INVALID_NAMESPACE_MESSAGE) from exc
    except NamespaceConflictError as exc:
        if exc.code == "slug_taken":
            raise ApiError(409, "namespace_taken", NAMESPACE_TAKEN_MESSAGE) from exc
        raise ApiError(409, "namespace_conflict", NAMESPACE_CONFLICT_MESSAGE) from exc
    except NamespaceDirectoryStorageError as exc:
        raise ApiError(503, "onboarding_failed", ONBOARDING_FAILED_MESSAGE) from exc
    return record.slug, True


@router.get("/api/config", response_model=AuthConfigResponse)
def auth_config(request: Request) -> AuthConfigResponse:
    """Return public GIS client configuration without secrets.

    Args:
        request: Incoming HTTP request.

    Returns:
        Response containing only the public Google Client ID.
    """
    settings: ApiSettings = request.app.state.settings
    return AuthConfigResponse(google_client_id=settings.google_client_id)


@router.get(
    "/api/session",
    response_model=SessionResponse,
    response_model_exclude_none=True,
)
def get_session(request: Request, response: Response) -> SessionResponse:
    """Return current authenticated session or unauthenticated state.

    Invalid/expired cookies are cleared and treated as unauthenticated on this
    bootstrap endpoint. The cookie identifies only the principal; the owned
    namespace is loaded from the private namespace directory.

    Args:
        request: Incoming HTTP request.
        response: Response used to clear rejected cookies.

    Returns:
        Session response with user details and CSRF token when authenticated.
    """
    settings: ApiSettings = request.app.state.settings
    resolution = resolve_session(request, settings)
    if resolution.identity is None:
        if resolution.clear_cookie:
            clear_session_cookie(response, settings)
        return SessionResponse(authenticated=False)
    context = session_context_for(request, resolution.identity)
    if context is None:
        clear_session_cookie(response, settings)
        return SessionResponse(authenticated=False)
    return SessionResponse(
        authenticated=True,
        user=_session_user(context, settings),
        csrf_token=context.csrf_token,
    )


@router.post(
    "/api/auth/google",
    response_model=SessionResponse,
    response_model_exclude_none=True,
)
def sign_in(
    payload: GoogleSignInRequest,
    request: Request,
    response: Response,
) -> SessionResponse:
    """Verify a GIS ID token, admit identity, provision namespace, and create session.

    Args:
        payload: JSON body containing the GIS credential and optional chosen slug.
        request: Incoming HTTP request.
        response: Response used to set the signed session cookie.

    Returns:
        Authenticated session response, or an onboarding-required response when
        the admitted principal has no namespace yet and none was supplied.

    Raises:
        ApiError: For invalid tokens, unauthorized identities, slug conflicts,
            onboarding failures, or service unavailability.
    """
    settings: ApiSettings = request.app.state.settings
    verifier: GoogleTokenVerifier = request.app.state.verifier
    storage: ObjectStorage = request.app.state.storage
    directory: NamespaceDirectory = request.app.state.namespace_directory
    try:
        identity = verifier.verify(payload.credential)
    except GisTokenInvalid as exc:
        raise ApiError(401, "google_token_invalid", TOKEN_INVALID_MESSAGE) from exc
    except GisServiceUnavailable as exc:
        raise ApiError(503, "google_service_unavailable", SERVICE_UNAVAILABLE_MESSAGE) from exc
    if identity.email_verified is not True:
        raise ApiError(401, "google_token_invalid", TOKEN_INVALID_MESSAGE)
    entry = resolve_admission(
        settings.allowlist,
        email=identity.email,
        email_verified=identity.email_verified,
        sub=identity.sub,
    )
    if entry is None:
        raise ApiError(403, "not_authorized", NOT_AUTHORIZED_MESSAGE)

    namespace_slug, created = _lookup_or_create_namespace(
        entry=entry,
        payload=payload,
        identity_sub=identity.sub,
        directory=directory,
    )
    if namespace_slug is None:
        return SessionResponse(authenticated=False, onboarding_required=True)

    try:
        ensure_namespace_initialized(storage, namespace_slug)
    except NamespaceMarkerError as exc:
        if created:
            _rollback_created_namespace(directory, identity.sub)
        raise ApiError(500, "namespace_invalid", NAMESPACE_INVALID_MESSAGE) from exc
    except StorageError as exc:
        if created:
            _rollback_created_namespace(directory, identity.sub)
        raise ApiError(503, "onboarding_failed", ONBOARDING_FAILED_MESSAGE) from exc

    normalized_email = identity.email.strip().lower()
    csrf_token = new_csrf_token()
    session_payload = SessionPayload(
        email=normalized_email,
        sub=identity.sub,
        csrf_token=csrf_token,
    )
    token = create_session_token(settings.session_secret, session_payload)
    set_session_cookie(response, token, settings)
    context = SessionContext(
        email=normalized_email,
        sub=identity.sub,
        namespace_slug=namespace_slug,
        csrf_token=csrf_token,
    )
    return SessionResponse(
        authenticated=True,
        user=_session_user(context, settings),
        csrf_token=csrf_token,
    )


@router.post("/api/auth/signout", status_code=204)
def sign_out(request: Request) -> Response:
    """Clear the signed session cookie (CSRF and session checked by middleware).

    Args:
        request: Incoming HTTP request.

    Returns:
        Empty 204 response with the session cookie cleared.
    """
    settings: ApiSettings = request.app.state.settings
    response = Response(status_code=204)
    clear_session_cookie(response, settings)
    return response
