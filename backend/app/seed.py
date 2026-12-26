"""
Idempotent India-focused demo seed data for CloudPulse (`ap-south-1` Mumbai).
Creates a ready-to-explore workspace on first startup so viva/recruiter demos
work instantly.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import AlertChannel, ApiKey, CheckResult, LogEntry, Membership, Monitor, Organization, User
from .security import hash_password, sha256_hex

DEMO_EMAIL = "admin@cloudpulse.in"
DEMO_PASSWORD = "CloudPulse@2026"
DEMO_ORG_SLUG = "india-fintech"
DEMO_API_KEY = "cp_live_demo_india_ap_south_1_key"


def seed_demo_data(db: Session) -> None:
    existing_org = db.scalar(select(Organization).where(Organization.slug == DEMO_ORG_SLUG))
    if existing_org:
        return

    org = Organization(name="Bharat Cloud Fintech (Demo)", slug=DEMO_ORG_SLUG, region="ap-south-1")
    db.add(org)
    db.flush()

    user = User(
        email=DEMO_EMAIL,
        full_name="CloudPulse Admin (India)",
        password_hash=hash_password(DEMO_PASSWORD),
    )
    db.add(user)
    db.flush()

    db.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
    db.add(AlertChannel(org_id=org.id, name="Dashboard Live Feed", kind="in_app", is_active=True))
    db.add(
        ApiKey(
            org_id=org.id,
            name="Default Demo Log Ingest Key",
            prefix=DEMO_API_KEY[:14],
            key_hash=sha256_hex(DEMO_API_KEY),
            is_active=True,
        )
    )

    now = datetime.now(timezone.utc)
    demo_monitors = [
        ("UPI Payment Gateway API", "http://127.0.0.1:8090/upi/health", "upi-payments", 10, 2, "ap-south-1"),
        ("ONDC Order Routing API", "http://127.0.0.1:8090/ondc/health", "ondc-orders", 12, 2, "ap-south-1"),
        ("Shipment Tracking Service", "http://127.0.0.1:8090/tracking/health", "logistics", 15, 2, "ap-south-2"),
    ]
    rng = random.Random(42)
    for name, url, tag, interval, thresh, region in demo_monitors:
        m = Monitor(
            org_id=org.id,
            name=name,
            url=url,
            service_tag=tag,
            interval_sec=interval,
            timeout_sec=4,
            expected_status=200,
            keyword="ok",
            failure_threshold=thresh,
            region=region,
            is_active=True,
            status="UP",
            last_status_code=200,
            last_latency_ms=42.0,
            last_checked_at=now - timedelta(seconds=10),
            next_check_at=now + timedelta(seconds=3),
        )
        db.add(m)
        db.flush()

        # Seed 20 healthy baseline points so P50/P95/P99 & z-score anomaly detector work right away
        base_lat = 38.0 if "upi" in tag else (52.0 if "ondc" in tag else 66.0)
        for i in range(20, 0, -1):
            ts = now - timedelta(seconds=i * interval)
            lat = round(max(12.0, rng.gauss(base_lat, 8.0)), 1)
            db.add(
                CheckResult(
                    monitor_id=m.id,
                    org_id=org.id,
                    ok=True,
                    status_code=200,
                    dns_ms=round(rng.uniform(2.0, 9.0), 1),
                    tls_ms=None,
                    total_ms=lat,
                    region=region,
                    checked_at=ts,
                )
            )

    db.add_all([
        LogEntry(
            org_id=org.id,
            service="upi-payments",
            level="INFO",
            message="CloudPulse India workspace initialized in region ap-south-1 (Mumbai).",
            region="ap-south-1",
            timestamp=now - timedelta(minutes=2),
        ),
        LogEntry(
            org_id=org.id,
            service="ondc-orders",
            level="INFO",
            message="Baseline latency telemetry active (20 samples seeded for z-score anomaly detection).",
            region="ap-south-1",
            timestamp=now - timedelta(minutes=1),
        ),
    ])
    db.commit()
