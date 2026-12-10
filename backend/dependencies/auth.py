import os
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from config.env import get_env
from database.utils import decode_access_token_subject


_bearer_scheme = HTTPBearer(auto_error=False)
_LOCAL_DEV_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def require_current_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> str:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=401,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id = decode_access_token_subject(credentials.credentials)
    try:
        UUID(str(user_id))
    except (TypeError, ValueError):
        user_id = None

    if not user_id:
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired access token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user_id


def require_matching_user_id(request_user_id: str | None, current_user_id: str) -> None:
    if request_user_id is not None and request_user_id != current_user_id:
        raise HTTPException(status_code=403, detail="Cannot access another user's data")


def require_dev_endpoints_enabled(request: Request) -> None:
    """Allow dev endpoints only when explicitly enabled or on direct local loopback requests."""
    raw = get_env("ENABLE_DEV_ENDPOINTS", "APP_ENABLE_DEV_ENDPOINTS")
    if raw is not None:
        normalized = raw.strip().lower()
        if normalized in {"1", "true", "yes", "on"}:
            return
        if normalized in {"0", "false", "no", "off"}:
            raise HTTPException(status_code=404, detail="Not found")

    if os.environ.get("RENDER"):
        raise HTTPException(status_code=404, detail="Not found")

    if request.headers.get("x-forwarded-for"):
        raise HTTPException(status_code=404, detail="Not found")

    client_host = (request.client.host if request.client else "").strip().lower()
    if client_host not in _LOCAL_DEV_HOSTS:
        raise HTTPException(status_code=404, detail="Not found")
