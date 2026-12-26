"""
Algorithms: Sliding-Window Z-Score Anomaly Detection & SLA Percentile Math
==========================================================================
Detects "soft outages" (latency spikes even when HTTP returns 200 OK) and
computes P50 / P95 / P99 latencies and SLA uptime percentages.
"""
from __future__ import annotations

import math
from typing import List, Optional, Tuple


def detect_latency_anomaly(
    recent_latencies_ms: List[float],
    current_ms: float,
    min_samples: int = 8,
    z_threshold: float = 3.0,
    min_spike_ms: float = 180.0,
) -> Tuple[bool, Optional[float]]:
    """
    Sliding-window z-score detector over prior healthy checks.
    Returns (is_anomaly, z_score).
    """
    if len(recent_latencies_ms) < min_samples or current_ms < min_spike_ms:
        return False, None
    mean = sum(recent_latencies_ms) / len(recent_latencies_ms)
    var = sum((x - mean) ** 2 for x in recent_latencies_ms) / len(recent_latencies_ms)
    std = max(15.0, math.sqrt(var))
    z = round((current_ms - mean) / std, 2)
    return (z >= z_threshold and current_ms > mean * 1.8), z


def percentile(values: List[float], pct: float) -> Optional[float]:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(s[int(k)], 1)
    return round(s[f] + (s[c] - s[f]) * (k - f), 1)


def compute_sla_stats(checks: List[Tuple[bool, float]]) -> dict:
    """checks: list of (ok, total_ms)."""
    total = len(checks)
    if total == 0:
        return {"total": 0, "uptime_pct": 100.0, "p50_ms": None, "p95_ms": None, "p99_ms": None, "avg_ms": None}
    ok_count = sum(1 for ok, _ in checks if ok)
    lats = [ms for ok, ms in checks if ok and ms >= 0]
    return {
        "total": total,
        "uptime_pct": round((ok_count / total) * 100.0, 2),
        "p50_ms": percentile(lats, 50),
        "p95_ms": percentile(lats, 95),
        "p99_ms": percentile(lats, 99),
        "avg_ms": round(sum(lats) / len(lats), 1) if lats else None,
    }
