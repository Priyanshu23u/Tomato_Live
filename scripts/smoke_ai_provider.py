import argparse
import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.config import get_settings  # noqa: E402


def sign_webhook(raw_body: bytes, secret: str) -> str:
    ts = int(time.time())
    signed = f"{ts}.".encode() + raw_body
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


async def run_ai_smoke(base_url: str, webhook_secret: str) -> None:
    settings = get_settings()
    llm_configured = bool(settings.LLM_API_KEY and settings.LLM_API_URL)
    llm_provider = settings.LLM_PROVIDER
    llm_model = settings.LLM_MODEL
    print(f"AI_PROVIDER_CONFIGURED={llm_configured} provider={llm_provider} model={llm_model}")
    if not llm_configured:
        print("NOTE: Set LLM_API_KEY or GROQ_API_KEY in .env to verify live Groq tool calling.")

    async with httpx.AsyncClient(base_url=base_url, timeout=20.0) as client:
        actors = (
            await client.post(
                "/api/eval/actors",
                json={
                    "riders": 0,
                    "restaurants": 1,
                    "customers": 2,
                    "near": {"lat": 12.9716, "lng": 77.5946},
                },
            )
        ).json()
        c1, c2 = actors["customers"][0], actors["customers"][1]
        rest = actors["restaurants"][0]
        c1_h = {"Authorization": f"Bearer {c1['token']}"}
        c2_h = {"Authorization": f"Bearer {c2['token']}"}

        ord_resp = await client.post(
            "/api/orders",
            headers={**c1_h, "Idempotency-Key": f"aismoke-{uuid.uuid4().hex[:8]}"},
            json={
                "restaurant_id": rest["id"],
                "delivery_lat": 12.98,
                "delivery_lng": 77.60,
                "items": [{"name": "AI Burger", "quantity": 1, "price_cents": 250}],
            },
        )
        assert ord_resp.status_code == 201
        oid = ord_resp.json()["id"]

        wh_body = json.dumps(
            {
                "id": f"evt_ai_{uuid.uuid4().hex[:8]}",
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": 250},
            }
        ).encode("utf-8")
        sig = sign_webhook(wh_body, webhook_secret)
        assert (
            await client.post(
                "/api/payments/webhook",
                content=wh_body,
                headers={"Content-Type": "application/json", "X-Signature": sig},
            )
        ).status_code == 200

        q1 = await client.post(
            "/api/support/ask",
            headers=c1_h,
            json={"question": "Where is my order?", "order_id": oid},
        )
        assert q1.status_code == 200
        b1 = q1.json()
        assert b1["grounded"] is True
        assert len(b1["tool_calls"]) >= 1

        q2 = await client.post(
            "/api/support/ask",
            headers=c1_h,
            json={"question": "Why is my order late?", "order_id": oid},
        )
        assert q2.status_code == 200
        b2 = q2.json()
        assert b2["grounded"] is True

        # Unauthorized access blocked
        q_unauth = await client.post(
            "/api/support/ask",
            headers=c2_h,
            json={"question": "Where is my order?", "order_id": oid},
        )
        assert q_unauth.status_code == 200
        assert "Unable to access" in q_unauth.json()["answer"] or "403" in str(q_unauth.json())

        print(f"AI_SMOKE_PASSED mode={b1['mode']} order_id={oid}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato Live AI Support Smoke Test")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--webhook-secret", default="whsec_aiopen_r2_test")
    args = parser.parse_args()
    try:
        asyncio.run(run_ai_smoke(args.base_url, args.webhook_secret))
    except Exception as exc:
        print(f"AI_SMOKE_FAILED: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
