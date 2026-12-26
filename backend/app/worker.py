"""
Background Priority-Queue Scheduler & Stateless Async Probe Worker
==================================================================
Supports exponential backoff with jitter on failing targets and clean
graceful shutdown on SIGTERM / app stop.
"""
from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from .broker import broker
from .config import settings
from .database import SessionLocal
from .incidents import record_probe_outcome
from .metrics import SCHEDULER_QUEUE_DEPTH
from .models import Monitor
from .probe import execute_probe

logger = logging.getLogger("cloudpulse.worker")


async def run_single_monitor(monitor_id: int) -> None:
    db = SessionLocal()
    try:
        monitor = db.scalar(select(Monitor).where(Monitor.id == monitor_id, Monitor.is_active == True))  # noqa: E712
        if not monitor:
            return
        url = monitor.url
        method = monitor.method
        timeout_sec = monitor.timeout_sec
        expected_status = monitor.expected_status
        keyword = monitor.keyword
        interval_sec = monitor.interval_sec
        fails = monitor.consecutive_failures
    finally:
        db.close()

    probe = await execute_probe(
        url=url,
        method=method,
        timeout_sec=timeout_sec,
        expected_status=expected_status,
        keyword=keyword,
    )

    db = SessionLocal()
    try:
        monitor = db.scalar(select(Monitor).where(Monitor.id == monitor_id))
        if not monitor:
            return
        record_probe_outcome(db, monitor, probe)

        # Schedule next check (mild exponential backoff + jitter on repeated failures, capped at 3x interval)
        if probe["ok"]:
            delay = float(interval_sec)
        else:
            backoff = min(interval_sec * 2.5, interval_sec * (1.25 ** min(fails, 4)))
            delay = backoff + random.uniform(0.0, 2.0)
        monitor.next_check_at = datetime.now(timezone.utc) + timedelta(seconds=delay)
        db.commit()
    except Exception as exc:
        logger.exception("Failed persisting probe for monitor %s: %s", monitor_id, exc)
        db.rollback()
    finally:
        db.close()


async def scheduler_loop(stop_event: asyncio.Event) -> None:
    logger.info("CloudPulse scheduler started (tick=%.1fs, broker=%s)", settings.scheduler_tick_sec, broker.mode)
    while not stop_event.is_set():
        try:
            now = datetime.now(timezone.utc)
            db = SessionLocal()
            try:
                due_ids = list(
                    db.scalars(
                        select(Monitor.id).where(Monitor.is_active == True, Monitor.next_check_at <= now).limit(30)  # noqa: E712
                    ).all()
                )
            finally:
                db.close()

            for mid in due_ids:
                broker.scheduler_queue.push(mid, now.timestamp())

            SCHEDULER_QUEUE_DEPTH.set(broker.scheduler_queue.size())
            batch = broker.scheduler_queue.pop_due(now.timestamp(), limit=10)
            if batch:
                await asyncio.gather(*(run_single_monitor(mid) for mid in batch), return_exceptions=True)
        except Exception as exc:
            logger.exception("Scheduler loop error: %s", exc)

        try:
            await asyncio.wait_for(stop_event.wait(), timeout=settings.scheduler_tick_sec)
        except asyncio.TimeoutError:
            continue
    logger.info("CloudPulse scheduler stopped gracefully.")
