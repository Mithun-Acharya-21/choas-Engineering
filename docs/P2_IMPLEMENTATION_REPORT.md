# ChaosEngine AI — P2 Production Reliability Implementation Report

**Date:** 2026-12-03  
**Alembic Head:** `0005` (`alembic check`: `No new upgrade operations detected.`)

---

## 1. Changes Implemented

### Phase 2 — Resource Lifecycle & Background Task Cancellation
- **Problem:** `SandboxService` spawned un-tracked `asyncio.create_task` workflows that were not cancelled on shutdown; `ExperimentService.run_experiment` left runs stuck in `RUNNING` if `_run_data_plane_probes` crashed; `DatabaseManager` lacked pool telemetry.
- **Root Cause:** No task registry in `sandbox/service.py`, no `probe_error` state transition in `experiment/service.py`, and no pool metrics method on `DatabaseManager`.
- **Solution:**
  - Added `_BACKGROUND_TASKS` registry + `cancel_pending_background_tasks()` in `backend/app/domains/sandbox/service.py`, wired into `lifespan()` shutdown in `backend/app/main.py`, and added explicit `asyncio.CancelledError` rollback handling in `_provision_workflow()`.
  - Updated `ExperimentService.run_experiment()` in `backend/app/domains/experiment/service.py` to revoke toxics in `finally:` and mark the run `FAILED` with `failure_reason` + `EXPERIMENT_RUN_FAILED` audit when probing fails.
  - Added `DatabaseManager.get_pool_metrics()` in `backend/app/core/database.py`.

### Phase 3 — Concurrency & Tenant Isolation
- **Problem:** Concurrent `run_experiment()` requests for the same proxy had a TOCTOU race between `get_active_run_for_proxy()` and `create_run()`.
- **Root Cause:** No database-level uniqueness constraint on active `RUNNING` runs per `(tenant_id, proxy_id)`.
- **Solution:**
  - Added partial unique index `uq_experiment_runs_active_proxy` (`WHERE status = 'RUNNING' AND proxy_id IS NOT NULL`) in `backend/app/db/models/experiment.py` and Alembic migration `backend/alembic/versions/0005_p2_reliability_constraints.py`.
  - Updated `PostgresExperimentRepository.create_run()` (savepoint + `IntegrityError` -> `DuplicateEntityException`) and `InMemoryExperimentRepository.create_run()`, mapped to `ExperimentConflictError` (`409 Conflict`).

### Phase 4 — Failure Recovery
- **Problem:** Stale `RUNNING` experiment runs after a backend/Toxiproxy restart remained stuck indefinitely.
- **Root Cause:** No reconciliation pass existed for `experiment_runs`.
- **Solution:** Added `list_stale_running_runs(max_age_seconds)` to `IExperimentRepository` / `PostgresExperimentRepository` / `InMemoryExperimentRepository` and `ExperimentService.recover_stale_runs(max_age_seconds=300)` which idempotently revokes leftover toxics (ignoring missing) and marks stale runs `FAILED` with `EXPERIMENT_RUN_RECOVERED` audit.

### Phase 5 — Idempotency
- **Problem:** `POST /api/v1/experiments` did not support `Idempotency-Key`.
- **Solution:** Added `check_and_create_experiment_idempotent()` using `IdempotencyRecordModel` (`uq_tenant_idempotency_key`) and wired `Idempotency-Key` header in `backend/app/api/v1/experiments.py` and `ExperimentService.create_experiment()`.

### Phase 6 — Observability
- **Problem:** No request correlation IDs, structured JSON log formatter, tenant-safe log context, or runtime reliability metrics.
- **Solution:**
  - Created `backend/app/core/observability.py` (`RequestContextMiddleware`, `StructuredJsonFormatter`, `set_request_context`, `reliability_metrics`).
  - Wired `RequestContextMiddleware` and `GET /health/metrics` in `backend/app/main.py`, and `set_request_context(tenant_id=...)` in `backend/app/domains/auth/dependencies.py`.
  - Instrumented `ExperimentService` and `ProxyLifecycleService` counters (`experiments_started`, `experiments_completed`, `experiments_failed`, `experiments_aborted`, `experiments_recovered`, `toxics_injected`, `toxics_revoked`, `proxies_cleaned`, `stale_runs_recovered`, `cleanup_failures`).

---

## 2. Files Created / Modified
- **Created:** `backend/app/core/observability.py`, `backend/alembic/versions/0005_p2_reliability_constraints.py`, `backend/tests/test_p2_reliability.py`, `docs/P2_RELIABILITY_AUDIT.md`, `docs/P2_IMPLEMENTATION_REPORT.md`, `docs/P2_FAILURE_SCENARIOS.md`
- **Modified:** `backend/app/core/database.py`, `backend/app/main.py`, `backend/app/domains/auth/dependencies.py`, `backend/app/domains/sandbox/service.py`, `backend/app/domains/proxy/service.py`, `backend/app/domains/experiment/service.py`, `backend/app/db/models/experiment.py`, `backend/app/repositories/experiment_repository.py`, `backend/app/repositories/providers.py`, `backend/app/api/v1/experiments.py`, `backend/tests/conftest.py`
