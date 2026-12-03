# ChaosEngine AI — Technical Interview Preparation Guide

## 1. Async Database Lifecycle & Event-Loop Safety
- `DatabaseManager` (`backend/app/core/database.py`) owns a single `AsyncEngine` (`AsyncAdaptedQueuePool`, `pool_pre_ping=True`) and `async_sessionmaker`.
- Tracks `_database_url` and `_loop` (`is_ready_for(url, loop)`) so `TestClient` portals and sequential `asyncio.run(...)` calls never reuse a closed-loop `asyncpg` pool.
- Redacts credentials (`_redact_db_url`) from all logs and `RuntimeError`s, and fails closed (`503`) in `database` mode via `get_optional_db_session()` (`backend/app/repositories/providers.py`).

## 2. Multi-Tenant Security & RBAC
- Passwords hashed with `bcrypt` (`hash_password` / `verify_password` in `core/security.py`).
- Short-lived `access` JWTs and dedicated `refresh` JWTs (`token_type` enforced in `decode_access_token` / `decode_refresh_token`).
- `resolve_tenant_context` (`domains/auth/dependencies.py`) verifies active `User`, active `Tenant`, and active `TenantMembership` in PostgreSQL before honoring `X-Tenant-ID`.
- Every repository query filters by `tenant_id`; cross-tenant resource lookups return `404` (non-disclosure) or `403`.

## 3. Toxiproxy Fault Injection & Compensation
- `AsyncToxiproxyClient` uses a single pooled `httpx.AsyncClient` with safe retries ONLY on idempotent `GET`/`DELETE`.
- `ProxyLifecycleService` (`CREATING → ACTIVE → DELETING → DELETED / FAILED`) compensates by deleting the Toxiproxy proxy if PostgreSQL persistence or concurrent sandbox termination fails.
- `ExperimentService` enforces single `RUNNING` run per proxy (`uq_experiment_runs_active_proxy` partial unique index), revokes toxics in `finally:` even on probe crashes, and supports `recover_stale_runs()` + `Idempotency-Key`.

## 4. Evidence-Grounded AI Postmortems
- `ExperimentService.generate_run_postmortem` builds `RCAEvidence` strictly from measured `telemetry_snapshot` data.
- `LLMSynthesisService` (`domains/postmortem/llm_client.py`) sanitizes evidence against prompt injection, verifies citations via `EvidenceReferenceVerifier`, and falls back to `DeterministicFallbackGenerator` if Groq is unavailable.
