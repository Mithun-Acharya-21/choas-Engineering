# ChaosEngine AI — Milestone M1A Remediation Acceptance Report (M1A-R2)

**Repository:** `choas-Engineering-platform`  
**Audit Type:** Independent Read-Only Remediation Acceptance Audit (M1A-R2)  
**Auditor:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

---

## Executive Verdict: **FAIL**

All four critical and high-severity defects identified in [m1a-production-readiness-audit.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-production-readiness-audit.md) remain **UNRESOLVED**. No remediation changes have been applied to the codebase, and no remediation artifacts (`docs/reports/m1a-remediation-plan.md`, `docs/reports/m1a-remediation-report.md`) exist in the repository.

| Defect ID | Severity | Summary | Final Status |
| :--- | :--- | :--- | :--- |
| **DEF-001** | CRITICAL | Async SQLAlchemy `QueuePool` incompatibility crashes on PostgreSQL | **UNRESOLVED** |
| **DEF-002** | CRITICAL | HTTP routes and domain services remain disconnected from PostgreSQL repositories | **UNRESOLVED** |
| **DEF-003** | HIGH | Arbitrary `X-Tenant-ID` header overrides JWT tenant scoping without membership check | **UNRESOLVED** |
| **DEF-004** | HIGH | Silent `PERSISTENCE_BACKEND=in_memory` startup allowed when `APP_ENV=production` | **UNRESOLVED** |

---

## 1. Remediation Evidence Inspection

- `docs/reports/m1a-production-readiness-audit.md`: **Present** (Verdict: `FAIL`).
- `docs/reports/m1a-remediation-plan.md`: **Missing** (not created).
- `docs/reports/m1a-remediation-report.md`: **Missing** (not created).
- `docs/engineering_decisions/ADR-database-persistence.md`: **Present** (documents target design, not remediation).

---

## 2. Defect-by-Defect Acceptance Verification

### DEF-001: Async SQLAlchemy Pool Incompatibility

- **Original Defect:** `DatabaseManager.initialize()` explicitly passes `"poolclass": QueuePool` to `create_async_engine()`, which SQLAlchemy 2.0 rejects for async engines.
- **Changed Files:** None.
- **Source-Code Evidence (`backend/app/core/database.py` lines 94–105):**
  ```python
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
- **Test Command:**
  ```powershell
  python -c "import asyncio; from unittest.mock import patch; from backend.app.core.database import DatabaseManager;
  async def verify():
      m = DatabaseManager()
      with patch('backend.app.core.database._is_host_reachable', return_value=True):
          await m.initialize('postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine')
  asyncio.run(verify())"
  ```
- **Actual Result:** Command exited with code `1`.
- **Runtime Evidence:**
  ```
  File "...\backend\app\core\database.py", line 105, in initialize
    self._engine = create_async_engine(db_url, **engine_kwargs)
  sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine (Background on this error at: https://sqlalche.me/e/20/pcls)
  ```
  Additionally, PostgreSQL 16 Docker container could not be started because the Docker Desktop Linux engine pipe (`//./pipe/dockerDesktopLinuxEngine`) is unavailable on this host, and the local Windows PostgreSQL 18 service on port 5432 rejected default `postgres` password credentials.
- **Final Status:** **UNRESOLVED**

---

### DEF-002: PostgreSQL Persistence Disconnected from HTTP Routes & Services

- **Original Defect:** FastAPI routes (`/api/v1/sandboxes`, `/api/v1/topologies`), domain services (`SandboxService`, `TopologyService`), and `SandboxReconciler` do not inject `get_db_session` or use `Postgres*Repository`; they continue to mutate process-local in-memory globals (`_SANDBOX_DB`, `_IDEMPOTENCY_CACHE`, `_TOPOLOGY_DB`, `_TOPOLOGY_VERSIONS`, `_AUDIT_LOGS`).
- **Changed Files:** None.
- **Source-Code Evidence:**
  - `backend/app/api/v1/sandboxes.py:26-27`: `_service = SandboxService()`, `_reconciler = SandboxReconciler(_service.k8s)` (module-level singleton without `Depends(get_db_session)`).
  - `backend/app/api/v1/topologies.py:28`: `_topology_service = TopologyService()` (module-level singleton without `Depends(get_db_session)`).
  - `backend/app/domains/sandbox/service.py:43-45, 74, 82, 129, 176`: Reads and writes `_SANDBOX_DB`, `_IDEMPOTENCY_CACHE`, `_AUDIT_LOGS`.
  - `backend/app/domains/topology/service.py:51, 111, 141, 156, 301`: Reads and writes `_TOPOLOGY_DB` and `_SANDBOX_DB`.
  - `backend/app/domains/sandbox/reconciler.py:16, 38, 60, 77`: Reads `_SANDBOX_DB` directly.
- **Test Command:**
  ```powershell
  Get-ChildItem -Path backend/app/api/v1 -Filter "*.py" | Select-String "get_db_session"
  ```
- **Actual Result:** Exit code `0` with **no output** (0 matches across all API v1 routers).
- **Runtime Evidence:**
  Earlier `TestClient(app)` POST to `/api/v1/sandboxes` returned `HTTP STATUS: 202` and wrote the created sandbox ID directly into `_SANDBOX_DB` (`Is in _SANDBOX_DB? True`). End-to-end PostgreSQL HTTP restart persistence could not pass because neither `get_db_session` nor PostgreSQL repositories are wired into the HTTP routes.
- **Final Status:** **UNRESOLVED**

---

### DEF-003: Tenant Identity Spoofing via `X-Tenant-ID`

- **Original Defect:** `get_current_user` allows any authenticated user to override their JWT `tenant_id` claim by passing an arbitrary `X-Tenant-ID` HTTP header, with no database membership validation.
- **Changed Files:** None.
- **Source-Code Evidence (`backend/app/domains/auth/dependencies.py` line 56):**
  ```python
  # Honor X-Tenant-ID header if provided and valid, otherwise use JWT tenant_id
  active_tenant_str = x_tenant_id or jwt_tenant_id_str or "c1f7b0f6-9304-4c57-897e-d309085ec617"
  ```
- **Test Command:**
  ```powershell
  python -c "import asyncio; from uuid import uuid4; from fastapi.security import HTTPAuthorizationCredentials; from backend.app.core.security import create_access_token; from backend.app.domains.auth.dependencies import get_current_user;
  tenant_a = uuid4(); tenant_b = uuid4(); user_a = uuid4();
  token_a = create_access_token(user_id=str(user_a), tenant_id=str(tenant_a), role='Engineer', email='a@test.com');
  creds = HTTPAuthorizationCredentials(scheme='Bearer', credentials=token_a);
  ctx = asyncio.run(get_current_user(credentials=creds, x_tenant_id=str(tenant_b)));
  print('JWT_TENANT:', tenant_a, 'RESOLVED_TENANT:', ctx.tenant_id, 'SPOOFED:', ctx.tenant_id == tenant_b)"
  ```
- **Actual Result:** Command exited with code `0`.
- **Runtime Evidence:**
  ```
  JWT_TENANT: 5ae4e908-7974-4c45-9907-409d8c753376 RESOLVED_TENANT: 2c86c515-2e0d-4101-94ae-fc72b6a0749b SPOOFED: True
  ```
- **Final Status:** **UNRESOLVED**

---

### DEF-004: Silent Production Fallback to In-Memory Persistence

- **Original Defect:** `DatabaseManager.initialize()` returns cleanly when `PERSISTENCE_BACKEND == "in_memory"` even when `APP_ENV == "production"`.
- **Changed Files:** None.
- **Source-Code Evidence (`backend/app/core/database.py` lines 60–62):**
  ```python
  if settings.PERSISTENCE_BACKEND == "in_memory":
      logger.info("PERSISTENCE_BACKEND is set to 'in_memory'. Skipping external database initialization.")
      return
  ```
- **Test Matrix & Actual Results:**

| Environment | Backend | Expected | Actual Result | Status |
| :--- | :--- | :--- | :--- | :--- |
| `production` | `in_memory` | Startup rejected | **Allowed** (`IS_CONNECTED: False`, exit 0) | **FAIL** |
| `production` | PostgreSQL unavailable (`127.0.0.1:59999`) | Startup rejected | Raised `RuntimeError` | PASS |
| `production` | Invalid credentials | Startup rejected | Crashes earlier on `ArgumentError` (`QueuePool`) | FAIL (blocked by DEF-001) |
| `development` | `in_memory` | Allowed | Allowed (`IS_CONNECTED: False`) | PASS |
| `testing` | `in_memory` | Allowed | Allowed (`IS_CONNECTED: False`) | PASS |
| `development` | PostgreSQL | Allowed when reachable | Crashes on `ArgumentError` (`QueuePool`) | FAIL (blocked by DEF-001) |

- **Test Command:**
  ```powershell
  python -c "import asyncio; from backend.app.core.config import settings; from backend.app.core.database import DatabaseManager;
  settings.APP_ENV = 'production'; settings.PERSISTENCE_BACKEND = 'in_memory';
  m = DatabaseManager();
  asyncio.run(m.initialize());
  print('PRODUCTION_IN_MEMORY_ALLOWED:', True, 'IS_CONNECTED:', m.is_connected)"
  ```
- **Runtime Evidence:**
  ```
  PRODUCTION_IN_MEMORY_ALLOWED: True IS_CONNECTED: False
  ```
- **Final Status:** **UNRESOLVED**

---

## 3. Regression Safety & Tooling Verification

- **Unit & Persistence Test Suite:**
  - Command: `python -m pytest backend/tests -q`
  - Result: `121 passed, 100 warnings in 9.63s`
  - Note: All 107 API/domain tests run with `settings.PERSISTENCE_BACKEND = "in_memory"` (set in `backend/tests/conftest.py:15`) against in-memory dictionaries, and the 14 persistence tests in `backend/tests/test_persistence.py` run against `sqlite+aiosqlite:///:memory:` / temp files rather than PostgreSQL 16.
- **Formatting / Linting / Type Checking:**
  - Command: `python -m ruff --version; python -m mypy --version; python -m flake8 --version`
  - Result: None of `ruff`, `mypy`, or `flake8` are installed in the Python environment (`No module named ...`).

---

## 4. Conclusion

All four defects (**DEF-001**, **DEF-002**, **DEF-003**, **DEF-004**) remain **UNRESOLVED**. The overall acceptance verdict is **FAIL**.

Per the audit rules, no production files were modified and M1B has not been started.
