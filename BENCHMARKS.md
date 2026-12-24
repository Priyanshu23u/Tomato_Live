# Tomato Live — Benchmark & Verification Report

All benchmarks were executed against the live Docker Compose stack (`postgres:16-alpine`, `redis:7-alpine` with `--appendonly yes`, `api`, and `worker`).

---

## 1. Benchmark Methodology Correction (Phase 1 vs Phase 2)
- **Phase 1 discrepancy**: The Phase 1 simulator sent rider GPS pings every `1.2–2.2s` (`59.2 req/s`), paced 300 orders over ~60s, and exited at `93.67s` while measuring worker-internal `assigned_at - confirmed_at` directly.
- **Phase 2 correction**: `simulator/run_sim.py` now:
  - Separates initial rider seeding (`100` calls) from periodic 5.0-second GPS pings (`~18–20 req/s`).
  - Paces 300 orders over a sustained **120-second creation window** (`119.63s` actual) followed by a drain phase.
  - Uses the full offer-acceptance lifecycle (`GET /api/riders/{id}/offers` + `POST /api/riders/{id}/offers/{offerId}/accept`) and measures end-to-end **READY-to-first-offer**, **READY-to-assigned**, and **offer-accept** latencies.

---

## 2. Scenario Results Summary

| Scenario | Riders | Orders | Elapsed | Periodic GPS (req/s) | Unexpected Errors | Assigned / Delivered | Ready->Offer p50 / p95 | Ready->Assigned p50 / p95 | Double Assign / Cap Violations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A. Standard (120s)** (`benchmarks/standard_120s.json`) | 100 | 300 | 120.63s | 18.12 | 0 / 23,093 (0.0%) | 308* / 300 | 355.23 ms / 644.70 ms | 372.80 ms / 713.38 ms | 0 / 0 |
| **B. Adversarial** (`benchmarks/adversarial.json`) | 40 | 60 | 64.56s | 7.30 | 0 / 5,045 (0.0%) | 58 / 58 (11 ignored) | 16.39 s / 48.01 s | 17.28 s / 48.56 s | 0 / 0 |
| **C. Worker Restart Recovery** (`benchmarks/recovery.json`) | 30 | 40 | 58.43s | 5.51 | 0 / 3,436 (0.0%) | 42* / 40 | 633.23 ms / 32.72 s | 685.63 ms / 32.73 s | 0 / 0 |
| **D. Bonus (Batching + Surge)** (`benchmarks/bonus.json`) | 20 | 50 | 54.55s | 3.67 | 0 / 2,270 (0.0%) | 50 / 50 (100%) | 15.43 s / 33.40 s | 15.44 s / 33.41 s | 0 / 0 |

*\*Note: In Scenarios A and C, riders from the benchmark pool also accepted 8 and 2 leftover `READY` orders from prior test runs in the shared database; all 300 and 40 orders created by the respective runs were delivered.*

---

## 3. Direct PostgreSQL Invariant Verification
Executed directly against `postgres:16-alpine` after benchmarks:
```sql
SELECT count(*) AS double_assignments FROM (
  SELECT order_id FROM order_assignments WHERE is_active = true GROUP BY order_id HAVING count(*) > 1
) t;
-- 0

SELECT count(*) AS duplicate_pending_offers FROM (
  SELECT order_id FROM dispatch_offers WHERE status = 'PENDING' GROUP BY order_id HAVING count(*) > 1
) t2;
-- 0

SELECT count(*) AS capacity_violations FROM riders
WHERE active_orders_count > capacity OR active_orders_count < 0;
-- 0
```

---

## 4. Reproducible Commands
```bash
# Scenario A: Standard 120s
docker compose exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --scenario standard --riders 100 --orders 300 --capacity 2 --duration 120 --ping-interval 5.0 --drain-timeout 45

# Scenario B: Adversarial
docker compose exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --scenario adversarial --riders 40 --orders 60 --capacity 2 --duration 30 --ping-interval 5.0 --drain-timeout 35

# Scenario D: Bonus (with BATCHING_ENABLED=true SURGE_ENABLED=true)
docker compose exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --scenario bonus --riders 20 --orders 50 --capacity 2 --duration 25 --ping-interval 5.0 --drain-timeout 35
```
