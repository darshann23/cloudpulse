"""
Queue, Rate Limiter & Pub/Sub Broker (Redis or In-Memory Min-Heap Fallback)
==========================================================================
Clean Ports & Adapters abstraction:
  - In Cloud / Docker Compose: connects to Redis 7 via `REDIS_URL`.
  - Locally (zero external services): falls back seamlessly to a thread-safe
    in-memory Token-Bucket Rate Limiter, Min-Heap Priority Queue, and Pub/Sub hub.
"""
from __future__ import annotations

import asyncio
import heapq
import json
import threading
import time
from typing import Any, Dict, List, Set, Tuple

from .config import settings

try:
    import redis  # type: ignore
except Exception:
    redis = None


class TokenBucketRateLimiter:
    """Thread-safe Token-Bucket rate limiter (per org / API key)."""

    def __init__(self, rate_per_min: int = 120) -> None:
        self.capacity = float(max(10, rate_per_min))
        self.refill_per_sec = self.capacity / 60.0
        self._buckets: Dict[str, Tuple[float, float]] = {}  # key -> (tokens, last_ts)
        self._lock = threading.Lock()

    def allow(self, key: str, cost: float = 1.0) -> Tuple[bool, float]:
        now = time.monotonic()
        with self._lock:
            tokens, last_ts = self._buckets.get(key, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last_ts) * self.refill_per_sec)
            if tokens >= cost:
                tokens -= cost
                self._buckets[key] = (tokens, now)
                return True, 0.0
            retry_after = (cost - tokens) / max(self.refill_per_sec, 1e-6)
            self._buckets[key] = (tokens, now)
            return False, round(retry_after, 2)


class PrioritySchedulerQueue:
    """Min-Heap priority queue ordered by next_run_epoch (O(log n) push/pop)."""

    def __init__(self) -> None:
        self._heap: List[Tuple[float, int]] = []
        self._scheduled: Set[int] = set()
        self._lock = threading.Lock()

    def push(self, monitor_id: int, run_at_ts: float) -> None:
        with self._lock:
            if monitor_id in self._scheduled:
                return
            heapq.heappush(self._heap, (run_at_ts, monitor_id))
            self._scheduled.add(monitor_id)

    def pop_due(self, now_ts: float, limit: int = 20) -> List[int]:
        due: List[int] = []
        with self._lock:
            while self._heap and len(due) < limit and self._heap[0][0] <= now_ts:
                _, mid = heapq.heappop(self._heap)
                self._scheduled.discard(mid)
                due.append(mid)
        return due

    def size(self) -> int:
        with self._lock:
            return len(self._heap)


class RealtimeHub:
    """Async WebSocket pub/sub hub partitioned by org_id (multi-tenant isolation)."""

    def __init__(self) -> None:
        self._subscribers: Dict[int, Set[asyncio.Queue]] = {}
        self._public_subscribers: Dict[str, Set[asyncio.Queue]] = {}

    def subscribe_org(self, org_id: int) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=100)
        self._subscribers.setdefault(org_id, set()).add(q)
        return q

    def unsubscribe_org(self, org_id: int, q: asyncio.Queue) -> None:
        subs = self._subscribers.get(org_id)
        if subs:
            subs.discard(q)

    def publish_org(self, org_id: int, event: Dict[str, Any]) -> None:
        msg = json.dumps(event, default=str)
        for q in list(self._subscribers.get(org_id, ())):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                pass


class Broker:
    def __init__(self) -> None:
        self.mode = "in-memory"
        self.redis_client = None
        if settings.redis_url and redis is not None:
            try:
                client = redis.Redis.from_url(settings.redis_url, decode_responses=True, socket_connect_timeout=2)
                client.ping()
                self.redis_client = client
                self.mode = "redis"
            except Exception:
                self.redis_client = None
                self.mode = "in-memory (redis unreachable fallback)"

        self.rate_limiter = TokenBucketRateLimiter(settings.log_rate_limit_per_min)
        self.scheduler_queue = PrioritySchedulerQueue()
        self.hub = RealtimeHub()

    def allow_rate(self, key: str, cost: float = 1.0) -> Tuple[bool, float]:
        if self.redis_client is not None:
            # Simple fixed-window Redis counter fallback for multi-replica rate limiting
            try:
                bucket = f"rl:{key}:{int(time.time() // 60)}"
                val = self.redis_client.incrby(bucket, int(max(1, cost)))
                if val == int(max(1, cost)):
                    self.redis_client.expire(bucket, 70)
                if val > settings.log_rate_limit_per_min:
                    return False, float(60 - int(time.time() % 60))
                return True, 0.0
            except Exception:
                pass
        return self.rate_limiter.allow(key, cost=cost)


broker = Broker()
