"""Authenticated encryption of secrets at rest (AES-256-GCM).

Blob layout: ``version (1 byte) || nonce (12 bytes) || ciphertext || tag (16 bytes)``. The associated
data binds a ciphertext to its owner (e.g. the user id), so a blob copied onto another row fails
authentication.
"""

from __future__ import annotations

import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = 1
_NONCE_BYTES = 12


class DecryptionError(Exception):
    """The blob was tampered with, bound to other associated data, or encrypted under another key."""


def encrypt(key: bytes, plaintext: bytes, associated_data: bytes) -> bytes:
    nonce = os.urandom(_NONCE_BYTES)
    return bytes([_VERSION]) + nonce + AESGCM(key).encrypt(nonce, plaintext, associated_data)


def decrypt(key: bytes, blob: bytes, associated_data: bytes) -> bytes:
    if len(blob) < 1 + _NONCE_BYTES + 16 or blob[0] != _VERSION:
        raise DecryptionError("unsupported ciphertext format")
    nonce, ciphertext = blob[1 : 1 + _NONCE_BYTES], blob[1 + _NONCE_BYTES :]
    try:
        return AESGCM(key).decrypt(nonce, ciphertext, associated_data)
    except InvalidTag as exc:
        raise DecryptionError("ciphertext failed authentication") from exc
