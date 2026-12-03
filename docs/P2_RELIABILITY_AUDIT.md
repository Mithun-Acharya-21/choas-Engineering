# ChaosEngine AI — P2 Production Reliability Audit

**Date:** 2026-12-03  
**Baseline Verified:** `177 passed, 0 failed, 0 skipped` (`python -m pytest backend/tests -q`, with `postgres`, `backend`, `toxiproxy`, `sample-target` healthy)

---

## 1. Existing Reliability Mechanisms (Verified in Code)

| Area | Implemented Mechanism | Location |
|---|---|---|
| **Database Engine & Pool** | `DatabaseManager` with `AsyncAdaptedQueuePool`, `pool_pre_ping=True`, URL & event-loop tracking (`is_ready_for`), credential redaction (`_redact_db_url`), idempotent `dispose()`, fail-closed `503` in `database` mode | `backend/app/core/database.py`, `backend/app/repositories/providers.py` |
| **Application Lifespan** | `lifespan()` wraps `yield` in `try/finally` calling `db_manager.initialize()` and `db_manager.dispose()` | `backend/app/main.py` |
| **Proxy Ownership & Compensation** | Explicit `CREATING → ACTIVE → DELETING → DELETED / FAILED` states, compensation delete in Toxiproxy if DB write or concurrent sandbox termination occurs, idempotent `DELETE`, partial unique index `uq_toxiproxy_proxies_tenant_active_name` | `backend/app/domains/proxy/service.py`, `backend/app/db/models/proxy.py` |
| **Sandbox Reconciliation** | `SandboxReconciler` recovers stuck `PROVISIONING` sandboxes, terminates expired `READY` sandboxes, purges orphaned namespaces | `backend/app/domains/sandbox/reconciler.py` |
| **Transactional Idempotency** | `IdempotencyRecordModel` (`uq_tenant_idempotency_key`) with savepoint (`begin_nested()`) used by `POST /api/v1/sandboxes` and `POST /api/v1/proxies` | `backend/app/db/models/idempotency.py`, `backend/app/repositories/sandbox_repository.py`, `backend/app/repositories/proxy_repository.py` |
| **Tenant & RBAC Isolation** | JWT verification + active `User`/`Tenant`/`TenantMembership` check; all repository queries scoped by `tenant_id` | `backend/app/domains/auth/dependencies.py` |

---

## 2. Identified Reliability Gaps & Production Risks

### A. Resource Lifecycle & Background Task Cancellation (Phase 2)
1. **Un-tracked `asyncio.create_task` in `SandboxService`:** `SandboxService.create_sandbox()` calls `asyncio.create_task(self._provision_workflow(...))` without tracking the task or cancelling pending background tasks during FastAPI `lifespan` shutdown, and `_provision_workflow` does not explicitly handle `asyncio.CancelledError`.
2. **Stuck `RUNNING` state on probe failure in `ExperimentService.run_experiment()`:** If `_run_data_plane_probes()` raises an unexpected exception, `finally:` revokes the toxic, **but** `run` is never updated to `FAILED` with `completed_at` and `failure_reason`, leaving the run permanently `RUNNING` in PostgreSQL and blocking future runs on that proxy.
3. **Database session / pool visibility:** `DatabaseManager` has no `get_pool_metrics()` method to inspect `checkedin`, `checkedout`, `overflow`, or `size` during runtime health checks.

### B. Concurrency & Race Conditions (Phase 3)
1. **TOCTOU race on `ExperimentService.run_experiment()`:** `get_active_run_for_proxy()` is checked before `create_run()`. Two concurrent `POST /experiments/{id}/run` requests for the same `proxy_id` can both pass the check and create two `RUNNING` rows in PostgreSQL. A partial unique index `uq_experiment_runs_active_proxy` (`WHERE status = 'RUNNING'`) + `IntegrityError` -> `ExperimentConflictError` mapping is needed.

### C. Failure Recovery (Phase 4)
1. **No stale experiment run recovery:** If the backend restarts or Toxiproxy/PostgreSQL restarts mid-experiment, `RUNNING` runs remain orphaned indefinitely. `ExperimentService.recover_stale_runs()` is needed to idempotently revoke leftover toxics (ignoring 404) and transition stale `RUNNING` runs to `FAILED` (or `ABORTED`).

### D. Idempotency (Phase 5)
1. **Missing `Idempotency-Key` support on Experiments:** `POST /api/v1/experiments` and `POST /api/v1/experiments/{id}/run` do not accept `Idempotency-Key` headers, unlike `POST /api/v1/sandboxes` and `POST /api/v1/proxies`.

### E. Observability (Phase 6)
1. **No structured JSON logging or correlation IDs:** Logs use plain text without `request_id`, `tenant_id` (UUID only, never emails/tokens/secrets), or structured JSON formatting.
2. **No runtime reliability metrics:** No counters for experiment lifecycle (`started`, `completed`, `failed`, `aborted`), resource cleanup (`toxics_revoked`, `proxies_cleaned`, `stale_runs_recovered`), or DB pool telemetry (`GET /health/metrics` or `/api/v1/telemetry/runtime-metrics`).
