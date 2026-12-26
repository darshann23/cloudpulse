"""
CloudPulse — FastAPI Main Application (REST + WebSockets + Prometheus)
======================================================================
Built from scratch for India Cloud/SRE engineering portfolios (ap-south-1).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect, status
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import desc, func, select, text
from sqlalchemy.orm import Session

from .anomaly import compute_sla_stats
from .broker import broker
from .config import settings
from .database import Base, SessionLocal, engine, get_db
from .incidents import record_probe_outcome
from .metrics import LOGS_INGESTED_TOTAL, RATE_LIMITED_TOTAL, render_metrics
from .models import (
    AlertChannel,
    ApiKey,
    CheckResult,
    Incident,
    LogEntry,
    Membership,
    Monitor,
    Organization,
    RefreshToken,
    User,
)
from .probe import execute_probe
from .schemas import (
    AlertChannelCreate,
    ApiKeyCreate,
    IncidentUpdate,
    LoginRequest,
    LogIngestBatch,
    MonitorCreate,
    MonitorUpdate,
    RefreshRequest,
    RegisterRequest,
)
from .security import (
    SSRFError,
    create_access_token,
    decode_access_token,
    generate_api_key,
    generate_refresh_token,
    hash_password,
    sha256_hex,
    validate_probe_url,
    verify_password,
)
from .seed import seed_demo_data
from .worker import scheduler_loop

logging.basicConfig(level=logging.INFO, format='{"ts":"%(asctime)s","level":"%(levelname)s","logger":"%(name)s","msg":"%(message)s"}')
logger = logging.getLogger("cloudpulse.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_demo_data(db)
    finally:
        db.close()

    stop_event = asyncio.Event()
    task = None
    if settings.scheduler_enabled:
        task = asyncio.create_task(scheduler_loop(stop_event))
    try:
        yield
    finally:
        stop_event.set()
        if task:
            try:
                await asyncio.wait_for(task, timeout=5.0)
            except asyncio.TimeoutError:
                task.cancel()


app = FastAPI(
    title="CloudPulse API — India Cloud-Native Edition",
    version="1.0.0",
    description="Distributed uptime monitoring, log ingestion, anomaly detection & incident intelligence platform.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(settings.cors_origins),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------------------------------------------------------------------------
# Auth & RBAC Dependencies
# ---------------------------------------------------------------------------
def get_current_ctx(authorization: Optional[str] = Header(default=None), db: Session = Depends(get_db)) -> dict:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing Bearer access token.")
    token = authorization.split(" ", 1)[1].strip()
    payload = decode_access_token(token)
    if not payload:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired access token.")
    user = db.scalar(select(User).where(User.id == int(payload["sub"])))
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found.")
    return {
        "user": user,
        "org_id": int(payload["org_id"]),
        "role": payload["role"],
        "email": payload["email"],
    }


def require_roles(*allowed_roles: str):
    def _dep(ctx: dict = Depends(get_current_ctx)) -> dict:
        if ctx["role"] not in allowed_roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"Role '{ctx['role']}' lacks permission.")
        return ctx
    return _dep


def _slugify(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:60] or "org"


def _serialize_monitor(m: Monitor) -> dict:
    return {
        "id": m.id,
        "org_id": m.org_id,
        "name": m.name,
        "url": m.url,
        "service_tag": m.service_tag,
        "method": m.method,
        "interval_sec": m.interval_sec,
        "timeout_sec": m.timeout_sec,
        "expected_status": m.expected_status,
        "keyword": m.keyword,
        "failure_threshold": m.failure_threshold,
        "region": m.region,
        "is_active": m.is_active,
        "status": m.status,
        "consecutive_failures": m.consecutive_failures,
        "last_latency_ms": m.last_latency_ms,
        "last_status_code": m.last_status_code,
        "ssl_days_remaining": m.ssl_days_remaining,
        "last_checked_at": m.last_checked_at.isoformat() if m.last_checked_at else None,
    }


# ---------------------------------------------------------------------------
# Health, Readiness & Prometheus Self-Observability
# ---------------------------------------------------------------------------
@app.get("/healthz")
def healthz():
    return {"status": "ok", "service": "cloudpulse-api", "region": settings.cloud_region, "timezone": settings.timezone}


@app.get("/readyz")
def readyz(db: Session = Depends(get_db)):
    try:
        db.execute(text("SELECT 1"))
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"Database unreachable: {exc}")
    return {"status": "ready", "database": "ok", "broker_mode": broker.mode, "region": settings.cloud_region}


@app.get("/metrics")
def metrics():
    return Response(content=render_metrics(), media_type="text/plain; version=0.0.4")


# ---------------------------------------------------------------------------
# Auth Endpoints (JWT + Rotating Refresh Tokens + Multi-Tenant Org)
# ---------------------------------------------------------------------------
@app.post("/api/v1/auth/register", status_code=201)
def register(body: RegisterRequest, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(status_code=409, detail="Email is already registered.")

    base_slug = _slugify(body.org_name)
    slug = base_slug
    idx = 2
    while db.scalar(select(Organization).where(Organization.slug == slug)):
        slug = f"{base_slug}-{idx}"
        idx += 1

    org = Organization(name=body.org_name.strip(), slug=slug, region=body.region)
    user = User(email=email, full_name=body.full_name.strip(), password_hash=hash_password(body.password))
    db.add_all([org, user])
    db.flush()
    db.add(Membership(org_id=org.id, user_id=user.id, role="owner"))
    db.add(AlertChannel(org_id=org.id, name="Dashboard Live Feed", kind="in_app", is_active=True))

    raw_refresh, refresh_hash = generate_refresh_token()
    db.add(RefreshToken(user_id=user.id, token_hash=refresh_hash, expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)))
    db.commit()

    access = create_access_token(user.id, org.id, "owner", user.email)
    return {
        "access_token": access,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name, "role": "owner"},
        "org": {"id": org.id, "name": org.name, "slug": org.slug, "region": org.region},
    }


@app.post("/api/v1/auth/login")
def login(body: LoginRequest, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    user = db.scalar(select(User).where(User.email == email))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    mem = db.scalar(select(Membership).where(Membership.user_id == user.id))
    if not mem:
        raise HTTPException(status_code=403, detail="User has no organization membership.")
    org = db.scalar(select(Organization).where(Organization.id == mem.org_id))

    raw_refresh, refresh_hash = generate_refresh_token()
    db.add(RefreshToken(user_id=user.id, token_hash=refresh_hash, expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)))
    db.commit()

    access = create_access_token(user.id, mem.org_id, mem.role, user.email)
    return {
        "access_token": access,
        "refresh_token": raw_refresh,
        "token_type": "bearer",
        "user": {"id": user.id, "email": user.email, "full_name": user.full_name, "role": mem.role},
        "org": {"id": org.id, "name": org.name, "slug": org.slug, "region": org.region},
    }


@app.post("/api/v1/auth/refresh")
def refresh_token(body: RefreshRequest, db: Session = Depends(get_db)):
    th = sha256_hex(body.refresh_token.strip())
    rec = db.scalar(select(RefreshToken).where(RefreshToken.token_hash == th, RefreshToken.revoked == False))  # noqa: E712
    if not rec:
        raise HTTPException(status_code=401, detail="Invalid or revoked refresh token.")
    exp = rec.expires_at if rec.expires_at.tzinfo else rec.expires_at.replace(tzinfo=timezone.utc)
    if exp < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Refresh token expired.")
    user = db.scalar(select(User).where(User.id == rec.user_id))
    mem = db.scalar(select(Membership).where(Membership.user_id == user.id))
    # Rotate token (revoke old, issue new)
    rec.revoked = True
    new_raw, new_hash = generate_refresh_token()
    db.add(RefreshToken(user_id=user.id, token_hash=new_hash, expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_days)))
    db.commit()
    return {
        "access_token": create_access_token(user.id, mem.org_id, mem.role, user.email),
        "refresh_token": new_raw,
        "token_type": "bearer",
    }


@app.get("/api/v1/auth/me")
def me(ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    org = db.scalar(select(Organization).where(Organization.id == ctx["org_id"]))
    return {
        "user": {"id": ctx["user"].id, "email": ctx["user"].email, "full_name": ctx["user"].full_name, "role": ctx["role"]},
        "org": {"id": org.id, "name": org.name, "slug": org.slug, "region": org.region},
        "broker_mode": broker.mode,
    }


# ---------------------------------------------------------------------------
# Overview KPIs
# ---------------------------------------------------------------------------
@app.get("/api/v1/overview")
def overview(ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    org_id = ctx["org_id"]
    monitors = list(db.scalars(select(Monitor).where(Monitor.org_id == org_id)).all())
    open_incidents = db.scalar(select(func.count(Incident.id)).where(Incident.org_id == org_id, Incident.state == "OPEN")) or 0
    resolved_mttr = list(
        db.scalars(select(Incident.mttr_sec).where(Incident.org_id == org_id, Incident.state == "RESOLVED", Incident.mttr_sec != None)).all()  # noqa: E711
    )
    recent_checks = list(
        db.execute(
            select(CheckResult.ok, CheckResult.total_ms)
            .where(CheckResult.org_id == org_id)
            .order_by(desc(CheckResult.checked_at))
            .limit(200)
        ).all()
    )
    sla = compute_sla_stats([(bool(r[0]), float(r[1])) for r in recent_checks])
    avg_mttr = round(sum(resolved_mttr) / len(resolved_mttr), 1) if resolved_mttr else None
    anomalies_count = db.scalar(select(func.count(CheckResult.id)).where(CheckResult.org_id == org_id, CheckResult.is_anomaly == True)) or 0  # noqa: E712

    return {
        "total_monitors": len(monitors),
        "up_count": sum(1 for m in monitors if m.status == "UP"),
        "degraded_count": sum(1 for m in monitors if m.status == "DEGRADED"),
        "down_count": sum(1 for m in monitors if m.status == "DOWN"),
        "open_incidents": int(open_incidents),
        "anomalies_detected": int(anomalies_count),
        "avg_mttr_sec": avg_mttr,
        "sla": sla,
        "broker_mode": broker.mode,
        "region": settings.cloud_region,
        "timezone": settings.timezone,
    }


# ---------------------------------------------------------------------------
# Monitors CRUD + SSRF Validation + Manual Probe
# ---------------------------------------------------------------------------
@app.get("/api/v1/monitors")
def list_monitors(ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(Monitor).where(Monitor.org_id == ctx["org_id"]).order_by(Monitor.id)).all()
    return {"monitors": [_serialize_monitor(m) for m in rows]}


@app.post("/api/v1/monitors", status_code=201)
def create_monitor(body: MonitorCreate, ctx: dict = Depends(require_roles("owner", "admin", "member")), db: Session = Depends(get_db)):
    try:
        safe_url = validate_probe_url(body.url, resolve_dns=True)
    except SSRFError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    m = Monitor(
        org_id=ctx["org_id"],
        name=body.name.strip(),
        url=safe_url,
        service_tag=body.service_tag.strip(),
        method=body.method,
        interval_sec=body.interval_sec,
        timeout_sec=body.timeout_sec,
        expected_status=body.expected_status,
        keyword=body.keyword.strip() if body.keyword else None,
        failure_threshold=body.failure_threshold,
        region=body.region,
        next_check_at=datetime.now(timezone.utc),
    )
    db.add(m)
    db.commit()
    db.refresh(m)
    return _serialize_monitor(m)


@app.patch("/api/v1/monitors/{monitor_id}")
def update_monitor(monitor_id: int, body: MonitorUpdate, ctx: dict = Depends(require_roles("owner", "admin", "member")), db: Session = Depends(get_db)):
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.org_id == ctx["org_id"]))
    if not m:
        raise HTTPException(status_code=404, detail="Monitor not found.")
    if body.name is not None:
        m.name = body.name.strip()
    if body.interval_sec is not None:
        m.interval_sec = body.interval_sec
    if body.is_active is not None:
        m.is_active = body.is_active
    if body.failure_threshold is not None:
        m.failure_threshold = body.failure_threshold
    db.commit()
    db.refresh(m)
    return _serialize_monitor(m)


@app.delete("/api/v1/monitors/{monitor_id}")
def delete_monitor(monitor_id: int, ctx: dict = Depends(require_roles("owner", "admin")), db: Session = Depends(get_db)):
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.org_id == ctx["org_id"]))
    if not m:
        raise HTTPException(status_code=404, detail="Monitor not found.")
    db.delete(m)
    db.commit()
    return {"deleted": True, "id": monitor_id}


@app.post("/api/v1/monitors/{monitor_id}/check")
async def trigger_manual_check(monitor_id: int, ctx: dict = Depends(require_roles("owner", "admin", "member")), db: Session = Depends(get_db)):
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.org_id == ctx["org_id"]))
    if not m:
        raise HTTPException(status_code=404, detail="Monitor not found.")
    probe = await execute_probe(m.url, m.method, m.timeout_sec, m.expected_status, m.keyword)
    evt = record_probe_outcome(db, m, probe)
    return {"probe": probe, "event": evt, "monitor": _serialize_monitor(m)}


@app.get("/api/v1/monitors/{monitor_id}/checks")
def monitor_checks(monitor_id: int, limit: int = Query(default=40, ge=5, le=200), ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    m = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.org_id == ctx["org_id"]))
    if not m:
        raise HTTPException(status_code=404, detail="Monitor not found.")
    rows = list(
        db.scalars(
            select(CheckResult).where(CheckResult.monitor_id == monitor_id).order_by(desc(CheckResult.checked_at)).limit(limit)
        ).all()
    )
    rows.reverse()
    sla = compute_sla_stats([(r.ok, r.total_ms) for r in rows])
    return {
        "monitor": _serialize_monitor(m),
        "sla": sla,
        "checks": [
            {
                "id": r.id,
                "ok": r.ok,
                "status_code": r.status_code,
                "dns_ms": r.dns_ms,
                "tls_ms": r.tls_ms,
                "total_ms": r.total_ms,
                "ssl_days_remaining": r.ssl_days_remaining,
                "is_anomaly": r.is_anomaly,
                "anomaly_zscore": r.anomaly_zscore,
                "error_message": r.error_message,
                "checked_at": r.checked_at.isoformat(),
            }
            for r in rows
        ],
    }


# ---------------------------------------------------------------------------
# Incidents & Post-Mortems
# ---------------------------------------------------------------------------
@app.get("/api/v1/incidents")
def list_incidents(state: Optional[str] = Query(default=None), ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    stmt = select(Incident).where(Incident.org_id == ctx["org_id"])
    if state in ("OPEN", "RESOLVED"):
        stmt = stmt.where(Incident.state == state)
    rows = db.scalars(stmt.order_by(desc(Incident.started_at)).limit(100)).all()
    return {
        "incidents": [
            {
                "id": i.id,
                "monitor_id": i.monitor_id,
                "state": i.state,
                "severity": i.severity,
                "title": i.title,
                "cause": i.cause,
                "post_mortem": i.post_mortem,
                "started_at": i.started_at.isoformat(),
                "resolved_at": i.resolved_at.isoformat() if i.resolved_at else None,
                "mttr_sec": i.mttr_sec,
            }
            for i in rows
        ]
    }


@app.patch("/api/v1/incidents/{incident_id}")
def update_incident(incident_id: int, body: IncidentUpdate, ctx: dict = Depends(require_roles("owner", "admin", "member")), db: Session = Depends(get_db)):
    inc = db.scalar(select(Incident).where(Incident.id == incident_id, Incident.org_id == ctx["org_id"]))
    if not inc:
        raise HTTPException(status_code=404, detail="Incident not found.")
    if body.post_mortem is not None:
        inc.post_mortem = body.post_mortem.strip()
    if body.state == "RESOLVED" and inc.state == "OPEN":
        now = datetime.now(timezone.utc)
        started = inc.started_at if inc.started_at.tzinfo else inc.started_at.replace(tzinfo=timezone.utc)
        inc.state = "RESOLVED"
        inc.resolved_at = now
        inc.mttr_sec = round(max(0.0, (now - started).total_seconds()), 1)
    db.commit()
    return {"id": inc.id, "state": inc.state, "post_mortem": inc.post_mortem, "mttr_sec": inc.mttr_sec}


# ---------------------------------------------------------------------------
# API Keys & Alert Channels
# ---------------------------------------------------------------------------
@app.get("/api/v1/api-keys")
def list_api_keys(ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(ApiKey).where(ApiKey.org_id == ctx["org_id"]).order_by(desc(ApiKey.created_at))).all()
    return {
        "api_keys": [
            {
                "id": k.id,
                "name": k.name,
                "prefix": k.prefix,
                "is_active": k.is_active,
                "last_used_at": k.last_used_at.isoformat() if k.last_used_at else None,
                "created_at": k.created_at.isoformat(),
            }
            for k in rows
        ]
    }


@app.post("/api/v1/api-keys", status_code=201)
def create_api_key(body: ApiKeyCreate, ctx: dict = Depends(require_roles("owner", "admin")), db: Session = Depends(get_db)):
    raw, prefix, key_hash = generate_api_key()
    rec = ApiKey(org_id=ctx["org_id"], name=body.name.strip(), prefix=prefix, key_hash=key_hash)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return {"id": rec.id, "name": rec.name, "prefix": prefix, "raw_key": raw, "note": "Copy this key now — it is stored hashed and will not be shown again."}


@app.get("/api/v1/alert-channels")
def list_alert_channels(ctx: dict = Depends(get_current_ctx), db: Session = Depends(get_db)):
    rows = db.scalars(select(AlertChannel).where(AlertChannel.org_id == ctx["org_id"])).all()
    return {"channels": [{"id": c.id, "name": c.name, "kind": c.kind, "target_url": c.target_url, "is_active": c.is_active} for c in rows]}


@app.post("/api/v1/alert-channels", status_code=201)
def create_alert_channel(body: AlertChannelCreate, ctx: dict = Depends(require_roles("owner", "admin")), db: Session = Depends(get_db)):
    if body.kind == "webhook":
        if not body.target_url:
            raise HTTPException(status_code=400, detail="Webhook channel requires target_url.")
        try:
            validate_probe_url(body.target_url, resolve_dns=True)
        except SSRFError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    ch = AlertChannel(org_id=ctx["org_id"], name=body.name.strip(), kind=body.kind, target_url=body.target_url)
    db.add(ch)
    db.commit()
    db.refresh(ch)
    return {"id": ch.id, "name": ch.name, "kind": ch.kind, "target_url": ch.target_url}


# ---------------------------------------------------------------------------
# Log Ingestion (API-Key Auth + Token-Bucket Rate Limiter) & Explorer
# ---------------------------------------------------------------------------
@app.post("/api/v1/logs", status_code=202)
def ingest_logs(body: LogIngestBatch, x_api_key: Optional[str] = Header(default=None), db: Session = Depends(get_db)):
    if not x_api_key:
        raise HTTPException(status_code=401, detail="Missing X-API-Key header.")
    key_rec = db.scalar(select(ApiKey).where(ApiKey.key_hash == sha256_hex(x_api_key.strip()), ApiKey.is_active == True))  # noqa: E712
    if not key_rec:
        raise HTTPException(status_code=401, detail="Invalid or revoked API key.")

    allowed, retry_after = broker.allow_rate(f"logs:org:{key_rec.org_id}", cost=float(len(body.logs)))
    if not allowed:
        RATE_LIMITED_TOTAL.inc()
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded ({settings.log_rate_limit_per_min} logs/min). Retry in {retry_after}s.",
            headers={"Retry-After": str(int(retry_after) + 1)},
        )

    now = datetime.now(timezone.utc)
    for item in body.logs:
        db.add(
            LogEntry(
                org_id=key_rec.org_id,
                service=item.service,
                level=item.level,
                message=item.message,
                meta_json=json.dumps(item.meta) if item.meta else None,
                region=settings.cloud_region,
                timestamp=now,
            )
        )
        LOGS_INGESTED_TOTAL.labels(level=item.level).inc()
    key_rec.last_used_at = now
    db.commit()
    return {"accepted": len(body.logs)}


@app.get("/api/v1/logs")
def query_logs(
    level: Optional[str] = Query(default=None),
    service: Optional[str] = Query(default=None),
    q: Optional[str] = Query(default=None),
    limit: int = Query(default=80, ge=10, le=300),
    ctx: dict = Depends(get_current_ctx),
    db: Session = Depends(get_db),
):
    stmt = select(LogEntry).where(LogEntry.org_id == ctx["org_id"])
    if level in ("DEBUG", "INFO", "WARN", "ERROR"):
        stmt = stmt.where(LogEntry.level == level)
    if service:
        stmt = stmt.where(LogEntry.service == service)
    if q:
        stmt = stmt.where(LogEntry.message.ilike(f"%{q}%"))
    rows = db.scalars(stmt.order_by(desc(LogEntry.timestamp)).limit(limit)).all()
    return {
        "logs": [
            {
                "id": r.id,
                "service": r.service,
                "level": r.level,
                "message": r.message,
                "meta": json.loads(r.meta_json) if r.meta_json else None,
                "region": r.region,
                "timestamp": r.timestamp.isoformat(),
            }
            for r in rows
        ]
    }


# ---------------------------------------------------------------------------
# Public Status Page (No Auth — Share on Resume!)
# ---------------------------------------------------------------------------
@app.get("/api/v1/status/{org_slug}")
def public_status_page(org_slug: str, db: Session = Depends(get_db)):
    org = db.scalar(select(Organization).where(Organization.slug == org_slug))
    if not org:
        raise HTTPException(status_code=404, detail="Status page not found.")
    monitors = list(db.scalars(select(Monitor).where(Monitor.org_id == org.id, Monitor.is_active == True).order_by(Monitor.id)).all())  # noqa: E712
    overall = "OPERATIONAL"
    if any(m.status == "DOWN" for m in monitors):
        overall = "MAJOR_OUTAGE"
    elif any(m.status == "DEGRADED" for m in monitors):
        overall = "DEGRADED_PERFORMANCE"

    services = []
    for m in monitors:
        bars = list(
            db.scalars(
                select(CheckResult.ok)
                .where(CheckResult.monitor_id == m.id)
                .order_by(desc(CheckResult.checked_at))
                .limit(30)
            ).all()
        )
        bars.reverse()
        uptime = round(sum(1 for b in bars if b) / len(bars) * 100.0, 2) if bars else 100.0
        services.append({
            "id": m.id,
            "name": m.name,
            "status": m.status,
            "region": m.region,
            "uptime_pct": uptime,
            "last_latency_ms": m.last_latency_ms,
            "history_bars": [bool(b) for b in bars],
        })

    active_inc = db.scalars(
        select(Incident).where(Incident.org_id == org.id, Incident.state == "OPEN").order_by(desc(Incident.started_at))
    ).all()
    return {
        "org_name": org.name,
        "slug": org.slug,
        "region": org.region,
        "overall_status": overall,
        "services": services,
        "active_incidents": [{"id": i.id, "title": i.title, "cause": i.cause, "started_at": i.started_at.isoformat()} for i in active_inc],
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# WebSocket Real-Time Updates (Multi-Tenant Org Isolation)
# ---------------------------------------------------------------------------
@app.websocket("/ws/live")
async def ws_live(websocket: WebSocket, token: Optional[str] = Query(default=None)):
    payload = decode_access_token(token or "")
    if not payload:
        await websocket.close(code=1008)
        return
    org_id = int(payload["org_id"])
    await websocket.accept()
    queue = broker.hub.subscribe_org(org_id)
    try:
        await websocket.send_text(json.dumps({"type": "connected", "org_id": org_id, "broker": broker.mode}))
        while True:
            msg = await queue.get()
            await websocket.send_text(msg)
    except WebSocketDisconnect:
        pass
    finally:
        broker.hub.unsubscribe_org(org_id, queue)
