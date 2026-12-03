# ChaosEngine AI — Final End-to-End Demo Guide

## 1. Prerequisites
- Docker Desktop (Linux Engine)
- Python 3.12+ (`pip install -r requirements.txt`)
- Node.js + `pnpm` (`pnpm install`)

## 2. Start Infrastructure & Apply Migrations
```powershell
docker compose up -d postgres toxiproxy sample-target
python -m alembic -c backend/alembic.ini upgrade head
python -m alembic -c backend/alembic.ini check
```

## 3. Start Backend & Frontend
```powershell
# Terminal 1: FastAPI Backend
$env:PERSISTENCE_BACKEND="database"
$env:DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine"
$env:TOXIPROXY_BASE_URL="http://127.0.0.1:8474"
$env:LLM_PROVIDER="mock"   # or "groq" with GROQ_API_KEY set
uvicorn backend.app.main:app --host 127.0.0.1 --port 8000

# Terminal 2: React/Vite Frontend (proxies /api -> 127.0.0.1:8000)
$env:VITE_USE_MOCK_DATA="false"
pnpm dev
```

## 4. End-to-End Demo Workflow (Automated & Live-Verified)
1. **Register & Login:** `POST /api/v1/auth/register` → `POST /api/v1/auth/login` (returns `access_token` + `refresh_token`).
2. **Verify Tenant & Create Project:** `GET /api/v1/tenants` → `POST /api/v1/projects`.
3. **Create Tenant-Scoped Proxy:** `POST /api/v1/proxies` (listen `0.0.0.0:20017` → `sample-target:8081`).
4. **Create & Run Latency Experiment:** `POST /api/v1/experiments` → `POST /api/v1/experiments/{id}/run` (injects 150ms latency toxic, probes `/api/ping`, measures real `p50_ms >= 140ms`, revokes toxic).
5. **Generate Grounded AI Postmortem:** `POST /api/v1/experiments/{id}/runs/{run_id}/postmortem` (returns structured `AIIncidentExplanation` grounded in `ev-<run_id>`).
6. **Check Runtime Health & Metrics:** `GET /health/metrics`.
