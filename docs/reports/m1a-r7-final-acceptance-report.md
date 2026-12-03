# ChaosEngine AI — M1A-R7 Final Acceptance Report

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R7 — PostgreSQL 16 Environment Recovery & Final Acceptance  
**Engineer:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

> **M1A-R8 Schema Alignment Addendum (Nov 28, 2026):** Created migration [0002_align_schema_with_orm.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/alembic/versions/0002_align_schema_with_orm.py) (`0001` unmodified). Applied to live PostgreSQL 16.14; `alembic check` now passes with **zero remaining schema drift**, and all PostgreSQL repository operations (`Tenant`, `User`, `TenantMembership`, `Sandbox`, `Topology`, `TopologyVersion`, `Idempotency`, `AuditLog`) succeeded on PostgreSQL 16.14 (see [m1a-r8-schema-alignment-report.md](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/docs/reports/m1a-r8-schema-alignment-report.md)). Ready for final live HTTP + OS restart verification.  

---

## Final Verdict: **FAIL (Blocked by Alembic Migration Schema Defect on Live PostgreSQL 16)**

Live PostgreSQL 16.14 (`postgres:16-alpine` in `chaosengine-postgres`) was brought online and **DEF-001** (`AsyncAdaptedQueuePool` + real PostgreSQL 16 connection + disposal) was **FIXED AND VERIFIED**. However, running `alembic upgrade head` against PostgreSQL 16 exposed a **blocking schema defect** in `backend/alembic/versions/0001_initial_enterprise_schema.py`: the migration omits columns required by the SQLAlchemy ORM models (`tenants.tier`, `tenant_memberships.status`, `users.full_name`, `users.hashed_password`), causing `UndefinedColumnError` on database operations.

Per the strict rule (*"If a defect is discovered, document it and stop before making changes"*), verification was halted after capturing runtime evidence of the defect, without modifying production or migration files.

---

## 1. Docker & PostgreSQL 16 Environment Evidence

- **Container Status (`docker compose ps`):**
  ```
  NAME                   IMAGE                STATUS                        PORTS
  chaosengine-postgres   postgres:16-alpine   Up About a minute (healthy)   0.0.0.0:5432->5432/tcp, [::]:5432->5432/tcp
  ```
- **PostgreSQL 16 Version (`docker exec chaosengine-postgres psql -U postgres -d chaosengine -c "SELECT version();"`):**
  ```
  PostgreSQL 16.14 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit
  ```
- **Host Port 5432 Collision Observed:**
  - `netstat -ano | Select-String ":5432"` and `Get-Process -Id 7996, 8260` showed Windows `postgresql-x64-18` (PID `7996`) and `com.docker.backend` (PID `8260`) both bound to port `5432`, causing host connections to `localhost:5432` to route to Windows PostgreSQL 18 (`InvalidPasswordError`).
  - A loopback-only proxy container (`pg16-loopback-proxy` on `127.0.0.1:5433 -> chaosengine-postgres:5432`) was used to connect host Python/Alembic directly to `chaosengine-postgres` (`PostgreSQL 16.14`) without modifying `docker-compose.yml` or deleting `choas-engineering-platform_postgres_data`.

---

## 2. Migration Verification (`alembic upgrade head` & `alembic check`)

- **Command:** `$env:DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine"; python -m alembic -c backend/alembic.ini upgrade head; python -m alembic -c backend/alembic.ini current`
  - **Result:** `Running upgrade -> 0001, Initial enterprise persistence schema` / `0001 (head)`. Created 9 tables (`alembic_version`, `audit_logs`, `idempotency_records`, `sandboxes`, `tenant_memberships`, `tenants`, `topologies`, `topology_versions`, `users`), 34 indexes, and 20 constraints.
- **Schema Parity Check (`alembic check` against PostgreSQL 16):**
  - **Result:** Exit code `1` — **Schema Drift Detected**:
    - `tenants`: missing `tier` (`String(32)`); `name` is `VARCHAR(128)` vs ORM `String(255)`.
    - `tenant_memberships`: missing `status` (`String(32)`).
    - `users`: missing `hashed_password` and `full_name`; migration created `name` (`VARCHAR(128)`) instead.
    - `sandboxes`: `k8s_namespace` is `VARCHAR(63)` vs ORM `String(64)`; missing `ix_sandboxes_idempotency_key`.
    - `topologies`: `name` is `VARCHAR(64)` vs ORM `String(128)`.
- **Runtime Impact Reproduced:**
  - Command: `PostgresTenantRepository(s).create_tenant('test-slug', 'Test Tenant')` against PostgreSQL 16.
  - Output: `MIGRATION_DEFECT_ERROR: ProgrammingError (sqlalchemy.dialects.postgresql.asyncpg.ProgrammingError) <class 'asyncpg.exceptions.UndefinedColumnError'>: column tenants.tier does not exist`

---

## 3. DEF-001 Runtime Pool Verification (Live PostgreSQL 16)

- **Command:**
  ```powershell
  python -c "import asyncio; from backend.app.core.config import settings; from backend.app.core.database import DatabaseManager;
  settings.APP_ENV = 'production'; settings.PERSISTENCE_BACKEND = 'database';
  async def chk():
      m = DatabaseManager()
      await m.initialize('postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine')
      print('IS_CONNECTED:', m.is_connected)
      print('POOL_CLASS:', type(m.engine.pool).__name__)
      print('POOL_SIZE:', m.engine.pool.size(), 'MAX_OVERFLOW:', m.engine.pool._max_overflow, 'TIMEOUT:', m.engine.pool._timeout, 'RECYCLE:', m.engine.pool._recycle, 'PRE_PING:', m.engine.pool._pre_ping)
      async with m.session_factory() as s:
          from sqlalchemy import text
          res = await s.execute(text('SELECT version()'))
          print('DB_VERSION:', res.scalar())
      await m.dispose()
      print('DISPOSED_CONNECTED:', m.is_connected, 'ENGINE:', m._engine)
  asyncio.run(chk())"
  ```
- **Actual Output:**
  ```
  IS_CONNECTED: True
  POOL_CLASS: AsyncAdaptedQueuePool
  POOL_SIZE: 10 MAX_OVERFLOW: 20 TIMEOUT: 30 RECYCLE: 1800 PRE_PING: True
  DB_VERSION: PostgreSQL 16.14 on x86_64-pc-linux-musl, compiled by gcc (Alpine 15.2.0) 15.2.0, 64-bit
  DISPOSED_CONNECTED: False ENGINE: None
  ```
- **Status:** **DEF-001 is FIXED AND VERIFIED** on live PostgreSQL 16.

---

## 4. Halted Phases (Blocked by Migration Schema Defect)

Because `tenants.tier`, `tenant_memberships.status`, `users.full_name`, and `users.hashed_password` do not exist in the Alembic-migrated PostgreSQL 16 database, Phases 5–7 (live HTTP persistence, real FastAPI process restart, concurrency, and cross-tenant HTTP verification on PostgreSQL 16) were halted per the defect-discovery rule.

---

## 5. Required Remediation Before Re-Running M1A-R7

1. **Add Alembic Migration `0002` (or align `0001` before fresh DB init):** Align `tenants.tier`, `tenant_memberships.status`, `users.full_name`, `users.hashed_password`, column lengths, and indexes with `backend/app/db/models/` so `alembic check` passes cleanly against PostgreSQL 16.
2. **Resolve Port 5432 Host Conflict:** Stop the local Windows `postgresql-x64-18` service (or configure a non-conflicting host port in `docker-compose.yml`) so `localhost:5432` routes directly to `chaosengine-postgres` (`PostgreSQL 16.14`).
3. **Re-run M1A-R7 Phases 3–8** against the aligned PostgreSQL 16 database.

Awaiting user approval before modifying the Alembic migration.
