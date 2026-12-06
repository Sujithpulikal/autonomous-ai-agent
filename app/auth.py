"""Issue operator tokens and validate bearer credentials for private API routes."""
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

ALGORITHM = "HS256"
ISSUER = "document-agent"
AUDIENCE = "document-agent-api"
BROWSER_COOKIE = "document_agent_session"
TOKEN_LIFETIME = timedelta(hours=8)
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
bearer = HTTPBearer(auto_error=False)


def is_local_browser_request(request: Request) -> bool:
    return (
        request.client is not None
        and request.client.host in LOCAL_HOSTS
        and request.url.hostname in LOCAL_HOSTS
        and not any(
            header in request.headers
            for header in ("forwarded", "x-forwarded-for", "x-forwarded-host")
        )
        and request.headers.get("origin", str(request.base_url).rstrip("/"))
        == str(request.base_url).rstrip("/")
    )


def signing_key() -> str:
    key = get_settings().jwt_secret
    if len(key.encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET must be configured with at least 32 bytes.")
    return key


def issue_token() -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": "operator", "iss": ISSUER, "aud": AUDIENCE,
         "iat": now, "exp": now + TOKEN_LIFETIME},
        signing_key(),
        algorithm=ALGORITHM,
    )


async def require_token(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    try:
        token = credentials.credentials if credentials else None
        if token is None and is_local_browser_request(request):
            token = request.cookies.get(BROWSER_COOKIE)
        if token is None:
            raise jwt.InvalidTokenError("Missing credentials")
        claims = jwt.decode(
            token,
            signing_key(),
            algorithms=[ALGORITHM],
            issuer=ISSUER,
            audience=AUDIENCE,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
        if claims["sub"] != "operator":
            raise jwt.InvalidTokenError("Invalid subject")
    except jwt.InvalidTokenError as exc:
        raise HTTPException(
            status_code=401,
            detail="A valid API access token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc
    except ValueError as exc:
        raise HTTPException(status_code=503, detail="API authentication is not configured.") from exc


if __name__ == "__main__":
    try:
        print(issue_token())
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc
