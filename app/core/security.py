import hashlib
import hmac
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import bcrypt
import jwt

from app.config import get_settings


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))


def create_access_token(subject: str, role: str, extra_claims: dict[str, Any] | None = None) -> str:
    settings = get_settings()
    now = datetime.now(UTC)
    expire = now + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    if extra_claims:
        payload.update(extra_claims)
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    return jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])


def compute_webhook_signature(raw_body: bytes, secret: str | None = None) -> str:
    settings = get_settings()
    key = (secret or settings.PAYMENT_WEBHOOK_SECRET).encode("utf-8")
    digest = hmac.new(key, raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(
    raw_body: bytes, signature_header: str | None, secret: str | None = None
) -> bool:
    if not signature_header:
        return False
    expected = compute_webhook_signature(raw_body, secret=secret)
    provided = signature_header.strip()
    if not provided.startswith("sha256="):
        provided = f"sha256={provided}"
    return hmac.compare_digest(expected, provided)


def compute_timestamped_webhook_signature(
    raw_body: bytes, timestamp: int | None = None, secret: str | None = None
) -> str:
    settings = get_settings()
    ts = timestamp if timestamp is not None else int(time.time())
    key = (secret or settings.PAYMENT_WEBHOOK_SECRET).encode("utf-8")
    signed_payload = f"{ts}.".encode() + raw_body
    v1 = hmac.new(key, signed_payload, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


def verify_timestamped_webhook_signature(
    raw_body: bytes,
    signature_header: str | None,
    secret: str | None = None,
    tolerance_seconds: int | None = None,
    now_ts: int | None = None,
) -> tuple[bool, str]:
    """Verify `X-Signature: t=UNIX_SECONDS,v1=HEX_HMAC_SHA256`."""
    if not signature_header:
        return (False, "Missing X-Signature header")

    parts: dict[str, str] = {}
    for item in signature_header.split(","):
        if "=" not in item:
            return (False, "Malformed X-Signature header")
        k, v = item.split("=", 1)
        parts[k.strip()] = v.strip()

    raw_t = parts.get("t")
    provided_v1 = parts.get("v1")
    if not raw_t or not provided_v1:
        return (False, "Malformed X-Signature header: missing t or v1")

    try:
        ts = int(raw_t)
    except ValueError:
        return (False, "Malformed X-Signature timestamp")

    if len(provided_v1) != 64:
        return (False, "Malformed X-Signature v1 digest")

    settings = get_settings()
    tol = (
        tolerance_seconds
        if tolerance_seconds is not None
        else settings.WEBHOOK_TIMESTAMP_TOLERANCE_SECONDS
    )
    current = now_ts if now_ts is not None else int(time.time())

    if current - ts > tol:
        return (False, "Webhook timestamp is stale")
    if ts - current > 60:
        return (False, "Webhook timestamp is unreasonably in the future")

    key = (secret or settings.PAYMENT_WEBHOOK_SECRET).encode("utf-8")
    signed_payload = f"{ts}.".encode() + raw_body
    expected_v1 = hmac.new(key, signed_payload, hashlib.sha256).hexdigest()

    if not hmac.compare_digest(expected_v1, provided_v1.lower()):
        return (False, "Invalid webhook signature")

    return (True, "ok")
