# ChaosEngine AI — M1A-R8 PostgreSQL ORM Schema Alignment Report

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R8 — PostgreSQL 16 Schema Alignment  
**Engineer:** Senior Database Engineer  
**Date:** November 28, 2026  
**Status:** **COMPLETE — ZERO REMAINING SCHEMA DRIFT (`alembic check` PASSED)**  

---

## 1. Original Schema Drift
During M1A-R7 live PostgreSQL 16 verification, `alembic upgrade head` (revision `0001`) left the database missing columns required by the SQLAlchemy ORM models, causing `UndefinedColumnError: column tenants.tier does not exist`.

---

## 2. Exact ORM-versus-Database Differences

| Table | `0001` Schema | ORM Model Requirement | Resolution in `0002` |
| :--- | :--- | :--- | :--- |
| `tenants` | Missing `tier`; `name` `VARCHAR(128)` | `tier` `String(32)` NOT NULL default `'standard'`; `name` `String(255)` | Added `tier` (`server_default='standard'`), widened `name` to `255` |
| `users` | `name` `VARCHAR(128)` NOT NULL; missing `hashed_password` | `full_name` `String(255)` nullable; `hashed_password` `String(255)` nullable | Renamed `name` → `full_name`, widened to `255`, made nullable; added nullable `hashed_password` |
| `tenant_memberships` | Missing `status`; `ix_memberships_*` | `status` `String(32)` NOT NULL default `'active'`; `ix_tenant_memberships_*` | Added `status` (`server_default='active'`), renamed indexes |
| `sandboxes` | `k8s_namespace` `VARCHAR(63)`; `JSON`; missing `ix_sandboxes_idempotency_key`; extra composite indexes | `k8s_namespace` `String(64)`; `JSONB`; `ix_sandboxes_idempotency_key` | Widened `k8s_namespace` to `64`, converted `JSON` → `JSONB`, aligned indexes |
| `topologies` | `name` `VARCHAR(64)`; `JSON`; extra `ix_topologies_tenant_project` | `name` `String(128)`; `JSONB` | Widened `name` to `128`, converted `JSON` → `JSONB`, dropped extra index |
| `topology_versions` | `JSON` | `JSONB` | Converted `nodes`, `edges`, `groups` `JSON` → `JSONB` |
| `idempotency_records` | `JSON` | `JSONB` | Converted `response_payload` `JSON` → `JSONB` |
| `audit_logs` | `JSON`; extra `ix_audit_logs_user_id` | `JSONB` | Converted `details` `JSON` → `JSONB`, dropped extra index |

---

## 3. Migration Revision Details
- **File Created:** [0002_align_schema_with_orm.py](file:///c:/Users/mh129/OneDrive/Desktop/ALL%20DESKTOP/choas-Engineering-platform/backend/alembic/versions/0002_align_schema_with_orm.py)
- **Revision:** `0002`
- **Down Revision:** `0001` (`0001_initial_enterprise_schema.py` left completely unmodified).

---

## 4. Data Preservation Strategy
- No tables were dropped or recreated.
- `users.name` was renamed in-place to `users.full_name` (`op.alter_column(..., new_column_name="full_name")`), preserving all existing user names.
- `users.hashed_password` was added as **nullable** (`nullable=True`), matching the ORM model without inventing fake password hashes (existing users authenticate via JWT/SSO).
- `tenants.tier` (`'standard'`) and `tenant_memberships.status` (`'active'`) used safe `server_default` backfills.
- All string length changes were widening (`128→255`, `63→64`, `64→128`), preventing any truncation.
- `JSON` → `JSONB` conversions used PostgreSQL `USING col::jsonb`.
- **Downgrade Policy:** Explicitly documented in `downgrade()` that reverting `0002 → 0001` drops `tenants.tier`, `tenant_memberships.status`, and `users.hashed_password`; should only be run on disposable/non-production databases.

---

## 5. Existing Row Counts Before & After
- **Project `chaosengine` DB before `0002`:** All 8 domain tables had `0` rows; `alembic_version = '0001'`.
- **Disposable `chaosengine_mig_test` DB test (`0001` → seed legacy rows → `0002` → `downgrade 0001` → `0002`):**
  - Seeded `Legacy Tenant`, `Legacy User`, and `TenantOwner` membership under `0001`.
  - After `0002`: `Legacy Tenant` had `tier='standard'`, `Legacy User` had `full_name='Legacy User'` and `hashed_password=NULL`, and `TenantOwner` membership had `status='active'`.

---

## 6. Migration Execution & `alembic check` Output
- **Upgrade Command:** `$env:DATABASE_URL="postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine"; python -m alembic -c backend/alembic.ini upgrade head; python -m alembic -c backend/alembic.ini current`
  ```
  INFO  [alembic.runtime.migration] Running upgrade 0001 -> 0002, Align PostgreSQL schema with SQLAlchemy ORM models
  0002 (head)
  ```
- **Parity Check Command:** `python -m alembic -c backend/alembic.ini check`
  ```
  INFO  [alembic.runtime.migration] Context impl PostgresqlImpl.
  No new upgrade operations detected.
  ```
  Exit code: `0`.

---

## 7. Live PostgreSQL 16 Repository Integration Results
Executed all repository operations directly against `PostgreSQL 16.14` (`127.0.0.1:5433/chaosengine`):
- `PostgresTenantRepository.create_tenant()` → PASSED
- `User` creation & `PostgresTenantRepository.get_user_by_id()` → PASSED
- `PostgresTenantRepository.add_membership()` & `get_membership()` → PASSED
- `PostgresSandboxRepository.check_and_create_idempotent()` (initial + replay) & `get_by_id()` → PASSED
- `PostgresTopologyRepository.create()`, `add_version()`, `get_versions()` → PASSED
- `PostgresAuditLogRepository.append()` & `list_by_tenant()` → PASSED
- Verified 1 row persisted in each of the 8 tables in `chaosengine`.

---

## 8. Regression Results
- **Full Backend Test Suite (`python -m pytest backend/tests -q`):** **154 passed, 136 warnings in 13.12s**.

---

## 9. Remaining Limitations
- Host port `5432` still has a local Windows `postgresql-x64-18` service (PID `7996`) colliding with Docker `chaosengine-postgres` (PID `8260`); tests used loopback proxy `127.0.0.1:5433`.
- Full M1A-R7 live HTTP + real OS FastAPI process restart verification (Phases 5–7) should now be executed against the aligned PostgreSQL 16 database.
