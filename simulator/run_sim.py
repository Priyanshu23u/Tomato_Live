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

import httpx

CITY_LAT = 12.9716
CITY_LNG = 77.5946


def sign_timestamped_webhook(raw_body: bytes, secret: str) -> str:
    ts = int(time.time())
    signed = f"{ts}.".encode() + raw_body
    v1 = hmac.new(secret.encode("utf-8"), signed, hashlib.sha256).hexdigest()
    return f"t={ts},v1={v1}"


def percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = int(pct * (len(sorted_vals) - 1))
    return sorted_vals[idx]


def summarize_latencies(vals: list[float]) -> dict:
    if not vals:
        return {"count": 0, "min": 0.0, "avg": 0.0, "p50": 0.0, "p95": 0.0, "p99": 0.0, "max": 0.0}
    s = sorted(vals)
    return {
        "count": len(s),
        "min": round(s[0], 2),
        "avg": round(statistics.mean(s), 2),
        "p50": round(percentile(s, 0.50), 2),
        "p95": round(percentile(s, 0.95), 2),
        "p99": round(percentile(s, 0.99), 2),
        "max": round(s[-1], 2),
    }


@dataclass
class SimStats:
    total_requests: int = 0
    unexpected_errors: int = 0
    expected_conflicts: int = 0
    initial_location_updates: int = 0
    periodic_location_updates: int = 0
    orders_created: int = 0
    webhooks_sent: int = 0
    offers_accepted: int = 0
    offers_intentionally_ignored: int = 0
    orders_delivered: int = 0
    ready_to_offer_ms: list[float] = field(default_factory=list)
    ready_to_assigned_ms: list[float] = field(default_factory=list)
    offer_accept_ms: list[float] = field(default_factory=list)
    rider_active_peaks: dict[str, int] = field(default_factory=dict)
    order_rider_map: dict[str, set[str]] = field(default_factory=dict)
    sample_errors: list[str] = field(default_factory=list)

    def record(
        self, status_code: int | None, expected_statuses: set[int], err: str | None = None
    ) -> None:
        self.total_requests += 1
        if status_code is not None and status_code in expected_statuses:
            return
        if status_code in (409,):
            self.expected_conflicts += 1
            return
        self.unexpected_errors += 1
        if err and len(self.sample_errors) < 20:
            self.sample_errors.append(err)


async def run_simulation(
    *,
    base_url: str,
    scenario: str,
    num_riders: int,
    num_orders: int,
    capacity: int,
    creation_window_seconds: int,
    ping_interval_seconds: float,
    drain_timeout_seconds: int,
    webhook_secret: str,
) -> dict:
    run_tag = uuid.uuid4().hex[:8]
    stats = SimStats()
    limits = httpx.Limits(max_connections=250, max_keepalive_connections=120)

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, limits=limits) as client:
        h_resp = await client.get("/health")
        h_resp.raise_for_status()

        # 1. Provision actors via /api/eval/actors
        eval_resp = await client.post(
            "/api/eval/actors",
            json={
                "riders": num_riders,
                "restaurants": 8,
                "customers": 50,
                "near": {"lat": CITY_LAT, "lng": CITY_LNG},
                "rider_capacity": capacity,
            },
        )
        eval_resp.raise_for_status()
        actors = eval_resp.json()
        riders = [
            {
                "id": r["id"],
                "token": r["token"],
                "lat": CITY_LAT + random.uniform(-0.02, 0.02),
                "lng": CITY_LNG + random.uniform(-0.02, 0.02),
                "is_online": True,
            }
            for r in actors["riders"]
        ]
        restaurants = actors["restaurants"]
        customers = actors["customers"]

        # 2. Initial rider locations
        async def send_loc(rd: dict, is_initial: bool = False) -> None:
            rd["lat"] += random.uniform(-0.0008, 0.0008)
            rd["lng"] += random.uniform(-0.0008, 0.0008)
            try:
                resp = await client.post(
                    f"/api/riders/{rd['id']}/location",
                    headers={"Authorization": f"Bearer {rd['token']}"},
                    json={"lat": rd["lat"], "lng": rd["lng"], "is_online": rd["is_online"]},
                )
                stats.record(resp.status_code, {200}, f"loc {resp.status_code}")
                if resp.status_code == 200:
                    if is_initial:
                        stats.initial_location_updates += 1
                    else:
                        stats.periodic_location_updates += 1
                    cnt = int(resp.json().get("active_orders_count", 0))
                    if cnt > stats.rider_active_peaks.get(rd["id"], 0):
                        stats.rider_active_peaks[rd["id"]] = cnt
            except Exception as exc:
                stats.record(None, {200}, f"loc exc: {exc}")

        await asyncio.gather(*(send_loc(rd, is_initial=True) for rd in riders))

        stop_event = asyncio.Event()
        order_confirmed_at: dict[str, float] = {}
        order_first_offer_recorded: set[str] = set()
        ignored_offer_ids: set[str] = set()

        async def rider_loop(idx: int, rd: dict) -> None:
            headers = {"Authorization": f"Bearer {rd['token']}"}
            next_ping = time.perf_counter() + random.uniform(0.0, ping_interval_seconds)

            while not stop_event.is_set():
                now = time.perf_counter()
                if now >= next_ping:
                    if scenario == "adversarial" and idx % 15 == 0 and random.random() < 0.15:
                        rd["is_online"] = not rd["is_online"]
                    else:
                        rd["is_online"] = True
                    await send_loc(rd, is_initial=False)
                    next_ping = now + ping_interval_seconds

                # Poll pending offers
                try:
                    off_resp = await client.get(f"/api/riders/{rd['id']}/offers", headers=headers)
                    stats.record(off_resp.status_code, {200}, f"offers {off_resp.status_code}")
                    if off_resp.status_code == 200:
                        for item in off_resp.json().get("offers", []):
                            oid = item["order_id"]
                            offer_id = item["offer_id"]
                            if oid not in order_first_offer_recorded and oid in order_confirmed_at:
                                order_first_offer_recorded.add(oid)
                                stats.ready_to_offer_ms.append(
                                    (time.perf_counter() - order_confirmed_at[oid]) * 1000.0
                                )

                            # In adversarial mode, 10% of offers are ignored to test timeout
                            if (
                                scenario == "adversarial"
                                and offer_id not in ignored_offer_ids
                                and random.random() < 0.10
                            ):
                                ignored_offer_ids.add(offer_id)
                                stats.offers_intentionally_ignored += 1
                                continue
                            if offer_id in ignored_offer_ids:
                                continue

                            t_acc0 = time.perf_counter()
                            acc_resp = await client.post(
                                f"/api/riders/{rd['id']}/offers/{offer_id}/accept",
                                headers=headers,
                            )
                            stats.record(
                                acc_resp.status_code, {200, 409}, f"accept {acc_resp.status_code}"
                            )
                            if acc_resp.status_code == 200:
                                stats.offers_accepted += 1
                                elapsed_acc = (time.perf_counter() - t_acc0) * 1000.0
                                stats.offer_accept_ms.append(elapsed_acc)
                                stats.order_rider_map.setdefault(oid, set()).add(rd["id"])
                                if oid in order_confirmed_at:
                                    stats.ready_to_assigned_ms.append(
                                        (time.perf_counter() - order_confirmed_at[oid]) * 1000.0
                                    )
                                # Schedule pickup & delivery
                                asyncio.create_task(_complete_order(client, oid, headers, stats))
                except Exception as exc:
                    stats.record(None, {200}, f"poll exc: {exc}")

                try:
                    await asyncio.wait_for(stop_event.wait(), timeout=0.6)
                except TimeoutError:
                    pass

        async def _complete_order(
            cli: httpx.AsyncClient, oid: str, headers: dict, st: SimStats
        ) -> None:
            await asyncio.sleep(random.uniform(1.0, 2.0))
            try:
                p = await cli.post(
                    f"/api/orders/{oid}/status", headers=headers, json={"status": "PICKED_UP"}
                )
                st.record(p.status_code, {200}, f"pickup {p.status_code}")
                await asyncio.sleep(random.uniform(1.5, 2.5))
                d = await cli.post(
                    f"/api/orders/{oid}/status", headers=headers, json={"status": "DELIVERED"}
                )
                st.record(d.status_code, {200}, f"deliver {d.status_code}")
                if d.status_code == 200:
                    st.orders_delivered += 1
            except Exception as exc:
                st.record(None, {200}, f"complete exc: {exc}")

        sim_start = time.perf_counter()
        rider_tasks = [asyncio.create_task(rider_loop(i, rd)) for i, rd in enumerate(riders)]

        # 3. Sustained order creation over creation_window_seconds
        interval = creation_window_seconds / max(1, num_orders)
        order_sem = asyncio.Semaphore(25)
        created_order_ids: list[str] = []

        async def create_and_pay_order(idx: int) -> None:
            target_t = sim_start + idx * interval
            delay = target_t - time.perf_counter()
            if delay > 0:
                await asyncio.sleep(delay)

            async with order_sem:
                cust = customers[idx % len(customers)]
                rest = restaurants[idx % len(restaurants)]
                idem_key = f"sim-{run_tag}-{idx}"
                body = {
                    "restaurant_id": rest["id"],
                    "delivery_lat": CITY_LAT + random.uniform(-0.015, 0.015),
                    "delivery_lng": CITY_LNG + random.uniform(-0.015, 0.015),
                    "items": [{"name": "Meal", "quantity": 1, "price_cents": 250}],
                }
                try:
                    c_resp = await client.post(
                        "/api/orders",
                        headers={
                            "Authorization": f"Bearer {cust['token']}",
                            "Idempotency-Key": idem_key,
                        },
                        json=body,
                    )
                    stats.record(c_resp.status_code, {201}, f"create {c_resp.status_code}")
                    if c_resp.status_code != 201:
                        return
                    stats.orders_created += 1
                    oid = c_resp.json()["id"]
                    created_order_ids.append(oid)

                    # In adversarial mode, send duplicate idempotent order + duplicate webhook
                    if scenario == "adversarial" and idx % 10 == 0:
                        dup_c = await client.post(
                            "/api/orders",
                            headers={
                                "Authorization": f"Bearer {cust['token']}",
                                "Idempotency-Key": idem_key,
                            },
                            json=body,
                        )
                        stats.record(dup_c.status_code, {201}, f"dup_create {dup_c.status_code}")

                    wh_bytes = json.dumps(
                        {
                            "id": f"evt_{run_tag}_{idx}",
                            "type": "payment.succeeded",
                            "data": {"order_id": oid, "amount": 250},
                        }
                    ).encode("utf-8")
                    sig = sign_timestamped_webhook(wh_bytes, webhook_secret)
                    w_resp = await client.post(
                        "/api/payments/webhook",
                        content=wh_bytes,
                        headers={"Content-Type": "application/json", "X-Signature": sig},
                    )
                    stats.record(w_resp.status_code, {200}, f"webhook {w_resp.status_code}")
                    if w_resp.status_code == 200:
                        stats.webhooks_sent += 1

                    if scenario == "adversarial" and idx % 10 == 0:
                        w_dup = await client.post(
                            "/api/payments/webhook",
                            content=wh_bytes,
                            headers={"Content-Type": "application/json", "X-Signature": sig},
                        )
                        stats.record(w_dup.status_code, {409}, f"dup_wh {w_dup.status_code}")

                    # Restaurant transitions: PLACED -> ACCEPTED -> READY
                    acc_resp = await client.post(
                        f"/api/orders/{oid}/status",
                        headers={"Authorization": f"Bearer {rest['token']}"},
                        json={"status": "ACCEPTED"},
                    )
                    stats.record(acc_resp.status_code, {200}, f"accept {acc_resp.status_code}")
                    order_confirmed_at[oid] = time.perf_counter()
                    rdy_resp = await client.post(
                        f"/api/orders/{oid}/status",
                        headers={"Authorization": f"Bearer {rest['token']}"},
                        json={"status": "READY"},
                    )
                    stats.record(rdy_resp.status_code, {200}, f"ready {rdy_resp.status_code}")
                except Exception as exc:
                    stats.record(None, {200}, f"order exc: {exc}")

        await asyncio.gather(*(create_and_pay_order(i) for i in range(num_orders)))
        creation_elapsed = time.perf_counter() - sim_start

        # 4. Drain phase
        drain_start = time.perf_counter()
        while time.perf_counter() - drain_start < drain_timeout_seconds:
            if stats.orders_delivered >= stats.orders_created and stats.orders_created > 0:
                break
            await asyncio.sleep(1.0)
        drain_elapsed = time.perf_counter() - drain_start

        stop_event.set()
        await asyncio.gather(*rider_tasks, return_exceptions=True)
        total_elapsed = time.perf_counter() - sim_start

        m_resp = await client.get(
            "/api/v1/dispatch/metrics",
            headers={"Authorization": f"Bearer {customers[0]['token']}"},
        )
        queue_metrics = m_resp.json() if m_resp.status_code == 200 else {}

        s_resp = await client.get(
            "/api/dispatch/surge",
            headers={"Authorization": f"Bearer {customers[0]['token']}"},
        )
        surge_metrics = s_resp.json() if s_resp.status_code == 200 else {}

    double_assignments = sum(1 for rs in stats.order_rider_map.values() if len(rs) > 1)
    capacity_violations = sum(1 for pk in stats.rider_active_peaks.values() if pk > capacity)
    err_rate = (
        (stats.unexpected_errors / stats.total_requests * 100.0) if stats.total_requests else 0.0
    )
    comp_pct = (
        (stats.offers_accepted / stats.orders_created * 100.0) if stats.orders_created else 0.0
    )

    return {
        "scenario": scenario,
        "config": {
            "riders": num_riders,
            "orders": num_orders,
            "capacity": capacity,
            "creation_window_seconds": creation_window_seconds,
            "ping_interval_seconds": ping_interval_seconds,
            "actual_creation_seconds": round(creation_elapsed, 2),
            "actual_drain_seconds": round(drain_elapsed, 2),
            "total_elapsed_seconds": round(total_elapsed, 2),
        },
        "throughput": {
            "total_http_requests": stats.total_requests,
            "unexpected_errors": stats.unexpected_errors,
            "expected_conflicts": stats.expected_conflicts,
            "unexpected_error_rate_pct": round(err_rate, 3),
            "initial_location_updates": stats.initial_location_updates,
            "periodic_location_updates": stats.periodic_location_updates,
            "periodic_location_throughput_rps": round(
                stats.periodic_location_updates / max(total_elapsed, 0.1), 2
            ),
        },
        "orders": {
            "created": stats.orders_created,
            "webhooks_sent": stats.webhooks_sent,
            "assigned": stats.offers_accepted,
            "delivered": stats.orders_delivered,
            "offers_intentionally_ignored": stats.offers_intentionally_ignored,
            "assignment_completion_pct": round(comp_pct, 2),
        },
        "latencies_ms": {
            "ready_to_first_offer": summarize_latencies(stats.ready_to_offer_ms),
            "ready_to_assigned": summarize_latencies(stats.ready_to_assigned_ms),
            "offer_accept": summarize_latencies(stats.offer_accept_ms),
        },
        "correctness": {
            "double_assignment_violations": double_assignments,
            "rider_capacity_violations": capacity_violations,
        },
        "queue_metrics": queue_metrics,
        "surge_metrics": surge_metrics,
        "sample_errors": stats.sample_errors,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Tomato Live Load & Dispatch Simulator")
    parser.add_argument("--base-url", default="http://localhost:8000")
    parser.add_argument(
        "--scenario",
        choices=["standard", "adversarial", "recovery", "bonus"],
        default="standard",
    )
    parser.add_argument("--riders", type=int, default=100)
    parser.add_argument("--orders", type=int, default=300)
    parser.add_argument("--capacity", type=int, default=2)
    parser.add_argument("--duration", type=int, default=120)
    parser.add_argument("--ping-interval", type=float, default=5.0)
    parser.add_argument("--drain-timeout", type=int, default=45)
    parser.add_argument("--webhook-secret", default="whsec_aiopen_r2_test")
    parser.add_argument("--output-json", default="")
    args = parser.parse_args()

    report = asyncio.run(
        run_simulation(
            base_url=args.base_url,
            scenario=args.scenario,
            num_riders=args.riders,
            num_orders=args.orders,
            capacity=args.capacity,
            creation_window_seconds=args.duration,
            ping_interval_seconds=args.ping_interval,
            drain_timeout_seconds=args.drain_timeout,
            webhook_secret=args.webhook_secret,
        )
    )
    text = json.dumps(report, indent=2)
    if args.output_json:
        with open(args.output_json, "w", encoding="utf-8") as f:
            f.write(text)
    print(text)


if __name__ == "__main__":
    main()
