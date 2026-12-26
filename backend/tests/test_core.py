"""Automated pytest suite verifying CloudPulse security, algorithms & APIs."""
from __future__ import annotations

import os
import tempfile

# Use isolated temp SQLite DB before importing app modules
_tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_tmp.close()
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp.name.replace(os.sep, '/')}"
os.environ["SCHEDULER_ENABLED"] = "false"

import pytest
from fastapi.testclient import TestClient

from app.anomaly import compute_sla_stats, detect_latency_anomaly
from app.broker import PrioritySchedulerQueue, TokenBucketRateLimiter
from app.main import app
from app.security import SSRFError, hash_password, validate_probe_url, verify_password
from app.seed import DEMO_API_KEY, DEMO_EMAIL, DEMO_PASSWORD


def test_password_hashing():
    h = hash_password("StrongPass@2026")
    assert verify_password("StrongPass@2026", h) is True
    assert verify_password("wrong", h) is False


@pytest.mark.parametrize("bad_url", [
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.15/internal",
    "http://192.168.1.1/admin",
    "http://localhost:5432/",
    "http://metadata.google.internal/computeMetadata/v1/",
    "file:///etc/passwd",
])
def test_ssrf_blocks_dangerous_targets(bad_url):
    with pytest.raises(SSRFError):
        validate_probe_url(bad_url, resolve_dns=False)


def test_token_bucket_rate_limiter():
    rl = TokenBucketRateLimiter(rate_per_min=10)
    ok_count = sum(1 for _ in range(15) if rl.allow("org-1")[0])
    assert ok_count == 10


def test_priority_scheduler_queue():
    q = PrioritySchedulerQueue()
    q.push(1, 200.0)
    q.push(2, 100.0)
    q.push(3, 150.0)
    assert q.pop_due(160.0) == [2, 3]
    assert q.pop_due(250.0) == [1]


def test_anomaly_detection_and_sla():
    baseline = [40, 42, 38, 41, 44, 39, 40, 43, 41, 39]
    is_anom, z = detect_latency_anomaly(baseline, 480.0)
    assert is_anom is True and z is not None and z > 3.0
    is_norm, _ = detect_latency_anomaly(baseline, 45.0)
    assert is_norm is False
    sla = compute_sla_stats([(True, 40), (True, 50), (True, 90), (False, 5000)])
    assert sla["uptime_pct"] == 75.0 and sla["p50_ms"] == 50.0


def test_full_api_auth_ssrf_logs_and_status_page():
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 200
        assert b"cloudpulse_checks_total" in client.get("/metrics").content

        # Login with seeded India demo account
        login = client.post("/api/v1/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
        assert login.status_code == 200
        data = login.json()
        headers = {"Authorization": f"Bearer {data['access_token']}"}

        # SSRF blocked via API
        bad = client.post("/api/v1/monitors", headers=headers, json={
            "name": "Evil SSRF", "url": "http://169.254.169.254/latest/meta-data/"
        })
        assert bad.status_code == 400 and "SSRF" in bad.json()["detail"]

        # Log ingestion via API Key
        ing = client.post("/api/v1/logs", headers={"X-API-Key": DEMO_API_KEY}, json={
            "logs": [{"service": "upi-payments", "level": "INFO", "message": "UPI test txn ok"}]
        })
        assert ing.status_code == 202 and ing.json()["accepted"] == 1

        # Overview + Public Status Page
        ov = client.get("/api/v1/overview", headers=headers)
        assert ov.status_code == 200 and ov.json()["total_monitors"] == 3
        pub = client.get("/api/v1/status/india-fintech")
        assert pub.status_code == 200 and len(pub.json()["services"]) == 3
