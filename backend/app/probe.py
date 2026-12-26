"""
Async HTTP / DNS / TLS Probe Engine (with SSRF Defense-in-Depth)
================================================================
Measures:
  - DNS resolution time (ms)
  - TLS handshake & X.509 certificate expiry countdown (days)
  - HTTP status code & total round-trip latency (ms)
  - Optional response keyword assertion
"""
from __future__ import annotations

import asyncio
import socket
import ssl
import time
from datetime import datetime, timezone
from typing import Dict, Optional
from urllib.parse import urlparse

import httpx

from .security import SSRFError, validate_probe_url


def _dns_and_tls_sync(host: str, port: int, is_https: bool, timeout: float) -> tuple[Optional[float], Optional[float], Optional[int]]:
    dns_ms: Optional[float] = None
    tls_ms: Optional[float] = None
    ssl_days: Optional[int] = None

    t0 = time.perf_counter()
    socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    dns_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    if is_https:
        ctx = ssl.create_default_context()
        t1 = time.perf_counter()
        with socket.create_connection((host, port), timeout=timeout) as sock:
            with ctx.wrap_socket(sock, server_hostname=host) as ssock:
                tls_ms = round((time.perf_counter() - t1) * 1000.0, 2)
                cert = ssock.getpeercert()
                if cert and cert.get("notAfter"):
                    exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
                    ssl_days = max(0, (exp - datetime.now(timezone.utc)).days)
    return dns_ms, tls_ms, ssl_days


async def execute_probe(
    url: str,
    method: str = "GET",
    timeout_sec: int = 5,
    expected_status: int = 200,
    keyword: Optional[str] = None,
) -> Dict:
    result = {
        "ok": False,
        "status_code": None,
        "dns_ms": None,
        "tls_ms": None,
        "total_ms": 0.0,
        "ssl_days_remaining": None,
        "error_message": None,
    }
    try:
        # Defense-in-depth: re-check SSRF right before every probe execution
        safe_url = validate_probe_url(url, resolve_dns=True)
    except SSRFError as exc:
        result["error_message"] = str(exc)
        return result

    parsed = urlparse(safe_url)
    host = parsed.hostname or ""
    is_https = parsed.scheme == "https"
    port = parsed.port or (443 if is_https else 80)

    # Best-effort DNS & TLS inspection in worker thread
    try:
        dns_ms, tls_ms, ssl_days = await asyncio.to_thread(
            _dns_and_tls_sync, host, port, is_https, float(min(timeout_sec, 4))
        )
        result["dns_ms"] = dns_ms
        result["tls_ms"] = tls_ms
        result["ssl_days_remaining"] = ssl_days
    except Exception:
        # Proceed to HTTP call so exact HTTP/connect error is recorded
        pass

    t_start = time.perf_counter()
    try:
        async with httpx.AsyncClient(timeout=float(timeout_sec), follow_redirects=False) as client:
            resp = await client.request(
                method.upper(),
                safe_url,
                headers={"User-Agent": "CloudPulse-Probe/1.0 (+ap-south-1)"},
            )
        elapsed_ms = round((time.perf_counter() - t_start) * 1000.0, 2)
        result["total_ms"] = elapsed_ms
        result["status_code"] = resp.status_code

        if resp.status_code != expected_status:
            result["error_message"] = f"Expected HTTP {expected_status}, got {resp.status_code}"
            return result

        if keyword and keyword not in resp.text:
            result["error_message"] = f"Response missing expected keyword '{keyword}'"
            return result

        result["ok"] = True
        return result
    except httpx.TimeoutException:
        result["total_ms"] = round((time.perf_counter() - t_start) * 1000.0, 2)
        result["error_message"] = f"Request timed out after {timeout_sec}s"
        return result
    except Exception as exc:
        result["total_ms"] = round((time.perf_counter() - t_start) * 1000.0, 2)
        result["error_message"] = f"Connection error: {exc.__class__.__name__}"
        return result
