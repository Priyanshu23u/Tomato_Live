import argparse
import asyncio
import hashlib
import hmac
import json
import sys
import time
import uuid

import httpx


def sign_webhook(raw_body: bytes, secret: str) -> str:
    ts = int(time.time())
    signed = f"{ts}.".encode() + raw_body
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


async def run_smoke(base_url: str, webhook_secret: str) -> None:
    async with httpx.AsyncClient(base_url=base_url, timeout=15.0) as client:
        # 1. Health & Docs
        h = await client.get("/health")
        assert h.status_code == 200, f"/health failed: {h.status_code}"
        assert h.json()["postgres"] == "ok" and h.json()["redis"] == "ok"
        docs = await client.get("/docs")
        assert docs.status_code == 200, f"/docs failed: {docs.status_code}"

        # 2. Provision actors
        act_resp = await client.post(
            "/api/eval/actors",
            json={
                "riders": 1,
                "restaurants": 1,
                "customers": 2,
                "near": {"lat": 12.9716, "lng": 77.5946},
                "rider_capacity": 2,
            },
        )
        assert act_resp.status_code == 201, f"/api/eval/actors failed: {act_resp.text}"
        actors = act_resp.json()
        rider = actors["riders"][0]
        rest = actors["restaurants"][0]
        c1, c2 = actors["customers"][0], actors["customers"][1]
        assert rider["capacity"] == 2

        c1_h = {"Authorization": f"Bearer {c1['token']}"}
        c2_h = {"Authorization": f"Bearer {c2['token']}"}
        rest_h = {"Authorization": f"Bearer {rest['token']}"}
        r_h = {"Authorization": f"Bearer {rider['token']}"}

        # 3. Rider online
        loc = await client.post(
            f"/api/riders/{rider['id']}/location",
            headers=r_h,
            json={"lat": 12.9716, "lng": 77.5946, "is_online": True},
        )
        assert loc.status_code == 200, f"location failed: {loc.text}"

        # 4. Create order with Idempotency-Key
        idem = f"smoke-{uuid.uuid4().hex[:8]}"
        ord_resp = await client.post(
            "/api/orders",
            headers={**c1_h, "Idempotency-Key": idem},
            json={
                "restaurant_id": rest["id"],
                "delivery_lat": 12.9800,
                "delivery_lng": 77.6000,
                "items": [{"name": "Smoke Pizza", "quantity": 1, "price_cents": 250}],
            },
        )
        assert ord_resp.status_code == 201, f"create order failed: {ord_resp.text}"
        order = ord_resp.json()
        oid = order["id"]
        assert order["status"] == "PLACED"
        assert order["total"] == 250

        # Ownership check
        unauth_ord = await client.get(f"/api/orders/{oid}", headers=c2_h)
        assert unauth_ord.status_code == 403

        # Unpaid acceptance rejected (restaurant actor)
        unpaid_acc = await client.post(
            f"/api/orders/{oid}/status", headers=rest_h, json={"status": "ACCEPTED"}
        )
        assert unpaid_acc.status_code == 409

        # Forged payment webhook rejected
        wh_body = json.dumps(
            {
                "id": f"evt_smoke_{uuid.uuid4().hex[:8]}",
                "type": "payment.succeeded",
                "data": {"order_id": oid, "amount": 250},
            }
        ).encode("utf-8")
        forged = await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"X-Signature": "t=9999999999,v1=" + ("0" * 64)},
        )
        assert forged.status_code == 401

        # 5. Valid signed payment webhook -> stays PLACED (payment SUCCEEDED)
        sig = sign_webhook(wh_body, webhook_secret)
        wh_ok = await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"Content-Type": "application/json", "X-Signature": sig},
        )
        assert wh_ok.status_code == 200 and wh_ok.json()["order_status"] == "PLACED"

        # Replay webhook rejected with 409 PAYMENT_EVENT_REPLAYED
        wh_replay = await client.post(
            "/api/payments/webhook",
            content=wh_body,
            headers={"Content-Type": "application/json", "X-Signature": sig},
        )
        assert wh_replay.status_code == 409
        assert "PAYMENT_EVENT_REPLAYED" in wh_replay.json()["detail"]

        # Restaurant transitions: PLACED -> ACCEPTED -> READY
        acc_ord = await client.post(
            f"/api/orders/{oid}/status", headers=rest_h, json={"status": "ACCEPTED"}
        )
        assert acc_ord.status_code == 200 and acc_ord.json()["status"] == "ACCEPTED"
        rdy_ord = await client.post(
            f"/api/orders/{oid}/status", headers=rest_h, json={"status": "READY"}
        )
        assert rdy_ord.status_code == 200 and rdy_ord.json()["status"] == "READY"

        # 6. Poll rider offers (exact schema) & accept
        offer_id = None
        for _ in range(30):
            offs = await client.get(f"/api/riders/{rider['id']}/offers", headers=r_h)
            assert offs.status_code == 200
            for item in offs.json().get("offers", []):
                assert set(item.keys()) == {"offer_id", "order_id"}
                if item["order_id"] == oid:
                    offer_id = item["offer_id"]
                    break
            if offer_id:
                break
            await asyncio.sleep(0.25)
        assert offer_id is not None, "Rider never received offer"

        acc = await client.post(f"/api/riders/{rider['id']}/offers/{offer_id}/accept", headers=r_h)
        assert acc.status_code == 200, f"accept failed: {acc.text}"
        assert acc.json()["status"] == "ACCEPTED"

        ord_after_acc = await client.get(f"/api/orders/{oid}", headers=c1_h)
        assert ord_after_acc.status_code == 200
        assert (
            ord_after_acc.json()["status"] == "READY"
        ), f"Offer accept must not regress READY order: {ord_after_acc.json()}"

        # 7. SSE live tracking receives real GPS ping
        sse_events: list[str] = []
        async with asyncio.timeout(10.0):
            async with client.stream("GET", f"/api/orders/{oid}/track", headers=c1_h) as stream:
                assert stream.status_code == 200
                assert "text/event-stream" in stream.headers.get("content-type", "")

                async def ping_gps():
                    await asyncio.sleep(0.3)
                    await client.post(
                        f"/api/riders/{rider['id']}/location",
                        headers=r_h,
                        json={"lat": 12.9730, "lng": 77.5960, "is_online": True},
                    )

                t = asyncio.create_task(ping_gps())
                async for line in stream.aiter_lines():
                    if line:
                        sse_events.append(line)
                    if "12.973" in line:
                        break
                await t
        assert any("12.973" in e for e in sse_events), "SSE did not receive rider GPS ping"

        # 8. Grounded AI Support
        sup1 = await client.post(
            "/api/support/ask",
            headers=c1_h,
            json={"question": "Where is my order?", "order_id": oid},
        )
        assert sup1.status_code == 200 and sup1.json()["grounded"] is True
        sup2 = await client.post(
            "/api/support/ask",
            headers=c1_h,
            json={"question": "Why is my order late?", "order_id": oid},
        )
        assert sup2.status_code == 200 and sup2.json()["grounded"] is True

        # 9. PICKED_UP -> DELIVERED
        p = await client.post(
            f"/api/orders/{oid}/status", headers=r_h, json={"status": "PICKED_UP"}
        )
        assert p.status_code == 200 and p.json()["status"] == "PICKED_UP"
        d = await client.post(
            f"/api/orders/{oid}/status", headers=r_h, json={"status": "DELIVERED"}
        )
        assert d.status_code == 200 and d.json()["status"] == "DELIVERED"

        final_ord = await client.get(f"/api/orders/{oid}", headers=c1_h)
        assert final_ord.status_code == 200 and final_ord.json()["status"] == "DELIVERED"

        print(f"E2E_SMOKE_PASSED order_id={oid} offer_id={offer_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato Live Public HTTP E2E Smoke Test")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--webhook-secret", default="whsec_aiopen_r2_test")
    args = parser.parse_args()
    try:
        asyncio.run(run_smoke(args.base_url, args.webhook_secret))
    except Exception as exc:
        print(f"E2E_SMOKE_FAILED: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
