"""Encryption for medical notes, so a copied database does not reveal them."""

import base64
import hashlib
import hmac
from functools import lru_cache

from cryptography.fernet import Fernet
from sqlalchemy import Dialect, Text, TypeDecorator

from app.core.config import get_settings


@lru_cache
def cipher() -> Fernet:
    secret = get_settings().data_key.get_secret_value().encode()
    return Fernet(base64.urlsafe_b64encode(hashlib.sha256(b"notes:" + secret).digest()))


def digest(value: str) -> str:
    """A keyed fingerprint. A plain hash of a short note could be guessed."""
    secret = get_settings().data_key.get_secret_value().encode()
    return hmac.new(b"digest:" + secret, value.encode(), hashlib.sha256).hexdigest()


class EncryptedText(TypeDecorator[str]):
    impl = Text
    cache_ok = True

    def process_bind_param(self, value: str | None, dialect: Dialect) -> str | None:
        return None if value is None else cipher().encrypt(value.encode()).decode()

    def process_result_value(self, value: str | None, dialect: Dialect) -> str | None:
        return None if value is None else cipher().decrypt(value.encode()).decode()
