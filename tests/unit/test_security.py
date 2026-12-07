"""Unit tests for password hashing, SHA-256 token hashing, and PyJWT helpers."""

from __future__ import annotations

import pytest

from paysplit.common.errors import UnauthorizedError
from paysplit.common.security import (
    create_access_token,
    decode_access_token,
    generate_opaque_token,
    hash_password,
    hash_token,
    verify_password,
)


def test_argon2_password_roundtrip() -> None:
    hashed = hash_password("StrongPass123!")
    assert hashed.startswith("$argon2")
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass123!", hashed) is False
    assert verify_password("StrongPass123!", "not-a-valid-hash") is False


def test_opaque_token_and_sha256_hash() -> None:
    raw = generate_opaque_token()
    digest = hash_token(raw)
    assert raw != digest
    assert len(digest) == 64
    assert hash_token(raw) == digest


def test_jwt_access_token_roundtrip_and_invalid_secret() -> None:
    secret = "test-jwt-secret-key-at-least-32-bytes-01"
    token = create_access_token(
        subject="00000000-0000-0000-0000-000000000001",
        role="user",
        email_verified=True,
        secret=secret,
    )
    claims = decode_access_token(token, secret=secret)
    assert claims["sub"] == "00000000-0000-0000-0000-000000000001"
    assert claims["role"] == "user"
    assert claims["email_verified"] is True

    with pytest.raises(UnauthorizedError):
        decode_access_token(token, secret="wrong-secret-key-at-least-32-bytes-99")
