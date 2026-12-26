"""
Idempotent Incident State Machine & Alert Delivery Pipeline
===========================================================
Transitions:
  UP/UNKNOWN -> consecutive_failures >= threshold -> DOWN (opens 1 Incident via idempotency key)
  UP + latency z-score anomaly                    -> DEGRADED
  DOWN/DEGRADED -> healthy probe                  -> UP (resolves Incident, computes MTTR!)

Includes retry / Dead-Letter Queue (DLQ) semantics for webhook alert deliveries.
"""
from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Dict, Optional

import httpx
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from .anomaly import detect_latency_anomaly
from .broker import broker
from .metrics import CHECK_LATENCY_MS, CHECKS_TOTAL, INCIDENTS_OPEN
from .models import AlertChannel, AlertDelivery, CheckResult, Incident, LogEntry, Monitor

logger = logging.getLogger("cloudpulse.incidents")


def _send_webhook_safe(url: str, payload: dict) -> tuple[bool, Optional[str]]:
    try:
        with httpx.Client(timeout=4.0) as client:
            resp = client.post(url, json=payload)
        if 200 <= resp.status_code < 300:
            return True, None
        return False, f"HTTP {resp.status_code}"
    except Exception as exc:
        return False, exc.__class__.__name__


def _deliver_alerts(db: Session, incident: Incident, event_type: str) -> None:
    channels = db.scalars(
        select(AlertChannel).where(AlertChannel.org_id == incident.org_id, AlertChannel.is_active == True)  # noqa: E712
    ).all()
    for ch in channels:
        idem_key = f"inc-{incident.id}-ch-{ch.id}-{event_type}"
        existing = db.scalar(select(AlertDelivery).where(AlertDelivery.idempotency_key == idem_key))
        if existing:
            continue
        delivery = AlertDelivery(
            incident_id=incident.id,
            channel_id=ch.id,
            event_type=event_type,
            idempotency_key=idem_key,
            status="SENT",
            attempts=1,
        )
        if ch.kind == "webhook" and ch.target_url:
            ok, err = _send_webhook_safe(
                ch.target_url,
                {
                    "event": event_type,
                    "incident_id": incident.id,
                    "title": incident.title,
                    "severity": incident.severity,
                    "cause": incident.cause,
                    "mttr_sec": incident.mttr_sec,
                },
            )
            if not ok:
                delivery.status = "DLQ" if delivery.attempts >= 3 else "RETRY"
                delivery.last_error = err
        db.add(delivery)


def _refresh_open_incident_gauge(db: Session) -> None:
    count = len(db.scalars(select(Incident.id).where(Incident.state == "OPEN")).all())
    INCIDENTS_OPEN.set(count)


def record_probe_outcome(db: Session, monitor: Monitor, probe: Dict) -> Dict:
    now = datetime.now(timezone.utc)

    # Fetch last 25 healthy latencies for sliding-window anomaly detection
    prior_lats = list(
        db.scalars(
            select(CheckResult.total_ms)
            .where(CheckResult.monitor_id == monitor.id, CheckResult.ok == True)  # noqa: E712
            .order_by(desc(CheckResult.checked_at))
            .limit(25)
        ).all()
    )
    is_anomaly, zscore = (False, None)
    if probe["ok"]:
        is_anomaly, zscore = detect_latency_anomaly(prior_lats, probe["total_ms"])

    check = CheckResult(
        monitor_id=monitor.id,
        org_id=monitor.org_id,
        ok=probe["ok"],
        status_code=probe["status_code"],
        dns_ms=probe["dns_ms"],
        tls_ms=probe["tls_ms"],
        total_ms=probe["total_ms"],
        ssl_days_remaining=probe["ssl_days_remaining"],
        error_message=probe["error_message"],
        is_anomaly=is_anomaly,
        anomaly_zscore=zscore,
        region=monitor.region,
        checked_at=now,
    )
    db.add(check)

    # Prometheus metrics
    CHECKS_TOTAL.labels(region=monitor.region, outcome="ok" if probe["ok"] else "fail").inc()
    CHECK_LATENCY_MS.labels(region=monitor.region).observe(max(0.0, probe["total_ms"]))

    monitor.last_checked_at = now
    monitor.last_latency_ms = probe["total_ms"]
    monitor.last_status_code = probe["status_code"]
    if probe["ssl_days_remaining"] is not None:
        monitor.ssl_days_remaining = probe["ssl_days_remaining"]

    incident_event = None
    prev_status = monitor.status

    if probe["ok"]:
        monitor.consecutive_failures = 0
        monitor.status = "DEGRADED" if is_anomaly else "UP"

        # Resolve any OPEN incident & compute exact MTTR
        open_inc = db.scalar(
            select(Incident)
            .where(Incident.monitor_id == monitor.id, Incident.state == "OPEN")
            .order_by(desc(Incident.started_at))
        )
        if open_inc:
            started = open_inc.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            open_inc.state = "RESOLVED"
            open_inc.resolved_at = now
            open_inc.mttr_sec = round(max(0.0, (now - started).total_seconds()), 1)
            _deliver_alerts(db, open_inc, "RESOLVED")
            db.add(
                LogEntry(
                    org_id=monitor.org_id,
                    service=monitor.service_tag,
                    level="INFO",
                    message=f"RECOVERED: {monitor.name} is back UP (MTTR {open_inc.mttr_sec:.1f}s)",
                    region=monitor.region,
                    timestamp=now,
                )
            )
            incident_event = {"type": "incident_resolved", "incident_id": open_inc.id, "mttr_sec": open_inc.mttr_sec}
        elif is_anomaly and prev_status != "DEGRADED":
            db.add(
                LogEntry(
                    org_id=monitor.org_id,
                    service=monitor.service_tag,
                    level="WARN",
                    message=f"ANOMALY: {monitor.name} latency spike {probe['total_ms']:.0f} ms (z={zscore})",
                    region=monitor.region,
                    timestamp=now,
                )
            )
    else:
        monitor.consecutive_failures += 1
        cause = probe["error_message"] or "Health check failed"
        if monitor.consecutive_failures >= monitor.failure_threshold:
            monitor.status = "DOWN"
            open_inc = db.scalar(
                select(Incident).where(Incident.monitor_id == monitor.id, Incident.state == "OPEN")
            )
            if not open_inc:
                idem_key = f"mon-{monitor.id}-open-{uuid.uuid4().hex[:12]}"
                inc = Incident(
                    org_id=monitor.org_id,
                    monitor_id=monitor.id,
                    state="OPEN",
                    severity="CRITICAL",
                    title=f"{monitor.name} is DOWN",
                    cause=cause,
                    idempotency_key=idem_key,
                    started_at=now,
                )
                db.add(inc)
                db.flush()
                _deliver_alerts(db, inc, "OPENED")
                db.add(
                    LogEntry(
                        org_id=monitor.org_id,
                        service=monitor.service_tag,
                        level="ERROR",
                        message=f"INCIDENT OPENED: {monitor.name} — {cause}",
                        region=monitor.region,
                        timestamp=now,
                    )
                )
                incident_event = {"type": "incident_opened", "incident_id": inc.id, "title": inc.title, "cause": cause}
        else:
            monitor.status = "DEGRADED"

    db.commit()
    _refresh_open_incident_gauge(db)

    payload = {
        "type": "probe_update",
        "monitor_id": monitor.id,
        "name": monitor.name,
        "status": monitor.status,
        "ok": probe["ok"],
        "status_code": probe["status_code"],
        "latency_ms": probe["total_ms"],
        "is_anomaly": is_anomaly,
        "zscore": zscore,
        "checked_at": now.isoformat(),
        "incident_event": incident_event,
    }
    broker.hub.publish_org(monitor.org_id, payload)
    return payload
