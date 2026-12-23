from app.core.security import (
    compute_webhook_signature,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
    verify_webhook_signature,
)


def test_password_hash_and_verify():
    hashed = hash_password("super-secret-123")
    assert hashed != "super-secret-123"
    assert verify_password("super-secret-123", hashed)
    assert not verify_password("wrong-pass", hashed)


def test_jwt_roundtrip():
    token = create_access_token(subject="user-123", role="customer")
    payload = decode_access_token(token)
    assert payload["sub"] == "user-123"
    assert payload["role"] == "customer"


def test_webhook_hmac_signature():
    body = b'{"event_id":"e1","event_type":"payment_succeeded"}'
    sig = compute_webhook_signature(body, secret="test-secret")
    assert sig.startswith("sha256=")
    assert verify_webhook_signature(body, sig, secret="test-secret")
    assert not verify_webhook_signature(body, "sha256=deadbeef", secret="test-secret")
    assert not verify_webhook_signature(body, None, secret="test-secret")
