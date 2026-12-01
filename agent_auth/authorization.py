"""Shared resource-side checks for Registry and Broker request handlers."""

import jwt
from fastapi import HTTPException

from agent_auth.resource import AccessTokenValidator, KeyUnavailable


def authorize(
    validator: AccessTokenValidator, authorization: str | None, scope: str, *, agent_id: str | None = None,
) -> str:
    """Return the verified caller ID before a resource reads or changes its state."""
    scheme, _, token = (authorization or "").partition(" ")
    try:
        if scheme.lower() != "bearer" or not token:
            raise jwt.InvalidTokenError("Bearer token required")
        claims = validator.validate(token)
    except KeyUnavailable as error:
        raise HTTPException(status_code=503, detail="temporarily_unavailable") from error
    except (jwt.PyJWTError, ValueError, TypeError, OverflowError) as error:
        raise HTTPException(
            status_code=401, detail="invalid_token",
            headers={"WWW-Authenticate": 'Bearer error="invalid_token"'},
        ) from error

    if scope not in claims["scope"].split(" "):
        raise HTTPException(
            status_code=403, detail="insufficient_scope",
            headers={"WWW-Authenticate": f'Bearer error="insufficient_scope", scope="{scope}"'},
        )
    caller = claims["sub"]
    if caller != claims["client_id"] or (agent_id is not None and caller != agent_id):
        raise HTTPException(status_code=403, detail="agent_mismatch")
    return caller
