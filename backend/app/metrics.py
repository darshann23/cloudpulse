"""
Prometheus Metrics Registry (Self-Observability)
================================================
Exposes CloudPulse's own runtime health via GET /metrics for Prometheus/Grafana.
"""
from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram, generate_latest

CHECKS_TOTAL = Counter(
    "cloudpulse_checks_total",
    "Total monitor probe checks executed",
    ["region", "outcome"],
)
CHECK_LATENCY_MS = Histogram(
    "cloudpulse_check_latency_ms",
    "Probe target latency in milliseconds",
    ["region"],
    buckets=(25, 50, 100, 200, 400, 800, 1500, 3000, 5000, 10000),
)
INCIDENTS_OPEN = Gauge(
    "cloudpulse_incidents_open",
    "Currently open incidents",
)
LOGS_INGESTED_TOTAL = Counter(
    "cloudpulse_logs_ingested_total",
    "Structured logs ingested via API",
    ["level"],
)
RATE_LIMITED_TOTAL = Counter(
    "cloudpulse_rate_limited_total",
    "Requests rejected by Token-Bucket rate limiter",
)
SCHEDULER_QUEUE_DEPTH = Gauge(
    "cloudpulse_scheduler_queue_depth",
    "Number of monitor checks queued in scheduler",
)


def render_metrics() -> bytes:
    return generate_latest()
