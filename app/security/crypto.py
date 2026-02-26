from __future__ import annotations

import base64
import os

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


def generate_master_key() -> str:
    """Generate a base64 key suitable for AES-256-GCM."""
    return base64.urlsafe_b64encode(os.urandom(32)).decode("ascii")


def _decode_master_key(master_key: str) -> bytes:
    try:
        decoded = base64.urlsafe_b64decode(master_key.encode("ascii"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError("CRYPTO_MASTER_KEY is not valid base64.") from exc
    if len(decoded) != 32:
        raise ValueError("CRYPTO_MASTER_KEY must decode to exactly 32 bytes.")
    return decoded


def encrypt_secret(plaintext: str, master_key: str) -> str:
    key = _decode_master_key(master_key)
    nonce = os.urandom(12)
    ciphertext = AESGCM(key).encrypt(nonce, plaintext.encode("utf-8"), None)
    return base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def decrypt_secret(ciphertext_b64: str, master_key: str) -> str:
    key = _decode_master_key(master_key)
    payload = base64.urlsafe_b64decode(ciphertext_b64.encode("ascii"))
    nonce = payload[:12]
    ciphertext = payload[12:]
    plaintext = AESGCM(key).decrypt(nonce, ciphertext, None)
    return plaintext.decode("utf-8")

