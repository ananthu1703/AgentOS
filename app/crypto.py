"""Encryption for secrets stored in the database (e.g. MCP server credentials)."""

from cryptography.fernet import Fernet

from app.config import get_settings
from app.services.errors import ServiceError


class EncryptionNotConfiguredError(ServiceError):
    pass


def _fernet() -> Fernet:
    key = get_settings().secrets_encryption_key
    if key is None:
        raise EncryptionNotConfiguredError(
            "SECRETS_ENCRYPTION_KEY is not set, so credentials can't be stored"
        )
    return Fernet(key.get_secret_value())


def encrypt(plaintext: str) -> str:
    return _fernet().encrypt(plaintext.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()
