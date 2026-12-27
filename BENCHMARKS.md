# Tomato Live — Isolated Benchmark & Verification Report

All benchmarks below were executed in an **isolated Docker Compose project** (`docker compose -p tomato_bench`) with fresh `postgres:16-alpine` and `redis:7-alpine --appendonly yes` volumes, ensuring **zero cross-run order or actor contamination**.

---

## Isolated Scenario Results

| Scenario | Riders | Orders | Elapsed (Creation + Drain) | Periodic GPS (req/s) | Unexpected Errors | Assigned / Delivered | Ready->Offer p50 / p95 | Ready->Assigned p50 / p95 | Double Assign / Cap Violations |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| **A. Standard (120s, Contract-Aligned)** (`benchmarks/standard_120s.json`) | 100 | 300 | 123.66s (119.66s + 4.0s) | 2,246 (18.16 rps) | 0 / 24,322 (0.0%) | 300 / 300 (100%) | 338.88 ms / 623.18 ms | 359.95 ms / 639.82 ms | 0 / 0 |
| **B. Adversarial** (`benchmarks/adversarial.json`) | 40 | 60 | 86.59s (29.53s + 57.05s) | 629 (7.26 rps) | 1* / 6,661 (0.015%) | 60 / 60 (100%, 10 ignored) | 356.42 ms / 590.02 ms | 408.41 ms / 31.64 s | 0 / 0 |
| **C. Abrupt `SIGKILL` Recovery** (`benchmarks/recovery.json`) | 30 | 40 | 28.41s (24.40s + 4.0s) | 153 (5.39 rps) | 0 / 1,793 (0.0%) | 40 / 40 (100%) | 391.67 ms / 5.32 s | 409.69 ms / 5.33 s | 0 / 0 |
| **D. Bonus (Batching + Surge + Rate Limit)** (`benchmarks/bonus.json`) | 20 | 50 | 29.53s (24.53s + 5.01s) | 105 (3.56 rps) | 0 / 1,355 (0.0%) | 50 / 50 (100%) | 352.56 ms / 589.29 ms | 365.45 ms / 623.37 ms | 0 / 0 |

*\*In Scenario B, 1 transient client poll exception occurred during rider offline/online churn; all 60/60 orders were assigned and delivered with 0 capacity or double-assignment violations and 80/80 rider slots freed.*

---

## Reproducible Isolated Benchmark Command
```bash
docker compose -p tomato_bench up -d --build
docker compose -p tomato_bench exec -T api python -m simulator.run_sim --base-url http://localhost:8000 --scenario standard --riders 100 --orders 300 --capacity 2 --duration 120 --ping-interval 5.0 --drain-timeout 45
docker compose -p tomato_bench down -v
```
