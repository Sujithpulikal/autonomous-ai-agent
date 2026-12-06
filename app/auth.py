"""Issue operator tokens and validate bearer credentials for private API routes."""
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings

ALGORITHM = "HS256"
ISSUER = "document-agent"
AUDIENCE = "document-agent-api"
bearer = HTTPBearer(auto_error=False)


def signing_key() -> str:
    key = get_settings().jwt_secret
    if len(key.encode("utf-8")) < 32:
        raise ValueError("JWT_SECRET must be configured with at least 32 bytes.")
    return key


def issue_token() -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode(
        {"sub": "operator", "iss": ISSUER, "aud": AUDIENCE,
         "iat": now, "exp": now + timedelta(hours=8)},
        signing_key(),
        algorithm=ALGORITHM,
    )


async def require_token(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    try:
        if credentials is None:
            raise jwt.InvalidTokenError("Missing bearer token")
        claims = jwt.decode(
            credentials.credentials,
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
