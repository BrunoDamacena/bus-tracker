"""API-edge authentication: the admin header token and parent access tokens (JWT, HS256)."""
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

import jwt
from fastapi import Header, HTTPException, status

ALGORITHM = "HS256"


def admin_dependency(admin_token: str) -> Callable[[str], None]:
    def require_admin(x_admin_token: str = Header(alias="X-Admin-Token")) -> None:
        if not secrets.compare_digest(admin_token, x_admin_token):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required"
            )

    return require_admin


class InvalidToken(Exception):
    """Missing, malformed, badly signed or expired access token."""


@dataclass(frozen=True)
class Claims:
    guardian_id: str
    expires_at: float


class TokenService:
    """Issues and verifies short-lived access tokens.

    A token only says who signed in; what that guardian may see is looked up in the catalog on
    every request, so unlinking a student or deleting a guardian takes effect immediately.
    """

    def __init__(self, secret: str, ttl_seconds: int, clock: Callable[[], float] = time.time) -> None:
        self._secret = secret
        self.ttl_seconds = ttl_seconds
        self._clock = clock

    def issue(self, guardian_id: str) -> str:
        now = int(self._clock())
        claims = {"sub": guardian_id, "iat": now, "exp": now + self.ttl_seconds}
        return jwt.encode(claims, self._secret, algorithm=ALGORITHM)

    def verify(self, token: str) -> Claims:
        try:
            decoded = jwt.decode(
                token,
                self._secret,
                algorithms=[ALGORITHM],  # pinned: never trust the token's own "alg"
                options={"require": ["exp", "iat", "sub"]},
            )
        except jwt.InvalidTokenError as error:
            raise InvalidToken(str(error)) from error
        return Claims(guardian_id=str(decoded["sub"]), expires_at=float(decoded["exp"]))

    def seconds_left(self, claims: Claims) -> float:
        return max(0.0, claims.expires_at - self._clock())


def unauthorized(detail: str = "Authentication required") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )
