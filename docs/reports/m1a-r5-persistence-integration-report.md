# ChaosEngine AI — M1A-R5 PostgreSQL Persistence Integration Report (DEF-002)

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R5 — Complete Persistence Integration (DEF-002)  
**Engineer:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  
**Status:** **IMPLEMENTATION COMPLETE; LIVE POSTGRESQL 16 EXECUTION BLOCKED BY DOCKER AVAILABILITY**  

---

## 1. Executive Summary

The HTTP routes (`backend/app/api/v1/sandboxes.py`, `backend/app/api/v1/topologies.py`), domain services (`SandboxService`, `TopologyService`), and `SandboxReconciler` have been refactored to use request-scoped `AsyncSession` dependency injection and repository abstractions (`PostgresSandboxRepository`, `PostgresTopologyRepository`, `PostgresAuditLogRepository`).

- **In-Process / File-Backed SQLAlchemy Verification:** **154 / 154 tests passing** (including end-to-end HTTP restart persistence, idempotency conflict detection, topology versioning, audit logging, cross-tenant HTTP isolation, and reconciler session lifecycle).
- **Live PostgreSQL 16 Verification:** **Blocked** on this host because Docker Desktop Linux Engine is not running (`open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified`) and local PostgreSQL 18 credentials are not configured. Per strict reporting rules, SQLite tests are **not** claimed as live PostgreSQL 16 verification.

---

## 2. Files Created & Modified

- **Created:** [backend/app/repositories/providers.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/repositories/providers.py) — Centralized `get_optional_db_session()`, `get_sandbox_repository()`, `get_topology_repository()`, and `get_audit_repository()` FastAPI dependencies.
- **Modified:** [backend/app/repositories/sandbox_repository.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/repositories/sandbox_repository.py) — Added `list_all_for_reconciliation()`, `topology_id` persistence in `update()`, savepoint-protected `IntegrityError` handling in `check_and_create_idempotent()`, and configurable stores on `InMemorySandboxRepository`.
- **Modified:** [backend/app/repositories/topology_repository.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/repositories/topology_repository.py) & [audit_repository.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/repositories/audit_repository.py) — Added configurable store support for explicit in-memory adapters.
- **Modified:** [backend/app/domains/sandbox/service.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/domains/sandbox/service.py) — Removed all operational reads/writes to `_SANDBOX_DB`, `_IDEMPOTENCY_CACHE`, and `_AUDIT_LOGS`; added `*_async` repository-backed methods; updated `_provision_workflow` to open its own independent `AsyncSession` via `db_manager.session_factory()`.
- **Modified:** [backend/app/domains/topology/service.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/domains/topology/service.py) — Removed all operational reads/writes to `_TOPOLOGY_DB`, `_TOPOLOGY_VERSIONS`, `_SANDBOX_DB`, and `_AUDIT_LOGS`; added `*_async` repository-backed methods and repository-backed `deploy_topology_to_sandbox()`.
- **Modified:** [backend/app/domains/sandbox/reconciler.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/domains/sandbox/reconciler.py) — Reconciler now opens its own independent `AsyncSession` (`db_manager.session_factory()`), persists `FAILED`/`TERMINATED` transitions via `PostgresSandboxRepository`, and handles `asyncio.CancelledError` cleanly.
- **Modified:** [backend/app/api/v1/sandboxes.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/api/v1/sandboxes.py) & [topologies.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/api/v1/topologies.py) — Wired `Depends(get_sandbox_service_dep)` and `Depends(get_topology_service_dep)` into every endpoint and mapped `IdempotencyConflictException` to HTTP `409 Conflict`.
- **Modified:** [backend/tests/conftest.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/tests/conftest.py) — Cleans `_IN_MEMORY_IDEMPOTENCY_STORE` between test runs.
- **Created:** [backend/tests/test_http_persistence_e2e.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/tests/test_http_persistence_e2e.py) — End-to-end HTTP persistence, restart, idempotency, topology versioning, audit, cross-tenant isolation, and reconciler tests.
- **Created:** [docs/reports/m1a-r5-implementation-plan.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-r5-implementation-plan.md) — Preflight dependency map and transaction boundary plan.

---

## 3. Route-to-Repository Flows & Transaction Boundaries

1. **Request-Scoped Session:** `get_optional_db_session()` yields a single `AsyncSession` per HTTP request when `PERSISTENCE_BACKEND == "database"`. All repositories injected into that request (`sandbox_repo`, `topology_repo`, `audit_repo`) share that exact `AsyncSession`, committing on success and rolling back on exception.
2. **Background Provisioning:** `_provision_workflow()` never retains the HTTP request session; it opens its own `async with db_manager.session_factory() as session:` with `PostgresSandboxRepository` and `PostgresAuditLogRepository`.
3. **Reconciler Watchdog:** `SandboxReconciler.run_reconciliation()` opens its own `AsyncSession`, persists stuck/expired transitions, and rolls back gracefully on `asyncio.CancelledError` or exception.

---

## 4. Global In-Memory State Audit (`backend/app/`)

Command: `Get-ChildItem -Path backend/app -Recurse -Filter "*.py" | Select-String "_SANDBOX_DB|_IDEMPOTENCY_CACHE|_TOPOLOGY_DB|_AUDIT_LOGS"`

- `_IDEMPOTENCY_CACHE`: Defined only in `sandbox/service.py:45` for legacy test imports; **0 operational reads or writes** anywhere in `backend/app/`.
- `_SANDBOX_DB`, `_TOPOLOGY_DB`, `_AUDIT_LOGS`: Used **only** inside the explicit non-production `in_memory` adapter providers (`providers.py`, `InMemory*Repository` defaults). Production HTTP routes and PostgreSQL mode never read or write these globals.

---

## 5. Verification Results & Exact Commands

1. **End-to-End HTTP Persistence & Reconciler Suite (File-Backed SQLite):**
   - Command: `python -m pytest backend/tests/test_http_persistence_e2e.py -v`
   - Result: **2 passed in 0.65s**
2. **Full Backend Regression Suite:**
   - Command: `python -m pytest backend/tests -q`
   - Result: **154 passed, 136 warnings in 12.81s**
3. **Live PostgreSQL 16 Docker Integration:**
   - Command: `docker info`
   - Result: `error during connect: Get "http://%2F%2F.%2Fpipe/dockerDesktopLinuxEngine/v1.51/info": open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`
   - Status: **BLOCKED** — Live PostgreSQL 16 execution (Section 12 steps 1–17) must be run once Docker Desktop / PostgreSQL 16 is started.
4. **Static Checks:** `ruff`, `mypy`, `flake8` are not installed in this environment.

---

## 6. Next Steps Before M1B
1. Start Docker Desktop (`docker compose up -d postgres`) and run `alembic upgrade head` + live PostgreSQL 16 HTTP restart verification (Section 12).
2. Perform independent acceptance review of M1A-R5 before beginning M1B (Toxiproxy).
