"""Pydantic v2 request schemas for CloudPulse API."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    org_name: str = Field(..., min_length=2, max_length=120)
    full_name: str = Field(..., min_length=2, max_length=120)
    email: str = Field(..., min_length=5, max_length=180)
    password: str = Field(..., min_length=8, max_length=128)
    region: str = Field(default="ap-south-1", max_length=40)


class LoginRequest(BaseModel):
    email: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class MonitorCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=120)
    url: str = Field(..., min_length=8, max_length=500)
    service_tag: str = Field(default="api", max_length=60)
    method: str = Field(default="GET", pattern="^(GET|HEAD|POST)$")
    interval_sec: int = Field(default=15, ge=5, le=3600)
    timeout_sec: int = Field(default=5, ge=1, le=30)
    expected_status: int = Field(default=200, ge=100, le=599)
    keyword: Optional[str] = Field(default=None, max_length=120)
    failure_threshold: int = Field(default=2, ge=1, le=10)
    region: str = Field(default="ap-south-1", max_length=40)


class MonitorUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=120)
    interval_sec: Optional[int] = Field(default=None, ge=5, le=3600)
    is_active: Optional[bool] = None
    failure_threshold: Optional[int] = Field(default=None, ge=1, le=10)


class IncidentUpdate(BaseModel):
    post_mortem: Optional[str] = Field(default=None, max_length=2000)
    state: Optional[str] = Field(default=None, pattern="^(OPEN|RESOLVED)$")


class ApiKeyCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)


class AlertChannelCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=100)
    kind: str = Field(default="webhook", pattern="^(in_app|webhook)$")
    target_url: Optional[str] = Field(default=None, max_length=500)


class LogIngestItem(BaseModel):
    service: str = Field(..., min_length=1, max_length=80)
    level: str = Field(default="INFO", pattern="^(DEBUG|INFO|WARN|ERROR)$")
    message: str = Field(..., min_length=1, max_length=2000)
    meta: Optional[Dict[str, Any]] = None


class LogIngestBatch(BaseModel):
    logs: List[LogIngestItem] = Field(..., min_length=1, max_length=100)
