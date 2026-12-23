"""Authentication, session, config, and sign-out routes."""

from __future__ import annotations

from fastapi import APIRouter, Request, Response

from ograph.adapters.api.config import ApiSettings
from ograph.adapters.api.deps import (
    SessionContext,
    resolve_session,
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
from ograph.domain.identity import resolve_namespace
from ograph.domain.namespace import (
    NAMESPACE_MARKER_CACHE_CONTROL,
    NAMESPACE_MARKER_CONTENT_TYPE,
    NamespaceMarkerError,
    namespace_marker_key,
    namespace_marker_payload,
    validate_namespace_marker,
)

router = APIRouter()

NOT_AUTHORIZED_MESSAGE = "This Google account is not authorized to access this app."
TOKEN_INVALID_MESSAGE = "Your Google sign-in token could not be verified. Please try again."
SERVICE_UNAVAILABLE_MESSAGE = "Google sign-in is temporarily unavailable. Please try again."
NAMESPACE_INVALID_MESSAGE = "Namespace marker is invalid or uses an unsupported schema."
ONBOARDING_FAILED_MESSAGE = "Namespace initialization is temporarily unavailable. Please try again."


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
    bootstrap endpoint.

    Args:
        request: Incoming HTTP request.
        response: Response used to clear rejected cookies.

    Returns:
        Session response with user details and CSRF token when authenticated.
    """
    settings: ApiSettings = request.app.state.settings
    resolution = resolve_session(request, settings)
    if resolution.context is None:
        if resolution.clear_cookie:
            clear_session_cookie(response, settings)
        return SessionResponse(authenticated=False)
    context = resolution.context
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
    """Verify a GIS ID token, authorize identity, onboard, and create session.

    Args:
        payload: JSON body containing the GIS credential.
        request: Incoming HTTP request.
        response: Response used to set the signed session cookie.

    Returns:
        Authenticated session response with user details and CSRF token.

    Raises:
        ApiError: For invalid tokens, unauthorized identities, onboarding
            failures, or service unavailability.
    """
    settings: ApiSettings = request.app.state.settings
    verifier: GoogleTokenVerifier = request.app.state.verifier
    storage: ObjectStorage = request.app.state.storage
    try:
        identity = verifier.verify(payload.credential)
    except GisTokenInvalid as exc:
        raise ApiError(401, "google_token_invalid", TOKEN_INVALID_MESSAGE) from exc
    except GisServiceUnavailable as exc:
        raise ApiError(503, "google_service_unavailable", SERVICE_UNAVAILABLE_MESSAGE) from exc
    if identity.email_verified is not True:
        raise ApiError(401, "google_token_invalid", TOKEN_INVALID_MESSAGE)
    entry = resolve_namespace(
        settings.allowlist,
        email=identity.email,
        email_verified=identity.email_verified,
        sub=identity.sub,
    )
    if entry is None:
        raise ApiError(403, "not_authorized", NOT_AUTHORIZED_MESSAGE)

    try:
        ensure_namespace_initialized(storage, entry.namespace_slug)
    except NamespaceMarkerError as exc:
        raise ApiError(500, "namespace_invalid", NAMESPACE_INVALID_MESSAGE) from exc
    except StorageError as exc:
        raise ApiError(503, "onboarding_failed", ONBOARDING_FAILED_MESSAGE) from exc

    normalized_email = identity.email.strip().lower()
    csrf_token = new_csrf_token()
    session_payload = SessionPayload(
        email=normalized_email,
        sub=identity.sub,
        namespace_slug=entry.namespace_slug,
        csrf_token=csrf_token,
    )
    token = create_session_token(settings.session_secret, session_payload)
    set_session_cookie(response, token, settings)
    context = SessionContext(
        email=normalized_email,
        sub=identity.sub,
        namespace_slug=entry.namespace_slug,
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
