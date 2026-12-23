import argparse
import asyncio
import hashlib
import hmac
import json
import random
import statistics
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime

import httpx

CITY_LAT = 12.9716
CITY_LNG = 77.5946


def sign_webhook(raw_body: bytes, secret: str) -> str:
    digest = hmac.new(secret.encode("utf-8"), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


@dataclass
class SimStats:
    total_requests: int = 0
    failed_requests: int = 0
    location_updates_ok: int = 0
    orders_created: int = 0
    webhooks_sent: int = 0
    orders_assigned: int = 0
    orders_delivered: int = 0
    dispatch_latencies_ms: list[float] = field(default_factory=list)
    rider_active_peaks: dict[str, int] = field(default_factory=dict)
    order_rider_map: dict[str, set[str]] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)

    def record_req(self, ok: bool, err: str | None = None) -> None:
        self.total_requests += 1
        if not ok:
            self.failed_requests += 1
            if err and len(self.errors) < 20:
                self.errors.append(err)


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = int(pct * (len(sorted_vals) - 1))
    return sorted_vals[idx]


async def run_simulation(
    base_url: str,
    num_riders: int,
    num_orders: int,
    capacity: int,
    duration_seconds: int,
    webhook_secret: str,
) -> dict:
    run_tag = uuid.uuid4().hex[:8]
    stats = SimStats()
    limits = httpx.Limits(max_connections=200, max_keepalive_connections=100)

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, limits=limits) as client:
        # 1. Health check
        r = await client.get("/health")
        r.raise_for_status()

        # 2. Provision restaurants, customers, and riders
        restaurants = []
        for i in range(10):
            lat = CITY_LAT + random.uniform(-0.02, 0.02)
            lng = CITY_LNG + random.uniform(-0.02, 0.02)
            resp = await client.post(
                "/api/v1/actors/restaurants",
                json={
                    "email": f"sim_rest_{run_tag}_{i}@example.com",
                    "name": f"Sim Kitchen {i}",
                    "lat": lat,
                    "lng": lng,
                    "prep_time_minutes": 8,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            restaurants.append({"id": data["actor_id"], "lat": lat, "lng": lng})

        customers = []
        for i in range(30):
            resp = await client.post(
                "/api/v1/actors/customers",
                json={
                    "email": f"sim_cust_{run_tag}_{i}@example.com",
                    "full_name": f"Sim Customer {i}",
                },
            )
            resp.raise_for_status()
            customers.append(resp.json())

        riders = []
        for i in range(num_riders):
            lat = CITY_LAT + random.uniform(-0.025, 0.025)
            lng = CITY_LNG + random.uniform(-0.025, 0.025)
            resp = await client.post(
                "/api/v1/actors/riders",
                json={
                    "email": f"sim_rider_{run_tag}_{i}@example.com",
                    "full_name": f"Sim Rider {i}",
                    "capacity": capacity,
                    "lat": lat,
                    "lng": lng,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            riders.append(
                {
                    "id": data["actor_id"],
                    "token": data["access_token"],
                    "lat": lat,
                    "lng": lng,
                }
            )

        # Seed initial rider locations so all riders are online before orders arrive
        async def send_loc(rider: dict) -> None:
            rider["lat"] += random.uniform(-0.001, 0.001)
            rider["lng"] += random.uniform(-0.001, 0.001)
            try:
                resp = await client.post(
                    "/api/v1/riders/location",
                    headers={"Authorization": f"Bearer {rider['token']}"},
                    json={"lat": rider["lat"], "lng": rider["lng"], "is_online": True},
                )
                ok = resp.status_code == 200
                stats.record_req(ok, None if ok else f"loc {resp.status_code}: {resp.text[:80]}")
                if ok:
                    stats.location_updates_ok += 1
                    body = resp.json()
                    active_cnt = int(body.get("active_orders_count", 0))
                    prev = stats.rider_active_peaks.get(rider["id"], 0)
                    if active_cnt > prev:
                        stats.rider_active_peaks[rider["id"]] = active_cnt
            except Exception as exc:
                stats.record_req(False, f"loc exc: {exc}")

        await asyncio.gather(*(send_loc(rd) for rd in riders))

        stop_event = asyncio.Event()
        rider_by_id = {r["id"]: r for r in riders}
        assigned_queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()

        async def rider_mover(rider: dict) -> None:
            while not stop_event.is_set():
                await send_loc(rider)
                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=random.uniform(1.2, 2.2))
                except TimeoutError:
                    pass

        async def order_completer() -> None:
            while not stop_event.is_set() or not assigned_queue.empty():
                try:
                    order_id, rider_id = await asyncio.wait_for(assigned_queue.get(), timeout=0.5)
                except TimeoutError:
                    continue
                rider = rider_by_id.get(rider_id)
                if rider is None:
                    continue
                headers = {"Authorization": f"Bearer {rider['token']}"}
                await asyncio.sleep(random.uniform(0.8, 1.5))
                try:
                    p_resp = await client.post(f"/api/v1/orders/{order_id}/pickup", headers=headers)
                    stats.record_req(
                        p_resp.status_code == 200,
                        None if p_resp.status_code == 200 else f"pickup {p_resp.status_code}",
                    )
                    await asyncio.sleep(random.uniform(1.2, 2.0))
                    d_resp = await client.post(
                        f"/api/v1/orders/{order_id}/deliver", headers=headers
                    )
                    ok = d_resp.status_code == 200
                    stats.record_req(ok, None if ok else f"deliver {d_resp.status_code}")
                    if ok:
                        stats.orders_delivered += 1
                except Exception as exc:
                    stats.record_req(False, f"complete exc: {exc}")

        sim_start = time.perf_counter()
        mover_tasks = [asyncio.create_task(rider_mover(rd)) for rd in riders]
        completer_tasks = [asyncio.create_task(order_completer()) for _ in range(16)]

        # Pace orders over ~65% of duration_seconds so orders can be dispatched & delivered
        order_window = max(10.0, duration_seconds * 0.65)
        interval = order_window / max(1, num_orders)
        order_sem = asyncio.Semaphore(25)

        async def run_single_order(idx: int) -> None:
            await asyncio.sleep(idx * interval)
            async with order_sem:
                cust = customers[idx % len(customers)]
                rest = restaurants[idx % len(restaurants)]
                idem_key = f"sim-{run_tag}-{idx}"
                try:
                    c_resp = await client.post(
                        "/api/v1/orders",
                        headers={
                            "Authorization": f"Bearer {cust['access_token']}",
                            "Idempotency-Key": idem_key,
                        },
                        json={
                            "restaurant_id": rest["id"],
                            "delivery_lat": rest["lat"] + random.uniform(-0.015, 0.015),
                            "delivery_lng": rest["lng"] + random.uniform(-0.015, 0.015),
                            "delivery_address": f"{idx} Sim Street",
                            "items": [{"name": "Pizza", "quantity": 1, "price_cents": 1500}],
                            "auto_confirm": False,
                        },
                    )
                    ok = c_resp.status_code == 201
                    stats.record_req(ok, None if ok else f"create {c_resp.status_code}")
                    if not ok:
                        return
                    stats.orders_created += 1
                    order_id = c_resp.json()["id"]

                    wh_payload = json.dumps(
                        {
                            "event_id": f"evt-{run_tag}-{idx}",
                            "event_type": "payment_succeeded",
                            "order_id": order_id,
                            "amount_cents": 1500,
                        }
                    ).encode("utf-8")
                    sig = sign_webhook(wh_payload, webhook_secret)
                    w_resp = await client.post(
                        "/api/v1/webhooks/payment",
                        content=wh_payload,
                        headers={
                            "Content-Type": "application/json",
                            "X-Signature": sig,
                        },
                    )
                    w_ok = w_resp.status_code == 200
                    stats.record_req(w_ok, None if w_ok else f"webhook {w_resp.status_code}")
                    if not w_ok:
                        return
                    stats.webhooks_sent += 1

                    # Poll for assignment
                    deadline = time.perf_counter() + 25.0
                    while time.perf_counter() < deadline:
                        g_resp = await client.get(
                            f"/api/v1/orders/{order_id}",
                            headers={"Authorization": f"Bearer {cust['access_token']}"},
                        )
                        g_ok = g_resp.status_code == 200
                        stats.record_req(g_ok, None if g_ok else f"get {g_resp.status_code}")
                        if g_ok:
                            odata = g_resp.json()
                            if odata["assigned_rider_id"] is not None:
                                rid = odata["assigned_rider_id"]
                                stats.order_rider_map.setdefault(order_id, set()).add(rid)
                                stats.orders_assigned += 1
                                if odata.get("confirmed_at") and odata.get("assigned_at"):
                                    c_dt = datetime.fromisoformat(odata["confirmed_at"])
                                    a_dt = datetime.fromisoformat(odata["assigned_at"])
                                    lat_ms = (a_dt - c_dt).total_seconds() * 1000.0
                                    stats.dispatch_latencies_ms.append(max(0.0, lat_ms))
                                await assigned_queue.put((order_id, rid))
                                break
                        await asyncio.sleep(0.25)
                except Exception as exc:
                    stats.record_req(False, f"order exc: {exc}")

        order_tasks = [asyncio.create_task(run_single_order(i)) for i in range(num_orders)]
        await asyncio.gather(*order_tasks)

        # Wait remaining time up to duration_seconds for deliveries to finish
        elapsed = time.perf_counter() - sim_start
        remaining = max(0.0, duration_seconds - elapsed)
        if remaining > 0:
            await asyncio.sleep(min(remaining, 15.0))

        stop_event.set()
        await asyncio.gather(*mover_tasks, return_exceptions=True)
        await asyncio.gather(*completer_tasks, return_exceptions=True)

        total_elapsed = time.perf_counter() - sim_start
        metrics_resp = await client.get(
            "/api/v1/dispatch/metrics",
            headers={"Authorization": f"Bearer {customers[0]['access_token']}"},
        )
        queue_metrics = metrics_resp.json() if metrics_resp.status_code == 200 else {}

    sorted_lat = sorted(stats.dispatch_latencies_ms)
    double_assignment_violations = sum(
        1 for rset in stats.order_rider_map.values() if len(rset) > 1
    )
    capacity_violations = sum(1 for peak in stats.rider_active_peaks.values() if peak > capacity)

    error_rate = (
        (stats.failed_requests / stats.total_requests) * 100.0 if stats.total_requests else 0.0
    )
    completion_rate = (
        (stats.orders_assigned / stats.orders_created) * 100.0 if stats.orders_created else 0.0
    )

    return {
        "config": {
            "riders": num_riders,
            "orders": num_orders,
            "capacity": capacity,
            "target_duration_seconds": duration_seconds,
            "actual_elapsed_seconds": round(total_elapsed, 2),
        },
        "throughput": {
            "total_http_requests": stats.total_requests,
            "failed_http_requests": stats.failed_requests,
            "api_error_rate_pct": round(error_rate, 3),
            "location_updates_ok": stats.location_updates_ok,
            "location_ingestion_throughput_rps": round(
                stats.location_updates_ok / max(total_elapsed, 0.1), 2
            ),
        },
        "orders": {
            "created": stats.orders_created,
            "webhooks_sent": stats.webhooks_sent,
            "assigned": stats.orders_assigned,
            "delivered": stats.orders_delivered,
            "assignment_completion_pct": round(completion_rate, 2),
        },
        "dispatch_latency_ms": {
            "count": len(sorted_lat),
            "min": round(min(sorted_lat), 2) if sorted_lat else 0.0,
            "avg": round(statistics.mean(sorted_lat), 2) if sorted_lat else 0.0,
            "p50": round(percentile(sorted_lat, 0.50), 2),
            "p95": round(percentile(sorted_lat, 0.95), 2),
            "p99": round(percentile(sorted_lat, 0.99), 2),
            "max": round(max(sorted_lat), 2) if sorted_lat else 0.0,
        },
        "correctness": {
            "double_assignment_violations": double_assignment_violations,
            "rider_capacity_violations": capacity_violations,
        },
        "queue_metrics": queue_metrics,
        "sample_errors": stats.errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato Live Load Simulator")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--orders", type=int, default=300)
    parser.add_argument("--capacity", type=int, default=2)
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument(
        "--webhook-secret",
        default="change-me-webhook-hmac-secret-key",
    )
    args = parser.parse_args()

    report = asyncio.run(
        run_simulation(
            base_url=args.base_url,
            num_riders=args.riders,
            num_orders=args.orders,
            capacity=args.capacity,
            duration_seconds=args.duration,
            webhook_secret=args.webhook_secret,
        )
    )
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
