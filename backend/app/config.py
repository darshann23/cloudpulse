"""CloudPulse configuration — India Edition (default AWS ap-south-1 Mumbai, IST)."""
from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field


def _bool_env(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    app_name: str = "CloudPulse"
    environment: str = os.environ.get("ENVIRONMENT", "development")
    cloud_region: str = os.environ.get("CLOUD_REGION", "ap-south-1")
    timezone: str = os.environ.get("APP_TIMEZONE", "Asia/Kolkata")
    database_url: str = os.environ.get("DATABASE_URL", "sqlite:///./cloudpulse.db")
    redis_url: str = os.environ.get("REDIS_URL", "")
    jwt_secret: str = os.environ.get("JWT_SECRET", "") or "dev-cloudpulse-change-in-prod-" + secrets.token_hex(12)
    access_token_minutes: int = int(os.environ.get("ACCESS_TOKEN_MINUTES", "60"))
    refresh_token_days: int = int(os.environ.get("REFRESH_TOKEN_DAYS", "14"))
    # Allow probing ONLY our own demo-target microservice URLs on localhost during viva/local dev
    demo_target_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip().rstrip("/")
            for x in os.environ.get("DEMO_TARGET_ORIGINS", "http://127.0.0.1:8090,http://demo-target:8090").split(",")
            if x.strip()
        )
    )
    cors_origins: tuple[str, ...] = field(
        default_factory=lambda: tuple(
            x.strip()
            for x in os.environ.get("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000").split(",")
            if x.strip()
        )
    )
    scheduler_enabled: bool = _bool_env("SCHEDULER_ENABLED", True)
    scheduler_tick_sec: float = float(os.environ.get("SCHEDULER_TICK_SEC", "1.5"))
    log_rate_limit_per_min: int = int(os.environ.get("LOG_RATE_LIMIT_PER_MIN", "120"))


settings = Settings()
