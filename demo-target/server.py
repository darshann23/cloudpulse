"""
CloudPulse Demo Target Microservice (for Live College Viva & Recruiter Demos)
=============================================================================
Simulates 3 India cloud microservices:
  - /upi/health
  - /ondc/health
  - /tracking/health

Flip any service live between:
  - healthy  -> HTTP 200 (~25–55 ms)
  - slow     -> HTTP 200 (~650 ms latency spike — triggers Z-score ANOMALY!)
  - down     -> HTTP 503 (triggers Incident OPEN -> recover triggers MTTR!)

Endpoint: POST http://127.0.0.1:8090/control  {"service": "upi", "mode": "down"}
"""
from __future__ import annotations

import asyncio
import random

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

app = FastAPI(title="CloudPulse Demo Target (India Microservices)")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

STATE = {
    "upi": "healthy",
    "ondc": "healthy",
    "tracking": "healthy",
}


class ControlReq(BaseModel):
    service: str
    mode: str  # healthy | slow | down


async def _serve(svc: str):
    mode = STATE.get(svc, "healthy")
    if mode == "down":
        await asyncio.sleep(0.05)
        return JSONResponse({"status": "error", "service": svc, "reason": "Simulated outage"}, status_code=503)
    if mode == "slow":
        await asyncio.sleep(0.65 + random.uniform(0.0, 0.2))
        return {"status": "ok", "service": svc, "mode": "slow_spike"}
    await asyncio.sleep(0.02 + random.uniform(0.0, 0.03))
    return {"status": "ok", "service": svc, "region": "ap-south-1"}


@app.get("/upi/health")
async def upi_health():
    return await _serve("upi")


@app.get("/ondc/health")
async def ondc_health():
    return await _serve("ondc")


@app.get("/tracking/health")
async def tracking_health():
    return await _serve("tracking")


@app.get("/control")
def get_control():
    return {"services": STATE}


@app.post("/control")
def set_control(body: ControlReq):
    if body.service not in STATE or body.mode not in ("healthy", "slow", "down"):
        return JSONResponse({"error": "Invalid service or mode"}, status_code=400)
    STATE[body.service] = body.mode
    return {"updated": body.service, "mode": body.mode, "services": STATE}
