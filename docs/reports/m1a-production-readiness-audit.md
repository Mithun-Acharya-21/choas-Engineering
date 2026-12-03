# ChaosEngine AI — Milestone M1A Production Readiness Audit

**Repository:** `choas-Engineering-platform`  
**Milestone Audited:** M1A — Enterprise Persistence Foundation  
**Auditor:** Senior Backend Infrastructure & Platform SRE Engineer  
**Audit Date:** November 28, 2026  
**Audit Classification:** READ-ONLY INDEPENDENT AUDIT  

> **M1A-R3 Remediation Addendum (Nov 28, 2026):** **DEF-001** (async pool class) and **DEF-004** (production persistence enforcement) have been **FIXED AND VERIFIED** (see [m1a-r3-remediation-report.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-r3-remediation-report.md)). **DEF-002** and **DEF-003** remain **UNRESOLVED**; M1A is not yet production ready.  

> **M1A-R4 Remediation Addendum (Nov 28, 2026):** **DEF-003** (tenant identity spoofing via `X-Tenant-ID`) has been **FIXED AND VERIFIED** (see [m1a-r4-tenant-security-remediation.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-r4-tenant-security-remediation.md)). **DEF-002** remains **UNRESOLVED**; M1A is not yet complete.  

> **M1A-R5 Remediation Addendum (Nov 28, 2026):** **DEF-002** implementation is **COMPLETE** (routes, services, idempotency, audit logging, and reconciler wired to request-scoped `AsyncSession` and repositories; 154/154 tests passing against file-backed SQLite/in-memory). **Live PostgreSQL 16 verification remains BLOCKED** by Docker Desktop availability on this host (see [m1a-r5-persistence-integration-report.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-r5-persistence-integration-report.md)).  

---

## 1. Executive Verdict: FAIL (Not Production Ready)

| Metric | Evaluation | Status |
| :--- | :--- | :--- |
| **Architectural Design & Repositories** | Relational models and repository abstractions created | **PASS** |
| **Async Engine & Connection Pooling** | `poolclass=QueuePool` causes fatal `ArgumentError` on async engines | **FAIL (CRITICAL)** |
| **API Layer Integration** | API routes still write/read exclusively from global in-memory dictionaries | **FAIL (CRITICAL)** |
| **Multi-Tenant Isolation** | Unauthenticated `X-Tenant-ID` header overrides JWT tenant scoping | **FAIL (HIGH)** |
| **Production Enforcement** | `PERSISTENCE_BACKEND=in_memory` does not block production startup | **FAIL (HIGH)** |
| **Alembic Schema Parity** | Schema drift detected between `0001_initial_enterprise_schema.py` and ORM | **FAIL (MEDIUM)** |
| **Idempotency Hash Verification** | SHA-256 payload check implemented in repository but omitted from service | **FAIL (MEDIUM)** |
| **Audit Log Immutability** | Enforced only at application interface level; no database triggers/rules | **CONDITIONAL PASS (LOW)** |
| **Regression Test Suite** | 121 tests pass, but API tests only validate in-memory state | **CONDITIONAL PASS** |

**Summary Verdict:** While Milestone M1A introduced well-structured SQLAlchemy 2.0 models, Alembic migrations, and repository abstractions in `backend/app/repositories/`, the implementation suffers from two critical blockers:
1. **Engine Crash on Postgres:** `DatabaseManager.initialize()` passes `"poolclass": QueuePool` to `create_async_engine()`, which immediately crashes with `sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine` when connecting to PostgreSQL.
2. **Disconnected HTTP Layer:** The actual FastAPI routers (`/api/v1/sandboxes`, `/api/v1/topologies`) and domain services (`SandboxService`, `TopologyService`, `SandboxReconciler`) were never wired to the database session. They remain hardcoded to in-memory global state (`_SANDBOX_DB`, `_IDEMPOTENCY_CACHE`, `_TOPOLOGY_DB`, `_AUDIT_LOGS`). Any restart wipes all API-created state.

---

## 2. Actual Database Engine and Pool Configuration

### Inspection of `backend/app/core/database.py`

#### A. Engine Construction
In `backend/app/core/database.py`, lines 94–105:
```python
else:
    # Production PostgreSQL with asyncpg connection pooling
    engine_kwargs.update({
        "poolclass": QueuePool,
        "pool_size": settings.DATABASE_POOL_SIZE,
        "max_overflow": settings.DATABASE_MAX_OVERFLOW,
        "pool_timeout": min(settings.DATABASE_POOL_TIMEOUT, 3),
        "pool_recycle": settings.DATABASE_POOL_RECYCLE,
        "pool_pre_ping": True,
        "connect_args": {"timeout": 2},
    })

self._engine = create_async_engine(db_url, **engine_kwargs)
```

#### B. Defect: Incompatible Pool Class with AsyncIO Engine
SQLAlchemy's `create_async_engine` requires async-adapted pools (such as `AsyncAdaptedQueuePool` or `NullPool`). Passing synchronous `QueuePool` raises a fatal `ArgumentError`:
```
sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine (Background on this error at: https://sqlalche.me/e/20/pcls)
```
- **Actual Runtime Pool Class:** Never instantiated for PostgreSQL; it raises `ArgumentError` immediately before pool creation.
- **Expected Runtime Pool Class:** `AsyncAdaptedQueuePool`. Omitting `"poolclass"` allows `create_async_engine` to configure `AsyncAdaptedQueuePool` automatically using `pool_size` and `max_overflow`.

#### C. Socket Reachability Probing Risks (`_is_host_reachable`)
The function `_is_host_reachable(host, port, timeout=0.3)` uses raw synchronous socket probes:
1. **Misleading Readiness:** Probing a TCP socket only verifies that a port is open. It does not authenticate credentials, verify database existence, or check connection limits.
2. **False Negatives under VPC Latency:** A 300ms timeout is insufficient for cloud VPC networks or loaded Kubernetes DNS CoreDNS lookups, risking premature aborts during transient delays.
3. **Connection Churn:** Rapid TCP SYN-FIN probes without completing the Postgres handshake trigger `incomplete startup packet` warnings in PostgreSQL server logs.

---

## 3. Production Persistence Enforcement Verification

### Test 1: `APP_ENV=production` with `PERSISTENCE_BACKEND=in_memory`
- **Requirement:** Application startup must fail. Silent fallback to memory in production is prohibited.
- **Code Inspection (`backend/app/core/database.py` lines 60–63):**
  ```python
  if settings.PERSISTENCE_BACKEND == "in_memory":
      logger.info("PERSISTENCE_BACKEND is set to 'in_memory'. Skipping external database initialization.")
      return
  ```
- **Test Executed:**
  ```python
  settings.APP_ENV = "production"
  settings.PERSISTENCE_BACKEND = "in_memory"
  await db_manager.initialize()
  ```
- **Actual Outcome:** Exited with code 0 (`DID IT START? False ENGINE: None`). The application skipped database initialization without raising an error.
- **Finding:** **FAIL (HIGH)**. `db_manager.initialize()` does not enforce `if settings.APP_ENV == "production"` when `PERSISTENCE_BACKEND == "in_memory"`.

### Test 2: `APP_ENV=production` with `PERSISTENCE_BACKEND=memory`
- **Test Executed:**
  ```python
  settings.APP_ENV = "production"
  settings.PERSISTENCE_BACKEND = "memory"
  await db_manager.initialize()
  ```
- **Actual Outcome:** Crashed with `sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine` because `PERSISTENCE_BACKEND == "memory"` does not match the exact string `"in_memory"`.

### Test 3: Production with PostgreSQL Unavailable
- **Test Executed:**
  ```python
  settings.APP_ENV = "production"
  settings.PERSISTENCE_BACKEND = "database"
  await db_manager.initialize("postgresql+asyncpg://postgres:postgres@127.0.0.1:59999/chaosengine")
  ```
- **Actual Outcome:** Raised `RuntimeError: Production startup halted: Database connection failed at 127.0.0.1:59999.` (**PASS** for unreachable port).

---

## 4. Idempotency Correctness & Transaction Boundaries

### A. Model and Database Constraints
`IdempotencyRecordModel` in `backend/app/db/models/idempotency.py` correctly declares:
```python
UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_idempotency_key")
```
- Composite uniqueness on `(tenant_id, idempotency_key)` is enforced at the database level.
- SHA-256 request payload hash column `request_hash: Mapped[str] = mapped_column(String(64))` is present.

### B. Repository vs Service Implementation Disconnect
1. **`PostgresSandboxRepository.check_and_create_idempotent`:**
   - Compares existing `request_hash` with incoming `request_hash`.
   - Raises `IdempotencyConflictException` if the payload hash differs.
   - Atomically inserts `IdempotencyRecordModel` and `SandboxModel` in the same `session.flush()`.
2. **`SandboxService.create_sandbox`:**
   - Lines 126–134 in `backend/app/domains/sandbox/service.py`:
     ```python
     if idempotency_key:
         cache_key = f"{tenant_id}:{idempotency_key}"
         if cache_key in _IDEMPOTENCY_CACHE:
             existing_id = _IDEMPOTENCY_CACHE[cache_key]
             if existing_id in _SANDBOX_DB:
                 return _SANDBOX_DB[existing_id]
     ```
   - **Flaw:** Only checks key existence in memory. It computes no SHA-256 payload hash and returns the cached sandbox even if the caller passes a mutated request payload.
   - **Race Condition:** Two concurrent HTTP requests with the same key both miss `_IDEMPOTENCY_CACHE` and spawn duplicate Kubernetes provisioning workflows.

---

## 5. Multi-Tenant Isolation & Authentication Findings

### A. Critical Security Vulnerability: Header-Based Tenant Spoofing
Inspection of `backend/app/domains/auth/dependencies.py` line 56:
```python
# Honor X-Tenant-ID header if provided and valid, otherwise use JWT tenant_id
active_tenant_str = x_tenant_id or jwt_tenant_id_str or "c1f7b0f6-9304-4c57-897e-d309085ec617"
```

### B. Spoofing Reproduction
An authenticated caller with a valid JWT issued for Tenant A sends `X-Tenant-ID: <Tenant B's UUID>`:
```python
token_a = create_access_token(user_id=str(user_a), tenant_id=str(tenant_a), role='Engineer', email='hacker@tenant-a.com')
resp = client.get('/api/v1/topologies', headers={
    'Authorization': f'Bearer {token_a}',
    'X-Tenant-ID': str(tenant_b)
})
```
- **Result:** `get_current_user` returned `AuthContext(tenant_id=tenant_b)`.
- **Finding:** **FAIL (HIGH)**. Any authenticated user can access another tenant's resources simply by passing an HTTP header. The application does not check `tenant_memberships` in the database to verify whether the user belongs to the requested tenant.
- **Hardcoded Fallback:** If neither `x_tenant_id` nor `jwt_tenant_id_str` is provided, the system defaults to `"c1f7b0f6-9304-4c57-897e-d309085ec617"`.

---

## 6. Restart Persistence Evidence

### A. Repository-Level Persistence: PASS
In `backend/tests/test_persistence.py::test_application_restart_persistence`:
1. SQLite DB file created on disk.
2. Session 1 writes Tenant and Sandbox, then commits and disposes engine.
3. Session 2 creates new engine against the file and retrieves records with matching IDs.
- **Result:** PASS. The SQLAlchemy ORM models and repository mapping work when invoked directly.

### B. HTTP API-Level Persistence: FAIL
When evaluating the actual application via HTTP API:
1. `POST /api/v1/sandboxes` provisions a sandbox.
2. The record is written to `_SANDBOX_DB[id]`.
3. It is NOT written to PostgreSQL or SQLite.
4. Restarting the process empties `_SANDBOX_DB`, destroying all API-created state.

---

## 7. Migration and Schema Parity Findings

### `alembic check` Drift Analysis
Running `alembic check` against `Base.metadata` revealed substantial schema divergence:

| Table | Migration (`0001_initial_enterprise_schema.py`) | ORM Model (`backend/app/db/models/`) | Status |
| :--- | :--- | :--- | :--- |
| `tenants` | Missing `tier` column | Has `tier = mapped_column(String(32))` | **Drift** |
| `tenants` | `name: VARCHAR(128)` | `name: String(255)` | **Drift** |
| `users` | `name: VARCHAR(128)` | `full_name: String(255)`, `hashed_password` | **Drift** |
| `tenant_memberships`| Missing `status` column | Has `status = mapped_column(String(32))` | **Drift** |
| `tenant_memberships`| `ix_memberships_tenant_id` | `ix_tenant_memberships_tenant_id` | **Drift** |
| `sandboxes` | `k8s_namespace: VARCHAR(63)` | `k8s_namespace: String(64)` | **Drift** |
| `sandboxes` | Missing `ix_sandboxes_idempotency_key` | Has index on `idempotency_key` | **Drift** |
| `sandboxes` | Declares composite indexes | ORM lacks `__table_args__` composite indexes | **Drift** |
| `topologies` | `name: VARCHAR(64)` | `name: String(128)` | **Drift** |

---

## 8. Audit Log Integrity Findings

1. **Application-Level Immutability:** `IAuditLogRepository` and `PostgresAuditLogRepository` define only `append()` and `list_by_tenant()`. There are no `update` or `delete` methods.
2. **Database-Level Immutability:** **NOT ENFORCED**. There are no PostgreSQL database triggers (e.g. `BEFORE UPDATE OR DELETE ON audit_logs FOR EACH ROW EXECUTE FUNCTION reject_mutation()`) or table permission revocations. Any database user with write permissions can mutate or truncate `audit_logs`.
3. **Data Hygiene:** Audit event details contain safe metadata (`namespace`, `workloads`, `ttl_hours`). No bearer tokens, passwords, or secret keys are logged.
4. **Operation Correlation:** Failures in `_provision_workflow` write `SANDBOX_FAILED`, and successes write `SANDBOX_PROVISIONED`.

---

## 9. API Regression Results

Executing `python -m pytest backend/tests`:
- **Results:** 121 passed, 0 failed in 8.50s.
- **Caveat:** The 107 domain tests pass because `backend/tests/conftest.py` sets `settings.PERSISTENCE_BACKEND = "in_memory"` on line 15, and the API routes do not use the database engine.

---

## 10. Exact Commands Executed and Outputs

### A. Runtime Pool Class Test
```powershell
python -c "from sqlalchemy.ext.asyncio import create_async_engine; from sqlalchemy.pool import QueuePool; e = create_async_engine('postgresql+asyncpg://user:pass@localhost/db', poolclass=QueuePool);"
```
**Output:**
```
sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine (Background on this error at: https://sqlalche.me/e/20/pcls)
```

### B. Production Memory Backend Enforcement Test
```powershell
python -c "import asyncio; from backend.app.core.config import settings; from backend.app.core.database import db_manager; settings.APP_ENV = 'production'; settings.PERSISTENCE_BACKEND = 'in_memory'; asyncio.run(db_manager.initialize()); print('DID IT START?', db_manager.is_connected, 'ENGINE:', db_manager._engine)"
```
**Output:**
```
DID IT START? False ENGINE: None
```

### C. Tenant Header Spoofing Test
```powershell
python -c "from backend.app.domains.auth.dependencies import get_current_user; from fastapi.security import HTTPAuthorizationCredentials; from backend.app.core.security import create_access_token; from uuid import uuid4; import asyncio; token = create_access_token(user_id=str(uuid4()), tenant_id=str(uuid4()), role='Engineer', email='u@test.com'); target = uuid4(); creds = HTTPAuthorizationCredentials(scheme='Bearer', credentials=token); ctx = asyncio.run(get_current_user(credentials=creds, x_tenant_id=str(target))); print('RESOLVED TENANT ID:', ctx.tenant_id); print('MATCHES TARGET:', ctx.tenant_id == target)"
```
**Output:**
```
RESOLVED TENANT ID: a0147375-aed6-4e39-8dd0-39961e53d92b
MATCHES TARGET: True
```

### D. Alembic Schema Drift Check
```powershell
python -c "import os; os.environ['DATABASE_URL']='sqlite+aiosqlite:///backend/test_check.db'; from alembic.config import Config; from alembic import command; cfg = Config('backend/alembic.ini'); command.upgrade(cfg, 'head'); command.check(cfg);"
```
**Output:**
```
Target database is not up to date.
Detected added column 'tenants.tier'
Detected added column 'tenant_memberships.status'
Detected added column 'users.full_name'
Detected removed column 'users.name'
```

---

## 11. Defect Classification

| ID | Severity | File / Component | Defect Description |
| :--- | :--- | :--- | :--- |
| **DEF-001** | **CRITICAL** | `backend/app/core/database.py:96` | Passing `poolclass=QueuePool` to `create_async_engine()` crashes on PostgreSQL with `sqlalchemy.exc.ArgumentError`. |
| **DEF-002** | **CRITICAL** | `backend/app/api/v1/sandboxes.py`, `topologies.py` | API endpoints and domain services are not wired to repositories; all API mutations remain in in-memory dictionaries. |
| **DEF-003** | **HIGH** | `backend/app/domains/auth/dependencies.py:56` | `X-Tenant-ID` header overrides JWT tenant scoping without database membership validation. |
| **DEF-004** | **HIGH** | `backend/app/core/database.py:60` | `PERSISTENCE_BACKEND="in_memory"` does not fail startup when `APP_ENV="production"`. |
| **DEF-005** | **MEDIUM** | `backend/alembic/versions/0001_initial_enterprise_schema.py` | Schema drift detected against ORM models (`tier`, `full_name`, `status`, column sizes). |
| **DEF-006** | **MEDIUM** | `backend/app/domains/sandbox/service.py:126` | Service layer idempotency does not verify SHA-256 payload hash, allowing mutated payloads on cached keys. |
| **DEF-007** | **LOW** | `backend/app/db/models/audit.py` | Audit log immutability is application-level only; no database trigger/rule blocks SQL `UPDATE` or `DELETE`. |
| **DEF-008** | **LOW** | `backend/app/core/database.py:21` | `_is_host_reachable` 300ms socket probe risks false negatives under network latency. |

---

## 12. Recommended Remediation Order

1. **Remediation 1 (Database Engine):** In `backend/app/core/database.py`, remove `"poolclass": QueuePool` or import and use `AsyncAdaptedQueuePool`.
2. **Remediation 2 (Production Safety Gate):** In `backend/app/core/database.py`, enforce:
   ```python
   if settings.APP_ENV == "production" and settings.PERSISTENCE_BACKEND != "database":
       raise RuntimeError("Production environment requires PERSISTENCE_BACKEND='database'.")
   ```
3. **Remediation 3 (Tenant Boundary Security):** In `backend/app/domains/auth/dependencies.py`, remove arbitrary `x_tenant_id` override or validate user membership against the database before switching tenant context.
4. **Remediation 4 (Service & Route Wiring):**
   - Inject `get_db_session` dependency in `/sandboxes` and `/topologies` routes.
   - Refactor `SandboxService` and `TopologyService` methods to persist and query through `self.repo` instead of `_SANDBOX_DB` and `_TOPOLOGY_DB`.
5. **Remediation 5 (Schema Parity):** Update `backend/alembic/versions/0001_initial_enterprise_schema.py` and ORM models so `alembic check` reports zero drift.
6. **Remediation 6 (Service-Level Idempotency Hashing):** Ensure `SandboxService.create_sandbox` delegates idempotency checking to `repo.check_and_create_idempotent()`.
7. **Remediation 7 (Audit Immutability):** Add a PostgreSQL trigger in a migration script rejecting updates/deletions on `audit_logs`.
8. **Remediation 8 (Socket Probe):** Increase socket probe timeout to 2.0s or rely on `pool_pre_ping=True` and connection retry logic.

---

## Conclusion & Awaiting Approval

The M1A Enterprise Persistence Foundation successfully implements the necessary relational models and repository abstractions, but is **NOT production ready** due to the fatal `QueuePool` engine argument error, unwired HTTP routes, and tenant header spoofing.

In accordance with audit constraints, **no production code has been modified**. The findings are fully documented in [docs/reports/m1a-production-readiness-audit.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-production-readiness-audit.md). Awaiting user approval to proceed with remediation.
