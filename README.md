<p align="center">
  <img src="docs/images/cloudpulse-banner.jpg" alt="CloudPulse — Distributed Uptime, Log & Incident Intelligence (AWS ap-south-1)" width="100%" />
</p>

<h1 align="center">CloudPulse</h1>

<p align="center">
  <strong>Distributed Uptime, Log &amp; Incident Intelligence Platform — India Edition (<code>ap-south-1</code> Mumbai · <code>IST</code>)</strong><br/>
  Built from scratch as a CS Final-Year Full-Stack &amp; Cloud/DevOps Career Showcase.
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white" alt="Python 3.12"/>
  <img src="https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi&logoColor=white" alt="FastAPI"/>
  <img src="https://img.shields.io/badge/React-18-61DAFB?logo=react&logoColor=black" alt="React 18"/>
  <img src="https://img.shields.io/badge/TypeScript-5.5-3178C6?logo=typescript&logoColor=white" alt="TypeScript"/>
  <img src="https://img.shields.io/badge/AWS-ap--south--1%20Mumbai-FF9900?logo=amazonaws&logoColor=white" alt="AWS ap-south-1"/>
  <img src="https://img.shields.io/badge/Terraform-IaC-7B42BC?logo=terraform&logoColor=white" alt="Terraform"/>
  <img src="https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white" alt="Docker"/>
</p>

---

## Preview

<p align="center">
  <img src="docs/images/cloudpulse-login.png" alt="CloudPulse Workspace Sign-In (India Edition)" width="90%" />
</p>

---

## Architecture

```mermaid
flowchart LR
    U["Browser / Public Status Page"] --> N["Nginx Reverse Proxy"]
    N --> FE["React + TypeScript Dashboard"]
    N --> API["FastAPI (REST + WebSockets + /metrics)"]
    API --> PG[("PostgreSQL 16 (SQLite WAL locally)")]
    API --> RD[("Redis 7 (In-Memory Min-Heap fallback)")]
    RD --> W["Async Probe Worker Pool (DNS/TLS/HTTP + SSRF Guard)"]
    W --> T["Target APIs / India Demo Microservices"]
    W --> INC["Idempotent Incident State Machine + MTTR"]
    API --> PR["Prometheus -> Grafana"]
```

## CS Fundamentals Demonstrated
- **Operating Systems & Concurrency:** Async probe workers, thread-safe pools, graceful shutdown, Docker multi-stage non-root containers.
- **Computer Networks:** DNS timing, TLS/X.509 cert expiry, HTTP status/keyword checks, WebSockets, CIDR/IP SSRF defense, Nginx reverse proxy.
- **DBMS:** Normalized 3NF multi-tenant schema, time-series composite indexes, ACID incident deduplication, PostgreSQL 16 ready.
- **Algorithms & Data Structures:** Min-Heap priority-queue scheduler, Token-Bucket rate limiter, Sliding-Window Z-Score anomaly detection, P50/P95/P99 percentiles, Exponential Backoff with Jitter.
- **Security:** PBKDF2-HMAC-SHA256 password hashing, HS256 JWT + rotating refresh tokens, SHA-256 hashed API keys, RBAC (`owner`/`admin`/`member`/`viewer`), **SSRF protection blocking `169.254.169.254` & private RFC1918 CIDRs**.
- **Cloud & DevOps:** `Dockerfile`s, `docker-compose.yml`, GitHub Actions CI/CD (`.github/workflows/ci.yml`), **AWS `ap-south-1` Terraform IaC** (`infra/terraform/main.tf`), Prometheus & Grafana config.

## Quick Start (Local Windows/Linux — Zero Docker Needed)

1. **Backend API (port 8000):**
   ```powershell
   cd backend
   .\.venv\Scripts\uvicorn.exe app.main:app --host 127.0.0.1 --port 8000
   ```
2. **Demo Target Microservices (port 8090 — for Viva Crash Demo):**
   ```powershell
   cd demo-target
   ..\backend\.venv\Scripts\uvicorn.exe server:app --host 127.0.0.1 --port 8090
   ```
3. **Frontend Dashboard (port 5173):**
   ```powershell
   cd frontend
   npm run dev
   ```
4. Open **`http://127.0.0.1:5173`** and sign in with:
   - **Email:** `admin@cloudpulse.in`
   - **Password:** `CloudPulse@2026`
   - **Demo Log API Key:** `cp_live_demo_india_ap_south_1_key`

## Full Cloud Stack (Docker Compose)
```bash
docker compose up --build
```
Access: Dashboard `http://localhost:8080` · Prometheus `http://localhost:9090` · Grafana `http://localhost:3000`
