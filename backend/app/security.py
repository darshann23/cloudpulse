"""
Security Layer: Password Hashing, HS256 JWT, API Keys & SSRF Defense
====================================================================
Pure Python stdlib crypto (zero C-compiler build issues on Windows/Linux):
  - PBKDF2-HMAC-SHA256 with random 16-byte salt & constant-time compare
  - Signed HS256 JWT access tokens + hashed rotating refresh tokens
  - SHA-256 hashed API keys (`cp_live_...`, raw value shown once)
  - SSRF Defense blocking private RFC1918 CIDRs, loopback, link-local,
    and cloud IAM metadata IP (`169.254.169.254`) before probing URLs!
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import time
from typing import Dict, Optional, Tuple
from urllib.parse import urlparse

from .config import settings

_PBKDF2_ITERATIONS = 180_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iters_s, salt, digest_hex = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), int(iters_s))
        return hmac.compare_digest(dk.hex(), digest_hex)
    except Exception:
        return False


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64u_decode(data: str) -> bytes:
    pad = "=" * ((4 - len(data) % 4) % 4)
    return base64.urlsafe_b64decode((data + pad).encode("ascii"))


def create_access_token(user_id: int, org_id: int, role: str, email: str) -> str:
    header = {"alg": "HS256", "typ": "JWT"}
    now = int(time.time())
    payload = {
        "sub": str(user_id),
        "org_id": org_id,
        "role": role,
        "email": email,
        "iat": now,
        "exp": now + settings.access_token_minutes * 60,
    }
    h = _b64u_encode(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    p = _b64u_encode(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    sig = hmac.new(settings.jwt_secret.encode("utf-8"), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
    return f"{h}.{p}.{_b64u_encode(sig)}"


def decode_access_token(token: str) -> Optional[Dict]:
    try:
        h, p, s = token.split(".")
        expected = hmac.new(settings.jwt_secret.encode("utf-8"), f"{h}.{p}".encode("ascii"), hashlib.sha256).digest()
        if not hmac.compare_digest(_b64u_encode(expected), s):
            return None
        payload = json.loads(_b64u_decode(p).decode("utf-8"))
        if int(payload.get("exp", 0)) < int(time.time()):
            return None
        return payload
    except Exception:
        return None


def generate_refresh_token() -> Tuple[str, str]:
    raw = "cpr_" + secrets.token_urlsafe(32)
    return raw, sha256_hex(raw)


def generate_api_key() -> Tuple[str, str, str]:
    raw = "cp_live_" + secrets.token_urlsafe(24)
    return raw, raw[:14], sha256_hex(raw)


def sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# SSRF Protection (Prevents probing cloud metadata 169.254.169.254 & LAN IPs)
# ---------------------------------------------------------------------------
class SSRFError(ValueError):
    pass


def _is_forbidden_ip(ip_str: str) -> bool:
    ip = ipaddress.ip_address(ip_str)
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_probe_url(url: str, resolve_dns: bool = True) -> str:
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https"):
        raise SSRFError("Only http:// and https:// URLs are allowed.")
    if not parsed.hostname:
        raise SSRFError("URL must include a valid hostname.")

    # Explicitly allow ONLY configured demo-target origins for local viva demonstrations
    origin = f"{parsed.scheme}://{parsed.netloc}".rstrip("/")
    if origin in settings.demo_target_origins:
        return url.strip()

    host = parsed.hostname.lower().strip("[]")
    if host in ("localhost", "metadata.google.internal", "169.254.169.254"):
        raise SSRFError(f"SSRF blocked: probing '{host}' is forbidden.")

    # Direct IP literal check (note: SSRFError subclasses ValueError, so catch it first!)
    try:
        if _is_forbidden_ip(host):
            raise SSRFError(f"SSRF blocked: private/reserved IP '{host}' is forbidden.")
        return url.strip()
    except SSRFError:
        raise
    except ValueError:
        pass  # Hostname (not IP literal)

    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
        except socket.gaierror:
            # Allow creation if DNS is temporarily unavailable; worker records DNS error safely
            return url.strip()
        for info in infos:
            addr = info[4][0]
            if _is_forbidden_ip(addr):
                raise SSRFError(f"SSRF blocked: '{host}' resolves to forbidden internal IP '{addr}'.")
    return url.strip()
