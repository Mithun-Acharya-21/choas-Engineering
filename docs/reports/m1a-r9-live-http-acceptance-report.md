# ChaosEngine AI — M1A-R9 Live PostgreSQL 16 HTTP & Process Restart Acceptance Report

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R9 — Live PostgreSQL 16 HTTP & OS Process Restart Verification  
**Engineer:** Senior Backend Integration Engineer  
**Date:** November 28, 2026  

---

## Final Verdict: **PASS**

All four M1A defects (**DEF-001**, **DEF-002**, **DEF-003**, **DEF-004**) and schema alignment (**M1A-R8**) are **verified end-to-end** against a live **PostgreSQL 16.14** database (`chaosengine-postgres`, `postgres:16-alpine`) through real FastAPI Uvicorn OS processes, real HTTP requests, concurrent idempotency tests, and a full OS process stop/start cycle.

| Verification Area | Status | Evidence Summary |
| :--- | :--- | :--- |
| **PostgreSQL 16.14 Connection & Schema (`0002`)** | **PASS** | `PostgreSQL 16.14`, Alembic `0002 (head)`, `alembic check` exited `0` (no drift) |
| **Application Startup & Async Pool (`DEF-001`/`DEF-004`)** | **PASS** | `APP_ENV=production`, `PERSISTENCE_BACKEND=database`, `AsyncAdaptedQueuePool`, Process #1 PID `22740` |
| **Sandbox HTTP Persistence** | **PASS** | `POST` (`202`), `GET` (`200`), `LIST` (`200`), `DELETE` (`202` → `TERMINATED`), verified in PostgreSQL |
| **Topology HTTP Persistence & Versioning** | **PASS** | `POST` (`201`, v1), `PUT` (`200`, v2), `GET /versions` (`[2, 1]`), verified in PostgreSQL |
| **Idempotency & Concurrency** | **PASS** | Replay (`202` same ID), payload mutation (`409`), 5 concurrent requests → 1 unique sandbox ID |
| **Transaction Rollback & Audit Hygiene** | **PASS** | Failed `409` stale update produced zero partial writes or misleading success audit rows |
| **Real OS Process Restart Persistence** | **PASS** | Stopped PID `22740` (verified exited), started PID `31664`, retrieved sandbox, topology v2, and `[2, 1]` versions |
| **Tenant Isolation over Live PostgreSQL HTTP** | **PASS** | Cross-tenant sandbox/topology/version `GET`/`DELETE` returned `404`; forged `X-Tenant-ID` returned `403`; body `tenant_id` ignored |
| **Reconciler & Background Provisioning Sessions** | **PASS** | Background provisioning transitioned sandboxes to `READY` in PostgreSQL; `POST /reconcile` returned `200` |
| **Full Regression Suite** | **PASS** | `python -m pytest backend/tests -q` → **154 passed, 0 failed in 9.87s** |

---

## 1. PostgreSQL 16.14 Connection Evidence
- **Container:** `chaosengine-postgres` (`postgres:16-alpine`, status `healthy`)
- **Version Query (`SELECT version();`):** `PostgreSQL 16.14 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit`
- **Endpoint:** Loopback `127.0.0.1:5433` → `chaosengine-postgres:5432` (used due to local Windows `postgresql-x64-18` service on port `5432`), database `chaosengine`, `PERSISTENCE_BACKEND=database`, `APP_ENV=production` (no SQLite active).

## 2. Alembic Revision
- `python -m alembic -c backend/alembic.ini current` → `0002 (head)`
- `python -m alembic -c backend/alembic.ini check` → `No new upgrade operations detected.` (exit code `0`)

## 3. Application Startup & Process IDs
- **Startup Command:** `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --log-level info` (with `APP_ENV=production`, `PERSISTENCE_BACKEND=database`)
- **Process #1 PID:** `22740` (verified listening on `127.0.0.1:8000` via `netstat -ano`)
- **Health Response (`GET /health`):** `{"status": "ok", "service": "ChaosEngine AI Backend", "version": "1.0.0"}`
- **Runtime Pool Class (verified against PostgreSQL 16.14):** `AsyncAdaptedQueuePool` (`pool_size=10`, `max_overflow=20`, `timeout=30`, `recycle=1800`, `pre_ping=True`).

## 4. Sandbox HTTP Requests & Responses (Process #1, PID `22740`)
- `POST /api/v1/sandboxes` (`Idempotency-Key: r9-idem-a302bafb`): `202 Accepted` → `id = e772e12b-238b-4a75-b14f-1e1da490e508`
- `GET /api/v1/sandboxes/e772e12b-238b-4a75-b14f-1e1da490e508`: `200 OK` → `name = "R9 Live Sandbox A"`
- `GET /api/v1/sandboxes`: `200 OK` → `total = 1`

## 5. Topology HTTP Requests & Responses (Process #1, PID `22740`)
- `POST /api/v1/topologies`: `201 Created` → `id = 7c187c31-c170-4d14-844e-53775fcf220d`, `version = 1`
- `GET /api/v1/topologies/7c187c31-c170-4d14-844e-53775fcf220d`: `200 OK` → `name = "R9 Live Topology A"`
- `PUT /api/v1/topologies/7c187c31-c170-4d14-844e-53775fcf220d` (`expected_version: 1`): `200 OK` → `version = 2`
- `GET /api/v1/topologies/7c187c31-c170-4d14-844e-53775fcf220d/versions`: `200 OK` → `versions = [2, 1]`

## 6. PostgreSQL 16 Record Evidence
Direct `psql` inspection of `chaosengine` tables confirmed:
- `sandboxes`: `e772e12b-238b-4a75-b14f-1e1da490e508` (`R9 Live Sandbox A`, `READY`), `9748632f-d885-469b-9ec0-0b2c0074fd71` (`R9 Concurrent Sandbox`, `READY`), `bb7ebe75-16a0-4022-8ba3-1159949d7d3d` (`R9 Beta Sandbox`, `READY`), `155303d8-9177-406e-96fe-a7ec162cff97` (`Body Override Test`, `READY`).
- `topologies`: `7c187c31-c170-4d14-844e-53775fcf220d` (`R9 Live Topology A v2`, `version=2`), `907d03df-84a8-494b-9fa1-1797c3b215cb` (`R9 Beta Topology`, `version=1`).
- `topology_versions`: 3 persisted snapshot rows (`v1` & `v2` for Alpha, `v1` for Beta).
- `idempotency_records`: 2 rows (`r9-idem-a302bafb`, `r9-conc-a98257a3`).
- `audit_logs`: 7 persisted audit rows (`SANDBOX_PROVISIONING_INITIATED`, `TOPOLOGY_CREATED`, `TOPOLOGY_UPDATED`).

## 7. Idempotency & Concurrency Results
- Same key + same payload: `202 Accepted`, `same_id = True` (`e772e12b-238b-4a75-b14f-1e1da490e508`).
- Same key + different payload: `409 Conflict`.
- 5 concurrent `POST /api/v1/sandboxes` requests with key `r9-conc-a98257a3`: all 5 returned `202` and resolved to **1 unique sandbox** (`9748632f-d885-469b-9ec0-0b2c0074fd71`), with 1 row in `sandboxes` and 1 row in `idempotency_records`.

## 8. Transaction Rollback Results
- Stale topology update (`expected_version: 1` against `v2`): returned `409 Conflict`; `topologies` remained at `v2`, `topology_versions` remained at `[2, 1]`, and no misleading success audit row was created.

## 9. Real OS Process Restart Evidence
- **Original Process Stopped:** Task `task-3527` (`PID 22740`) killed; `Get-Process -Id 22740` and `netstat -ano | Select-String ":8000.*LISTENING"` returned empty output confirming full termination.
- **New Process Started:** Task `task-3544` started fresh Uvicorn process **`PID 31664`** against the same PostgreSQL 16.14 database.
- **Post-Restart HTTP Retrieval (`PID 31664`):**
  - `GET /health` → `200 OK`
  - `GET /api/v1/sandboxes/e772e12b-238b-4a75-b14f-1e1da490e508` → `200 OK` (`R9 Live Sandbox A`, `READY`)
  - `GET /api/v1/topologies/7c187c31-c170-4d14-844e-53775fcf220d` → `200 OK` (`version=2`)
  - `GET /api/v1/topologies/7c187c31-c170-4d14-844e-53775fcf220d/versions` → `200 OK` (`versions=[2, 1]`)
  - `DELETE /api/v1/sandboxes/e772e12b-238b-4a75-b14f-1e1da490e508` → `202 Accepted` (`TERMINATED`), verified in PostgreSQL `sandboxes` table.

## 10. Tenant Isolation Results
- Tenant A accessing Tenant B's sandbox (`GET`, `DELETE`), topology (`GET`), and topology versions (`GET`): all returned `404 Not Found`.
- Forged `X-Tenant-ID` header (Tenant A token targeting Tenant B, and Tenant B token targeting Tenant A post-restart): returned `403 Forbidden`.
- Request-body `tenant_id` override attempt (`Body Override Test`): ignored; created under Tenant A's authenticated `tenant_id`.

## 11. Reconciler & Background Lifecycle Results
- Background `_provision_workflow` opened an independent `AsyncSession` and persisted `READY` status in PostgreSQL for all created sandboxes. *(Note: No live Kubernetes cluster is running on this host, so `K8sClientWrapper` operates in its documented offline/no-op mode; no cluster readiness is claimed.)*
- `POST /api/v1/sandboxes/reconcile` executed via `PID 31664` returned `200 OK` (`{'stuck_sandboxes_recovered': 0, 'expired_sandboxes_terminated': 4, 'orphaned_namespaces_purged': 4, ...}`).

## 12. Regression Test Results
- **Full Suite:** `python -m pytest backend/tests -q` → **`154 passed, 0 failed, 136 warnings in 9.87s`**
- **Alembic Check:** `python -m alembic -c backend/alembic.ini check` → **`No new upgrade operations detected.`** (exit code `0`)
- **Linters/Type Checkers:** `ruff`, `mypy`, `flake8` are not installed in this Python 3.14 environment.

## 13. Remaining Limitations
- Host port `5432` has a pre-existing Windows `postgresql-x64-18` service; live tests routed via loopback proxy `127.0.0.1:5433` to `chaosengine-postgres:5432`.
- Kubernetes cluster is not running locally; `K8sClientWrapper` runs in offline/no-op mode.

**M1A is now complete and independently verified against live PostgreSQL 16.14.** Stopped per instructions; awaiting review before beginning M1B.
