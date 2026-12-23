import threading
import time
from collections import defaultdict


class MetricsRegistry:
    """Thread-safe in-memory metrics collector for API & worker observability."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.counters: dict[str, int] = defaultdict(int)
        self.timings_ms: dict[str, list[float]] = defaultdict(list)
        self.start_time = time.time()

    def inc(self, name: str, value: int = 1) -> None:
        with self._lock:
            self.counters[name] += value

    def observe_ms(self, name: str, duration_ms: float) -> None:
        with self._lock:
            buf = self.timings_ms[name]
            buf.append(duration_ms)
            if len(buf) > 5000:
                del buf[: len(buf) - 5000]

    def snapshot(self) -> dict:
        with self._lock:
            timings_summary = {}
            for k, vals in self.timings_ms.items():
                if not vals:
                    continue
                s = sorted(vals)
                n = len(s)
                timings_summary[k] = {
                    "count": n,
                    "avg_ms": round(sum(s) / n, 2),
                    "p50_ms": round(s[int(0.50 * (n - 1))], 2),
                    "p95_ms": round(s[int(0.95 * (n - 1))], 2),
                    "p99_ms": round(s[int(0.99 * (n - 1))], 2),
                }
            return {
                "uptime_seconds": round(time.time() - self.start_time, 1),
                "counters": dict(self.counters),
                "timings": timings_summary,
            }


metrics = MetricsRegistry()
