# ChaosEngine AI — Final Architecture

## 1. System Overview

ChaosEngine AI is a multi-tenant Chaos Engineering and AI-assisted Root Cause Analysis platform built on **FastAPI**, **SQLAlchemy 2.0 Async**, **PostgreSQL 16**, **Toxiproxy 2.9.0**, and a **React 19 + TypeScript + Vite** frontend.

```text
React 19 / Vite Frontend (localhost:3000, /api proxy)
  │
  ▼ HTTP/JSON (Authorization: Bearer <JWT>, X-Tenant-ID, X-Request-ID)
FastAPI Backend (backend/app/main.py)
  ├── RequestContextMiddleware (X-Request-ID + tenant_id UUID contextvar)
  ├── Auth & RBAC (bcrypt + HS256 JWT + TenantMembership verification)
  ├── Domain Services & Repositories (Postgres* / InMemory* via providers.py)
  │     ├── /api/v1/auth        -> AuthService -> PostgresTenantRepository
  │     ├── /api/v1/tenants     -> TenantService -> PostgresTenantRepository
  │     ├── /api/v1/projects    -> ProjectService -> PostgresProjectRepository
  │     ├── /api/v1/sandboxes   -> SandboxService + SandboxReconciler
  │     ├── /api/v1/topologies  -> TopologyService + TopologyValidator
  │     ├── /api/v1/proxies     -> ProxyLifecycleService -> AsyncToxiproxyClient
  │     ├── /api/v1/experiments -> ExperimentService -> ProxyLifecycleService + LLMSynthesisService
  │     └── /api/v1/{telemetry,incidents,rca,postmortems}
  │
  ├── PostgreSQL 16 (AsyncAdaptedQueuePool, Alembic 0001..0006)
  ├── Toxiproxy 2.9.0 (TCP fault injection: latency, reset_peer, timeout, bandwidth)
  └── Sample Target Service (sample-target:8081 on chaosengine-network)
```

## 2. Database Schema & Migrations (`0001` → `0006`)
- `tenants`, `users`, `tenant_memberships` (`uq_tenant_user_membership`)
- `projects` (`uq_projects_tenant_active_slug`, soft-delete `is_active`/`deleted_at`)
- `sandboxes`, `topologies`, `topology_versions`
- `toxiproxy_proxies` (`uq_toxiproxy_proxies_tenant_active_name`, `uq_toxiproxy_proxies_toxiproxy_name`)
- `experiments`, `experiment_runs` (`uq_experiment_runs_active_proxy` partial unique index for `RUNNING` runs)
- `idempotency_records` (`uq_tenant_idempotency_key`), `audit_logs`
