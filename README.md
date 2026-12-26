# CloudPulse — Distributed Uptime, Log & Incident Intelligence Platform (India Edition)

A full-stack, cloud-native **CS Final-Year Project** built from scratch for a **Cloud Engineering / DevOps / SRE career** — defaulting to **AWS `ap-south-1` (Mumbai)** and **`Asia/Kolkata` (IST)**.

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
