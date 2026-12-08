import base64
import hashlib
import os
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import models

CIPHERTEXT_PREFIX = 'enc:v1:'


def _get_fernet() -> Fernet:
    """
    Returns a Fernet cipher initialized from LIFESTYLE_ENCRYPTION_KEY env var.
    If LIFESTYLE_ENCRYPTION_KEY is a valid 32-byte url-safe base64 Fernet key, use it directly;
    if it is an arbitrary passphrase (or unset in dev/test, falling back to SECRET_KEY),
    derive a deterministic 32-byte key via SHA-256 and urlsafe_b64encode.
    """
    raw_key = os.getenv('LIFESTYLE_ENCRYPTION_KEY') or getattr(settings, 'LIFESTYLE_ENCRYPTION_KEY', '') or settings.SECRET_KEY
    key_bytes = raw_key.encode('utf-8') if isinstance(raw_key, str) else raw_key
    try:
        return Fernet(key_bytes)
    except Exception:
        derived = base64.urlsafe_b64encode(hashlib.sha256(key_bytes).digest())
        return Fernet(derived)


def encrypt_value(plaintext: str) -> str:
    if plaintext is None or plaintext == '':
        return plaintext
    if isinstance(plaintext, str) and plaintext.startswith(CIPHERTEXT_PREFIX):
        return plaintext
    token = _get_fernet().encrypt(str(plaintext).encode('utf-8')).decode('utf-8')
    return f"{CIPHERTEXT_PREFIX}{token}"


def decrypt_value(stored: str) -> str:
    if stored is None or stored == '':
        return stored
    if not isinstance(stored, str) or not stored.startswith(CIPHERTEXT_PREFIX):
        # Legacy plaintext fallback during migration
        return stored
    token = stored[len(CIPHERTEXT_PREFIX):].encode('utf-8')
    try:
        return _get_fernet().decrypt(token).decode('utf-8')
    except InvalidToken:
        return ''


class EncryptedTextField(models.TextField):
    """
    Django TextField that transparently encrypts values at rest using Fernet
    symmetric encryption (LIFESTYLE_ENCRYPTION_KEY) and decrypts on read.
    """
    def get_prep_value(self, value):
        value = super().get_prep_value(value)
        if value is None or value == '':
            return value
        return encrypt_value(str(value))

    def from_db_value(self, value, expression, connection):
        if value is None or value == '':
            return value
        return decrypt_value(value)

    def to_python(self, value):
        if value is None or value == '':
            return value
        if isinstance(value, str) and value.startswith(CIPHERTEXT_PREFIX):
            return decrypt_value(value)
        return str(value)


class EncryptedCharField(EncryptedTextField):
    """Alias for short encrypted strings stored as ciphertext in a Text column."""
    pass
