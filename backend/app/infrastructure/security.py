"""Argon2id password hashing and short-lived HS256 JWT token utilities."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from app.infrastructure.config import Settings
from app.services.errors import UnauthorizedError

_PASSWORD_HASHER = PasswordHasher(type=Type.ID)


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    if len(plain_password) < 8:
        raise ValueError("Password must be at least 8 characters")
    return _PASSWORD_HASHER.hash(plain_password)


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored Argon2id hash."""
    if not plain_password or not password_hash:
        return False
    try:
        return bool(_PASSWORD_HASHER.verify(password_hash, plain_password))
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def create_access_token(
    *,
    user_id: UUID,
    agency_id: UUID,
    role: str,
    token_jti: str,
    settings: Settings,
    expires_delta: timedelta | None = None,
) -> tuple[str, datetime]:
    """Create a signed short-lived JWT access token bound to a DB session JTI."""
    now = datetime.now(UTC)
    ttl = expires_delta or timedelta(minutes=settings.auth_access_token_expire_minutes)
    expires_at = now + ttl
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "agency_id": str(agency_id),
        "role": role,
        "jti": token_jti,
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    encoded = jwt.encode(
        payload,
        settings.auth_secret_key.get_secret_value(),
        algorithm="HS256",
    )
    return encoded, expires_at


def decode_access_token(token: str, *, settings: Settings) -> dict[str, Any]:
    """Decode and validate a JWT access token, raising UnauthorizedError on failure."""
    try:
        payload = jwt.decode(
            token,
            settings.auth_secret_key.get_secret_value(),
            algorithms=["HS256"],
            options={"require": ["sub", "agency_id", "role", "jti", "exp", "iat"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Session token has expired") from exc
    except jwt.InvalidTokenError as exc:
        raise UnauthorizedError("Invalid authentication token") from exc

    if not isinstance(payload, dict):
        raise UnauthorizedError("Invalid authentication token payload")
    return payload
