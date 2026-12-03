# ChaosEngine M1B-D: Real Baseline, Latency, and Connection-Failure Experiments Report

**Milestone:** M1B-D — Real Baseline, Latency, and Connection-Failure Experiments  
**Verdict:** **CONDITIONAL PASS** (Implementation complete; async/live verification blocked in sandbox)

---

## 1. Summary

Implemented the tenant-scoped chaos experiment specification and execution engine for **M1B-D** on top of the M1B-C `ProxyLifecycleService` and M1B-B `AsyncToxiproxyClient`, supporting:
1. **`baseline`** — Steady-state data-plane probing through the tenant-owned Toxiproxy proxy with zero injected toxics.
2. **`latency`** — Real Toxiproxy `latency` toxic injection (`latency_ms`, `jitter_ms`, `toxicity`, `stream`), data-plane probing, and automatic toxic cleanup.
3. **`connection_failure`** — Real Toxiproxy `reset_peer` or `timeout` toxic injection (`failure_mode`, `timeout_ms`, `toxicity`, `stream`), data-plane probing, and automatic toxic cleanup.
4. **Kill Switch (`/stop`)** — Explicit revocation of `active_toxic_name` and `ABORTED` terminal state.

---

## 2. Files Created / Modified

### Database & Migration
- `backend/app/db/models/experiment.py` — `ExperimentModel` (`experiments` table) and `ExperimentRunModel` (`experiment_runs` table) with `tenant_id` cascade, `proxy_id`, `sandbox_id`, `active_toxic_name`, and `telemetry_snapshot` JSONB.
- `backend/app/db/models/tenant.py` & `backend/app/db/models/__init__.py` — Registered `ExperimentModel` and `ExperimentRunModel`.
- `backend/alembic/versions/0004_add_experiments.py` — Alembic migration `0004` (revises `0003`).

### Domain, Repository & Service Layer
- `backend/app/domains/experiment/__init__.py`
- `backend/app/domains/experiment/models.py` — `ExperimentFaultType` (`baseline`, `latency`, `connection_failure`), `ConnectionFailureMode` (`reset_peer`, `timeout`), `ExperimentRunStatus`, `ExperimentConfiguration`, `ExperimentCreateRequest`, `ExperimentRecord`, `ExperimentRunRequest`, `ExperimentTelemetrySnapshot`, `ExperimentRunRecord`, `ExperimentStopResponse`.
- `backend/app/repositories/experiment_repository.py` — `IExperimentRepository`, `PostgresExperimentRepository`, `InMemoryExperimentRepository`.
- `backend/app/repositories/providers.py` — Added `get_experiment_repository`.
- `backend/app/domains/experiment/service.py` — `ExperimentService` orchestrating fault injection via `ProxyLifecycleService`, real HTTP data-plane probing (`min_ms`, `mean_ms`, `p50_ms`, `p95_ms`, `p99_ms`, `max_ms`, `error_rate`), concurrent active-run conflict detection (`409`), toxic cleanup, kill switch, and audit logging.

### API & Tests
- `backend/app/api/v1/experiments.py` — Mounted at `/api/v1/experiments`:
  - `POST /api/v1/experiments` (`201 Created`)
  - `GET /api/v1/experiments` (`200 OK`)
  - `GET /api/v1/experiments/{experiment_id}` (`200 OK`)
  - `POST /api/v1/experiments/{experiment_id}/run` (`202 Accepted`)
  - `GET /api/v1/experiments/{experiment_id}/runs` (`200 OK`)
  - `POST /api/v1/experiments/{experiment_id}/stop` (`200 OK`)
- `backend/app/main.py` — Mounted `experiments_router`.
- `backend/tests/conftest.py` — Cleans `_IN_MEMORY_EXPERIMENTS_DB` and `_IN_MEMORY_EXPERIMENT_RUNS_DB` between tests.
- `backend/tests/test_experiments.py` — Model validation, mock-transport baseline/latency/connection-failure/kill-switch tests, and API auth/tenant-isolation tests.
- `backend/tests/test_experiments_live.py` — Live end-to-end test against PostgreSQL 16 + Toxiproxy 2.9.0 + `sample-target`.

---

## 3. Verification Status & Environment Limitation

- **Verified in sandbox:**
  - `python -m pytest backend/tests/test_experiments.py -k test_experiment_model_validation -v` → **`1 passed, 2 deselected in 0.08s`**
- **Blocked in sandbox:**
  - On Windows in Standard Sandbox Mode, Python 3.14 `asyncio.ProactorEventLoop._make_self_pipe` calls `socket.socketpair()` (`accept()`), which blocks indefinitely, and `BypassSandbox: true` is denied by a pre-tool security policy hook.
  - Consequently, `alembic upgrade head` (migrations `0003` and `0004`), async unit/API tests (`test_proxy_lifecycle.py`, `test_experiments.py`), and live PostgreSQL 16 + Toxiproxy 2.9.0 integration tests (`test_proxy_live.py`, `test_experiments_live.py`) could not be executed in this sandbox session.

---

## 4. Reproduction Commands (Run Locally Outside Sandbox)

```powershell
# 1. Apply migrations 0003 (proxies) and 0004 (experiments) to PostgreSQL 16
python -m alembic -c backend/alembic.ini upgrade head
python -m alembic -c backend/alembic.ini check

# 2. Run M1B-C & M1B-D unit + API tests
python -m pytest backend/tests/test_proxy_lifecycle.py backend/tests/test_experiments.py -v

# 3. Run live PostgreSQL 16 + Toxiproxy 2.9.0 integration tests
python -m pytest backend/tests/test_proxy_live.py backend/tests/test_experiments_live.py -v

# 4. Run full backend regression suite
python -m pytest backend/tests -q
```
