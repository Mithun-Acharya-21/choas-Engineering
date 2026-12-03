# ChaosEngine AI — Complete Repository Audit & Readiness Baseline

**Repository:** `choas-Engineering-platform`  
**Auditor:** Senior Staff Engineer / Distributed Systems Architect  
**Audit Date:** November 28, 2026  

---

## 1. Current Architecture
ChaosEngine is a multi-tenant chaos engineering and incident analysis platform:
- **Backend:** FastAPI (`backend/app/main.py`), Pydantic v2, SQLAlchemy 2.0 Async (`asyncpg` / `aiosqlite`), Alembic (`0001` → `0002`), PyJWT, Kubernetes Python client, HTTPX (used in LLM client).
- **Persistence:** PostgreSQL 16 (`postgres:16-alpine` in `docker-compose.yml`) with Repository Pattern (`ISandboxRepository`, `ITopologyRepository`, `ITenantRepository`, `IAuditLogRepository`) for M1A domains; remaining domains (`incident`, `rca`, `postmortem`) still use process-local dictionaries.
- **Frontend:** React 19, TypeScript 5.7, Vite 8, React Flow (`@xyflow/react`), React Router DOM 7, TanStack Query 5, Tailwind CSS 4 (`src/`).
- **Observability Stack (Manifests):** `docker-compose.observability.yml` & `k8s/observability/` (OTel Collector, Prometheus, Jaeger, Loki, Grafana).

---

## 2. Existing Directory Structure
- `backend/app/api/v1/`: `incidents.py`, `postmortems.py`, `rca.py`, `sandboxes.py`, `telemetry.py`, `topologies.py`
- `backend/app/core/`: `config.py`, `database.py`, `security.py`
- `backend/app/db/`: `base.py`, `models/{tenant,sandbox,topology,idempotency,audit}.py`
- `backend/app/repositories/`: `base.py`, `providers.py`, `{tenant,sandbox,topology,audit}_repository.py`
- `backend/app/domains/`: `auth/`, `sandbox/`, `topology/`, `observability/`, `incident/`, `rca/`, `postmortem/`
- `backend/alembic/`: `env.py`, `versions/{0001_initial_enterprise_schema,0002_align_schema_with_orm}.py`
- `backend/tests/`: 19 test files (154 tests)
- `src/`: `components/`, `context/`, `data/mockTelemetry.ts`, `features/`, `layout/`, `routes/`, `services/{api,mock}/`, `types/`
- `tests/`: 14 frontend Vitest files (69 tests)
- `k8s/observability/`: `loki-config.yaml`, `otel-collector-config.yaml`, `prometheus.yaml`, `telemetry-pipeline.yaml`

---

## 3. Feature & Component Status Matrix

| Component / Capability | Status | Evidence & Notes |
| :--- | :--- | :--- |
| **M1A PostgreSQL 16 Persistence (Sandbox, Topology, Tenant, Idempotency, Audit)** | `VERIFIED_IMPLEMENTED` | Verified live in M1A-R8/R9 (`154/154` backend tests, `alembic check` clean, real Uvicorn PID `22740`→`31664` restart). |
| **JWT Auth & Tenant Membership Isolation** | `VERIFIED_IMPLEMENTED` | `authenticate_jwt()` + `resolve_tenant_context()`, `X-Tenant-ID` spoofing blocked (`403`), cross-tenant `404`. |
| **Topology DAG Validator & Versioning** | `VERIFIED_IMPLEMENTED` | Cycle/node/edge checks + optimistic concurrency (`409`) + PostgreSQL version snapshots. |
| **Kubernetes Manifest Builder & Safety Guardrails** | `VERIFIED_IMPLEMENTED` | `k8s_builder.py` & `safety.py` enforce `sandbox-` prefix, PSS labels, quotas, default-deny NetworkPolicy, Toxiproxy sidecar spec. |
| **Frontend UI Components & Type Safety** | `VERIFIED_IMPLEMENTED` | `pnpm test` (`69/69` Vitest) and `tsc --noEmit` pass; however, several screens fall back to `mockTelemetry.ts` / local fallback data when backend endpoints are absent/offline. |
| **Deterministic Incident Detection & Burn-Rate Engine** | `IMPLEMENTED_NOT_VERIFIED` | Pure-Python multi-window burn-rate & hysteresis logic unit-tested (`test_incident_detection.py`), but stored in `_INCIDENT_DB` (in-memory) and fed by simulated telemetry. |
| **Deterministic 4-Term RCA Engine & Graph Reachability** | `IMPLEMENTED_NOT_VERIFIED` | BFS/DFS reachability & 4-term scoring unit-tested (`test_rca_engine.py`), but stored in `_RCA_ANALYSES_DB` (in-memory). |
| **LLM Postmortem Synthesis & PDF Export** | `IMPLEMENTED_NOT_VERIFIED` | `GroqLLMProvider` (`httpx`), `MockLLMProvider`, and deterministic fallback + PDF export exist and pass unit tests; live Groq API + DB persistence not yet verified. |
| **Kubernetes Real Pod Readiness & Cluster Deployment** | `PARTIALLY_IMPLEMENTED` | `K8sClientWrapper` wraps official `kubernetes` client, but `SandboxService._execute_provision_steps` marks `READY` immediately after `create_deployment` without polling Pod/Deployment readiness; no local Kind cluster is running. |
| **Observability & Telemetry Pipeline** | `SIMULATED` | `backend/app/domains/observability/engine.py` synthesizes metrics/traces/logs via `math.sin`/`math.cos`; not yet querying live Prometheus/Jaeger/Loki. |
| **Toxiproxy Control Plane (HTTPX Client & Proxy Service)** | `MISSING` | No `backend/app/integrations/toxiproxy/` client, no Toxiproxy service in `docker-compose.yml`, and no real traffic routing verification. |
| **Experiment Orchestration API & Persistent Lifecycle** | `MISSING` | No `experiments` ORM model, migration, service, or `/api/v1/experiments` router exists. |

---

## 4. Partially Implemented Features
- **Kubernetes Readiness (`backend/app/domains/sandbox/service.py`, `k8s_client.py`):** Submits manifests when connected, falls back to silent no-op when disconnected, and marks sandboxes `READY` without waiting for `Ready` pod conditions.
- **M7–M9 Persistence (`incident`, `rca`, `postmortem`):** API routers and deterministic engines exist, but persistence uses in-memory dictionaries (`_INCIDENT_DB`, `_RCA_ANALYSES_DB`) rather than PostgreSQL tables.
- **Frontend Server Integration:** Uses `apiClient.ts` with fallback to local mock data on network failure (visible in `PostmortemWorkspace.tsx` stderr during Vitest runs).

---

## 5. Missing Features
- Real asynchronous Toxiproxy HTTPX client and proxy lifecycle service (**M1B**).
- Toxiproxy container in `docker-compose.yml` + reproducible target microservice for real data-plane traffic (**M1B**).
- Persistent Experiment orchestration ORM, state machine, background runner, and `/api/v1/experiments` API (**M1C**).
- Live Kubernetes Pod/Deployment readiness polling & failure classification (`ImagePullBackOff`, `CrashLoopBackOff`) (**M1D**).
- Live Prometheus/OpenTelemetry/Jaeger/Loki querying and trace/log correlation (**M1F**).

---

## 6. Broken Features
- None currently failing in automated tests (`154/154` backend, `69/69` frontend, `tsc --noEmit` clean).
- Operational host note: Local Windows `postgresql-x64-18` (PID `7996`) collides with Docker `chaosengine-postgres` on port `5432` unless routed via `127.0.0.1:5433` or stopping the local Windows service.

---

## 7. Simulated Features
- `backend/app/domains/observability/engine.py`: Uses trigonometric functions (`math.sin`, `math.cos`) and synthetic IDs to generate CPU/memory/RPS/latency/traces/logs.
- `SandboxService._execute_provision_steps` when `k8s.is_connected == False`: Simulates `Running` pods and `toxiproxy_active=True` container statuses.

---

## 8. Security Risks
- **Default Dev JWT Secret:** `Settings.JWT_SECRET_KEY` has a hardcoded development default (`chaos-engine-dev-insecure-secret-key-...`); production deployment must enforce non-default secret validation.
- **Database-Level Audit Immutability:** `audit_logs` immutability is enforced at the repository interface level only; PostgreSQL `BEFORE UPDATE OR DELETE` triggers are not yet installed.
- **In-Memory M7–M9 State:** Incident/RCA/Postmortem state is not persisted in PostgreSQL, risking state loss and cross-worker inconsistency.

---

## 9. Reliability Risks
- **No Real K8s Readiness Polling:** Marking `READY` before pods pass readiness probes will cause downstream experiments to target unready endpoints.
- **Unpersisted Experiment State:** Without M1C database state, an experiment in flight cannot survive a process restart.
- **Host Port 5432 Collision:** Developer machines with local PostgreSQL installed hit the wrong database on `localhost:5432`.

---

## 10. Test Coverage Gaps
- Zero real Toxiproxy HTTP/data-plane integration tests.
- Zero real Kubernetes cluster (`kind`) integration tests.
- Zero live Prometheus/Jaeger/Loki query integration tests.
- No CI/CD pipeline configuration (`.github/workflows/`) enforcing backend + frontend + Alembic checks automatically.

---

## 11. Infrastructure Dependencies
- **Available & Running:** Docker Desktop 28.4.0, Docker Compose 2.39.2, `chaosengine-postgres` (`postgres:16-alpine`), Python 3.14, Node/pnpm.
- **Available Manifests (Not Running):** `docker-compose.observability.yml` (OTel Collector, Prometheus, Jaeger, Loki, Grafana).
- **Not Yet Provisioned:** Toxiproxy service in Compose, local Kubernetes (`kind`) cluster for M1D.

---

## 12. Exact Milestone Readiness

| Milestone | Readiness | Gate Status |
| :--- | :--- | :--- |
| **M1A — PostgreSQL Persistence** | **COMPLETE** | `PASS` (verified in [m1a-final-acceptance.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-final-acceptance.md)) |
| **M1B — Real Toxiproxy Integration** | **NOT STARTED** | Ready to begin upon user approval |
| **M1C — Experiment API & Lifecycle** | **NOT STARTED** | Blocked on M1B |
| **M1D — Actual Kubernetes Readiness** | **NOT STARTED** | Blocked on M1C |
| **M1E — Real End-to-End Chaos Experiment** | **NOT STARTED** | Blocked on M1B–M1D |
| **M1F — Real Observability Integration** | **NOT STARTED** | Blocked on M1E |
| **M2 — RCA Hardening & M3 — Release Readiness** | **NOT STARTED** | Blocked on M1F |
