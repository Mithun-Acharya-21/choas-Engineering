# ChaosEngine AI — M1A-R6 Final PostgreSQL 16 Acceptance Report

**Repository:** `choas-Engineering-platform`  
**Audit Type:** Final Independent PostgreSQL 16 Acceptance Verification (Read-Only)  
**Auditor:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

---

## Executive Verdict: **CONDITIONAL PASS**

No known critical or high-severity code defect remains in M1A after R3, R4, and R5. However, **live PostgreSQL 16 verification could not be executed on this host** because Docker Desktop Linux Engine is not running (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified`). Per strict audit rules, SQLite and mocked tests are **not** substituted for PostgreSQL 16 evidence.

| Defect ID | Severity | Code & Unit/SQLite Status | Live PostgreSQL 16 Status | Final Status |
| :--- | :--- | :--- | :--- | :--- |
| **DEF-001** | CRITICAL | Fixed (`AsyncAdaptedQueuePool` + failure disposal) | Blocked by Docker | **FIXED BUT NOT FULLY VERIFIED** |
| **DEF-002** | CRITICAL | Fixed (HTTP routes, services, reconciler wired to repos) | Blocked by Docker | **FIXED BUT NOT FULLY VERIFIED** |
| **DEF-003** | HIGH | Fixed (JWT + membership auth + header spoofing blocked) | HTTP membership verified via `InMemoryTenantRepository` & SQLite | **FIXED AND VERIFIED** |
| **DEF-004** | HIGH | Fixed (Production rejects memory/missing/SQLite/unreachable) | Production startup gates verified | **FIXED AND VERIFIED** |

---

## 1. PostgreSQL 16 Environment Evidence (Preflight Blocker)

- **Command Executed:** `docker info; docker compose version`
- **Actual Output:**
  ```
  Client:
   Version:    28.4.0
   Context:    desktop-linux
  Server:
  error during connect: Get "http://%2F%2F.%2Fpipe/dockerDesktopLinuxEngine/v1.51/info": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.
  Docker Compose version v2.39.2-desktop.1
  ```
- **Docker Compose Configuration Inspected (`docker-compose.yml`):** Defines `postgres:16-alpine` on port `5432` with `pg_isready` healthcheck and `postgres_data` persistent volume.
- **Blocker:** Docker Desktop Linux Engine daemon is not running on this Windows host, and the local Windows PostgreSQL 18 service on port 5432 rejects default `postgres` password credentials (`InvalidPasswordError`). Per Section 1 rules, live PostgreSQL 16 tests were halted rather than substituting SQLite.

---

## 2. Migration Verification
- **Status:** **BLOCKED on Live PostgreSQL 16** (`alembic upgrade head` could not be executed against PostgreSQL 16).
- **Prior Verification Note:** `alembic upgrade head` and `downgrade base` succeeded against SQLite, though `alembic check` in the initial M1A audit noted minor schema drift (`tenants.tier`, `tenant_memberships.status`, `users.full_name` vs `name`, and index naming) between `0001_initial_enterprise_schema.py` and ORM models.

---

## 3. DEF-001 Verification (Async Engine & Pool)
- **Code Verified:** `backend/app/core/database.py` uses `AsyncAdaptedQueuePool` with `pool_size`, `max_overflow`, `pool_timeout`, `pool_recycle`, `pool_pre_ping=True`, and disposes the engine on connection failure.
- **Test Evidence:** `test_database_and_config.py` (2 pool tests passed with `AsyncEngine.connect` mocked).
- **Gap:** Live PostgreSQL 16 connection and session release under `asyncpg` remain unverified until Docker PostgreSQL 16 is started.

---

## 4. DEF-002 HTTP Persistence Verification
- **Code Verified:** `backend/app/api/v1/sandboxes.py`, `backend/app/api/v1/topologies.py`, `backend/app/repositories/providers.py`, `SandboxService`, and `TopologyService` all route through request-scoped `AsyncSession` and `Postgres*Repository` when `PERSISTENCE_BACKEND="database"`.
- **SQLite E2E Evidence:** `test_http_persistence_e2e.py::test_http_e2e_persistence_restart_idempotency_audit_and_isolation` passed against a file-backed SQLite DB.
- **Gap:** Live PostgreSQL 16 HTTP CRUD, row inspection, and real OS process restart remain unverified until Docker PostgreSQL 16 is started.

---

## 5. DEF-003 Tenant-Isolation Verification
- **Code & HTTP Test Evidence:** `test_tenant_security.py` (14/14 passed) and `test_postmortem_api.py::test_tenant_isolation_boundary` passed. Verified:
  - Missing, malformed, expired, invalid-signature, and missing-`tenant_id` JWTs return `401`.
  - Conflicting/arbitrary `X-Tenant-ID` headers return `403`.
  - Missing/suspended membership, inactive user, and inactive tenant return `403`.
  - Request-body `tenant_id` overrides are ignored.
  - Cross-tenant sandbox/topology/version access returns `404` without disclosing existence.

---

## 6. DEF-004 Production Startup Verification
- **Test Evidence:** `test_database_and_config.py` (15 parameterization cases passed). Verified:
  - `APP_ENV=production` rejects `in_memory`, `memory`, `unknown`, empty/missing `DATABASE_URL`, `sqlite` URLs, unreachable PostgreSQL (`127.0.0.1:59999`), and invalid credentials (mocked connect error with verified engine disposal).
  - `development` / `testing` allow explicit `in_memory` / `memory`.
  - Unreachable PostgreSQL in `development` with `PERSISTENCE_BACKEND=database` does not fall back to memory.

---

## 7. Actual API Restart Evidence
- **Status:** **BLOCKED on Live PostgreSQL 16** (Real FastAPI process stop/start against PostgreSQL 16 could not be run without Docker Desktop running).

---

## 8. Idempotency Concurrency Evidence
- **Code Verified:** `PostgresSandboxRepository.check_and_create_idempotent()` uses `session.begin_nested()` and catches `IntegrityError` on `uq_tenant_idempotency_key` to return the concurrent winner or raise `IdempotencyConflictException` (mapped to HTTP `409`).
- **Gap:** Concurrent multi-request race testing against live PostgreSQL 16 MVCC remains unverified until Docker PostgreSQL 16 is started.

---

## 9. Reconciler Lifecycle Evidence
- **Code & Test Evidence:** `SandboxReconciler.run_reconciliation()` opens its own `AsyncSession` via `db_manager.session_factory()`, commits state transitions (`FAILED`, `TERMINATED`), and rolls back on `asyncio.CancelledError`. Verified in `test_http_persistence_e2e.py::test_reconciler_persists_state_with_independent_db_session`.

---

## 10. Full Regression Results
- **Command:** `python -m pytest backend/tests -q`
- **Results:**
  - **Total:** 154 tests
  - **Passed:** 154
  - **Failed:** 0
  - **Skipped:** 0
  - **Warnings:** 136 (existing `datetime.utcnow()` deprecation warnings and short test HMAC key warning)
  - **Duration:** 9.55s
- **Formatting / Static Checks:** `ruff`, `mypy`, `flake8` are not installed in this Python 3.14 environment.

---

## 11. Commands & Actual Outputs

1. **Docker Preflight:**
   ```powershell
   docker info; docker compose version
   ```
   Output: `error during connect: Get "http://%2F%2F.%2Fpipe/dockerDesktopLinuxEngine/v1.51/info": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`

2. **Full Test Suite:**
   ```powershell
   python -m pytest backend/tests -q
   ```
   Output: `154 passed, 136 warnings in 9.55s`

---

## 12. Remaining Defects & Limitations
1. **Docker Desktop Offline:** Live PostgreSQL 16 migration (`alembic upgrade head`), real FastAPI process restart persistence, and live PostgreSQL 16 concurrency tests could not be executed.
2. **Alembic Drift (from initial audit):** `0001_initial_enterprise_schema.py` should be aligned with ORM models (`tenants.tier`, `tenant_memberships.status`, `users.full_name`, index names) before running against a fresh production PostgreSQL 16 database.

**Next Action:** Start Docker Desktop Linux Engine, run `docker compose up -d postgres`, execute `alembic upgrade head` and live PostgreSQL 16 HTTP restart tests before transitioning to M1B.
