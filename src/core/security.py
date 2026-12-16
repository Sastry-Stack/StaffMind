"""JWT encode / decode + refresh-token hashing + reuse detection.

Spec: §05.01, §13 security-hardening, Iron Rule 4.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
from jose import JWTError, jwt

from src.core.config import get_settings
from src.core.exceptions import Unauthorized


def _to_bytes_with_72b_cap(plain: str) -> bytes:
    """bcrypt has a hard 72-byte cap; longer inputs are silently truncated by
    the library, which is fine here but worth documenting. We do the cap
    explicitly so the truncation point is deterministic and consistent
    between hash + verify."""
    return plain.encode("utf-8")[:72]


def hash_password(plain: str) -> str:
    """bcrypt hash with random salt. Returns the hash as a utf-8 string so
    it can live in a VARCHAR column directly.

    Use bcrypt directly because passlib's self-test path is broken against
    bcrypt 4.x (uses a >72-byte secret which the new bcrypt rejects).
    """
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(_to_bytes_with_72b_cap(plain), salt).decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """Constant-time bcrypt verify. Returns False on any malformed input or
    mismatch instead of raising — auth code paths should always get a
    boolean, never an exception."""
    try:
        return bcrypt.checkpw(_to_bytes_with_72b_cap(plain), hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False


def hash_refresh_token(raw: str) -> str:
    """SHA-256 hash; stored in Redis keyed by (user_id, device_id)."""
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def generate_refresh_token() -> str:
    """URL-safe 48-byte random token."""
    return secrets.token_urlsafe(48)


def encode_access_token(
    *,
    user_id: uuid.UUID,
    org_id: uuid.UUID,
    role: str,
    region_id: uuid.UUID,
    is_restricted_partner: bool,
) -> tuple[str, datetime]:
    settings = get_settings()
    now = datetime.now(UTC)
    exp = now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_MINUTES)
    claims = {
        "sub": str(user_id),
        "org": str(org_id),
        "role": role,
        "region": str(region_id),
        "rp": is_restricted_partner,
        "iat": int(now.timestamp()),
        "exp": int(exp.timestamp()),
        "type": "access",
    }
    token = jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)
    return token, exp


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        claims = jwt.decode(
            token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM]
        )
    except JWTError as e:
        raise Unauthorized("Invalid or expired access token.") from e
    if claims.get("type") != "access":
        raise Unauthorized("Token is not an access token.")
    return claims
