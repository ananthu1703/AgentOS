from datetime import UTC, datetime, timedelta
from uuid import UUID

import jwt
from asyncer import asyncify
from pwdlib import PasswordHash

from app.config import get_settings

_password_hash = PasswordHash.recommended()  # Argon2id

# Verified against when the email doesn't exist, so a login attempt takes the
# same time whether or not the account exists (prevents user enumeration).
_DUMMY_HASH = _password_hash.hash("dummy-password-for-timing")


# Argon2 is deliberately slow (CPU-bound), so it runs in a worker thread
# instead of blocking the event loop.
async def hash_password(password: str) -> str:
    return await asyncify(_password_hash.hash)(password)


async def verify_password(password: str, hashed_password: str | None) -> bool:
    return await asyncify(_password_hash.verify)(password, hashed_password or _DUMMY_HASH)


def create_access_token(user_id: UUID) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(minutes=settings.access_token_expire_minutes),
    }
    return jwt.encode(
        payload, settings.jwt_secret_key.get_secret_value(), algorithm=settings.jwt_algorithm
    )


def decode_access_token(token: str) -> UUID | None:
    """Return the user id from a valid token, or None if invalid/expired."""
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["sub", "exp"]},
        )
        return UUID(payload["sub"])
    except (jwt.InvalidTokenError, ValueError):
        return None
