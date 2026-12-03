# ChaosEngine AI — M1A-R3 Remediation Report (DEF-001 & DEF-004)

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R3 — Critical Engine & Production Guardrail Remediation  
**Engineer:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

---

## 1. Defect Remediation Summary

| Defect ID | Severity | Status After M1A-R3 | Notes |
| :--- | :--- | :--- | :--- |
| **DEF-001** | CRITICAL | **FIXED AND VERIFIED** | Replaced synchronous `QueuePool` with `AsyncAdaptedQueuePool`; added connection-failure engine disposal. |
| **DEF-004** | HIGH | **FIXED AND VERIFIED** | Centralized `validate_persistence_configuration()` across `Settings`, `DatabaseManager.initialize()`, and FastAPI `lifespan`. |
| **DEF-002** | CRITICAL | **UNRESOLVED** | Out of scope for M1A-R3. HTTP routes and domain services remain backed by in-memory globals. |
| **DEF-003** | HIGH | **UNRESOLVED** | Out of scope for M1A-R3. `X-Tenant-ID` header override in `dependencies.py` remains untouched. |

---

## 2. Files Changed

- **Modified:** [backend/app/core/config.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/core/config.py) — Added `validate_persistence_configuration()` and `Settings._validate_persistence_on_load` model validator.
- **Modified:** [backend/app/core/database.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/app/core/database.py) — Replaced `QueuePool` with `AsyncAdaptedQueuePool`, preserved `DATABASE_POOL_TIMEOUT`, enforced `validate_persistence_configuration()`, and added engine disposal on failed connection attempts.
- **Created:** [backend/tests/test_database_and_config.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/tests/test_database_and_config.py) — 17 focused tests covering async pool runtime class, pool configuration, connection-failure disposal, and all environment/backend combinations.
- **Updated:** [docs/reports/m1a-production-readiness-audit.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-production-readiness-audit.md) — Added M1A-R3 remediation status addendum while preserving all historical audit evidence.

---

## 3. Root Cause & Implementation Details

### DEF-001: SQLAlchemy Async Engine Pool Incompatibility
- **Root Cause:** `DatabaseManager.initialize()` in `backend/app/core/database.py` passed `"poolclass": QueuePool` to `create_async_engine()`. In SQLAlchemy 2.0 (`2.0.47` installed), `QueuePool` is synchronous-only and raises `sqlalchemy.exc.ArgumentError: Pool class QueuePool cannot be used with asyncio engine`. Additionally, if `create_async_engine()` succeeded and `self._engine.connect()` failed (e.g., bad credentials), `self._engine` was not disposed.
- **Fix Implemented:**
  - Replaced `QueuePool` with `AsyncAdaptedQueuePool` imported from `sqlalchemy.pool`.
  - Applied `pool_size=settings.DATABASE_POOL_SIZE`, `max_overflow=settings.DATABASE_MAX_OVERFLOW`, `pool_timeout=settings.DATABASE_POOL_TIMEOUT`, `pool_recycle=settings.DATABASE_POOL_RECYCLE`, and `pool_pre_ping=True`.
  - On `self._engine.connect()` exception, `await self._engine.dispose()` is now called and `self._engine` / `self._session_factory` are reset to `None`.

### DEF-004: Silent Production Fallback to In-Memory Persistence
- **Root Cause:** `DatabaseManager.initialize()` only checked `if settings.PERSISTENCE_BACKEND == "in_memory": return`, without checking `settings.APP_ENV == "production"` or rejecting `"memory"`, empty `DATABASE_URL`, or SQLite URLs in production.
- **Fix Implemented:**
  - Added `validate_persistence_configuration(app_env, persistence_backend, database_url)` in `backend/app/core/config.py`.
  - Production (`APP_ENV=production`) now raises `RuntimeError` for `"in_memory"`, `"memory"`, unknown backends, empty/missing `DATABASE_URL`, and `sqlite` URLs.
  - Enforced both at `Settings` validation (`@model_validator(mode="after")`) and at startup inside `DatabaseManager.initialize()` (called by FastAPI `lifespan`).
  - Non-production environments (`development`, `testing`) may use `in_memory` / `memory` only when explicitly configured, and `database` mode never falls back to memory on connection failure.

---

## 4. Runtime Pool & Production Backend-Selection Evidence

### Runtime Pool Verification (SQLAlchemy 2.0.47 + asyncpg 0.32.0)
- **Pool Class:** `AsyncAdaptedQueuePool` (`isinstance(pool, AsyncAdaptedQueuePool) == True`).
- **Applied Settings Verified:** `pool.size() == 7`, `pool._max_overflow == 13`, `pool._timeout == 15`, `pool._recycle == 900`, `pool._pre_ping == True` (via `test_async_engine_uses_async_adapted_queue_pool_and_applies_config`).
- **Note on Live PostgreSQL 16:** Docker Desktop Linux engine is not running on this host and local PostgreSQL 18 credentials are not configured, so live end-to-end PostgreSQL 16 query execution remains unverified on a live server; engine construction and pool configuration were verified with `AsyncEngine.connect` mocked.

### Production Backend-Selection Matrix
| Environment | `PERSISTENCE_BACKEND` | `DATABASE_URL` | Observed Behavior | Status |
| :--- | :--- | :--- | :--- | :--- |
| `production` | `in_memory` | Postgres URL | Raises `RuntimeError("Production startup halted...")` | **PASS** |
| `production` | `memory` | Postgres URL | Raises `RuntimeError("Production startup halted...")` | **PASS** |
| `production` | `unknown` | Postgres URL | Raises `RuntimeError("Production startup halted...")` | **PASS** |
| `production` | `database` | `""` / `None` / `sqlite` | Raises `RuntimeError("Production startup halted...")` | **PASS** |
| `production` | `database` | Unreachable (`127.0.0.1:59999`) | Raises `RuntimeError("Production startup halted: Database connection failed...")` | **PASS** |
| `production` | `database` | Invalid credentials (mocked connect error) | Disposes engine (`dispose` awaited once) and raises `RuntimeError` | **PASS** |
| `development` | `in_memory` / `memory` | `""` | Allowed (`is_connected=False`, `_engine=None`) | **PASS** |
| `testing` | `in_memory` / `memory` | `""` | Allowed (`is_connected=False`, `_engine=None`) | **PASS** |
| `development` | `database` | Unreachable (`127.0.0.1:59999`) | `is_connected=False`; `settings.PERSISTENCE_BACKEND` remains `"database"` (no fallback) | **PASS** |

---

## 5. Exact Test Commands & Outputs

1. **Focused DEF-001 & DEF-004 Suite:**
   ```powershell
   python -m pytest backend/tests/test_database_and_config.py -v
   ```
   **Output:** `17 passed in 0.80s`

2. **Full Backend Regression Suite:**
   ```powershell
   python -m pytest backend/tests -q
   ```
   **Output:** `138 passed, 100 warnings in 12.97s`

3. **Static Checks:**
   `ruff`, `mypy`, and `flake8` are not installed in the Python 3.14 environment (`No module named ruff/mypy/flake8`).

---

## 6. Remaining Unresolved Defects

- **DEF-002 (CRITICAL — UNRESOLVED):** FastAPI routes (`/api/v1/sandboxes`, `/api/v1/topologies`), `SandboxService`, `TopologyService`, and `SandboxReconciler` still use in-memory globals (`_SANDBOX_DB`, `_IDEMPOTENCY_CACHE`, `_TOPOLOGY_DB`, `_AUDIT_LOGS`) instead of `get_db_session` and PostgreSQL repositories.
- **DEF-003 (HIGH — UNRESOLVED):** `get_current_user` in `backend/app/domains/auth/dependencies.py` still permits arbitrary `X-Tenant-ID` header overrides without verifying `tenant_memberships`.

**M1A is NOT yet complete.** Awaiting approval before proceeding to the next remediation phase (DEF-002 and DEF-003).
