"""Password hashing (argon2), SHA-256 token hashing, and PyJWT helpers (INV-14)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from cryptography.fernet import Fernet, InvalidToken

from paysplit.common.errors import UnauthorizedError

_password_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2 hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def generate_opaque_token(nbytes: int = 32) -> str:
    """Generate a cryptographically random URL-safe token."""
    return secrets.token_urlsafe(nbytes)


def hash_token(raw_token: str) -> str:
    """Compute hex SHA-256 digest of a raw token for database storage."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def generate_numeric_code(digits: int = 6) -> str:
    """Generate a zero-padded random numeric one-time code."""
    return f"{secrets.randbelow(10**digits):0{digits}d}"


def hash_numeric_code(code: str, *, user_id: uuid.UUID, secret: str) -> str:
    """Keyed hash of a short code bound to its user (bare SHA-256 of 6 digits is guessable)."""
    return hmac.new(
        secret.encode("utf-8"), f"{user_id}:{code}".encode(), hashlib.sha256
    ).hexdigest()


def create_access_token(
    *,
    subject: str,
    role: str,
    email_verified: bool,
    secret: str,
    algorithm: str = "HS256",
    ttl_minutes: int = 15,
) -> str:
    """Create a short-lived signed JWT access token."""
    now = datetime.now(UTC)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "email_verified": email_verified,
        "type": "access",
        "jti": str(uuid.uuid4()),
        "iat": now,
        "exp": now + timedelta(minutes=ttl_minutes),
    }
    return jwt.encode(payload, secret, algorithm=algorithm)


def decode_access_token(
    token: str,
    *,
    secret: str,
    algorithm: str = "HS256",
) -> dict[str, Any]:
    """Decode and validate a JWT access token."""
    try:
        payload = jwt.decode(token, secret, algorithms=[algorithm])
    except jwt.PyJWTError as exc:
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="Invalid or expired access token.",
        ) from exc

    if payload.get("type") != "access" or not payload.get("sub"):
        raise UnauthorizedError(
            code="INVALID_TOKEN",
            message="Invalid access token claims.",
        )
    return dict(payload)


def encrypt_pii(plaintext: str, key: str) -> str:
    """Encrypt sensitive PII (BVN, NIN, account number) at rest using Fernet."""
    if not plaintext:
        raise ValueError("plaintext must not be empty")
    fernet = Fernet(key.encode("utf-8"))
    return fernet.encrypt(plaintext.encode("utf-8")).decode("utf-8")


def decrypt_pii(ciphertext: str, key: str) -> str:
    """Decrypt Fernet-encrypted PII ciphertext."""
    if not ciphertext:
        raise ValueError("ciphertext must not be empty")
    fernet = Fernet(key.encode("utf-8"))
    try:
        return fernet.decrypt(ciphertext.encode("utf-8")).decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("Invalid PII ciphertext or encryption key.") from exc


def mask_identifier(value: str, *, visible_digits: int = 4) -> str:
    """Mask an identifier leaving only the trailing `visible_digits` exposed."""
    if not value:
        return ""
    if visible_digits <= 0:
        return "*" * len(value)
    if len(value) <= visible_digits:
        return "*" * len(value)
    return ("*" * (len(value) - visible_digits)) + value[-visible_digits:]


def mask_name(value: str) -> str:
    """Keep only the first character of each word; the length of a word is hidden."""
    return " ".join(f"{word[0]}***" for word in value.split())
