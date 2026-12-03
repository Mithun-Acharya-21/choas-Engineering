# Milestone M1A-R5: PostgreSQL Persistence Integration (DEF-002) — Implementation Plan

**Repository:** `choas-Engineering-platform`  
**Phase:** M1A-R5 — DEF-002 Remediation  
**Author:** Senior Backend Infrastructure Engineer  
**Date:** November 28, 2026  

---

## 1. Audit of Global In-Memory Dependencies

Every production operational dependency on module-level mutable globals:

| Global Variable | Defining Module | Operational Consumers | Target Replacement |
| :--- | :--- | :--- | :--- |
| `_SANDBOX_DB` | `backend/app/domains/sandbox/service.py` | `SandboxService` (`list_sandboxes`, `get_sandbox`, `create_sandbox`, `_provision_workflow`, `terminate_sandbox`), `TopologyService` (`deploy_topology_to_sandbox`), `SandboxReconciler` (`run_reconciliation`) | `ISandboxRepository` (`PostgresSandboxRepository` in DB mode; `InMemorySandboxRepository` in explicit memory mode) |
| `_IDEMPOTENCY_CACHE` | `backend/app/domains/sandbox/service.py` | `SandboxService.create_sandbox` | `ISandboxRepository.check_and_create_idempotent` backed by `IdempotencyRecordModel` (`UNIQUE(tenant_id, idempotency_key)`) |
| `_TOPOLOGY_DB` / `_TOPOLOGY_VERSIONS` | `backend/app/domains/topology/service.py` | `TopologyService` (`create_topology`, `get_topology`, `list_topologies`, `update_topology`, `list_versions`, `revert_to_version`, `deploy_topology_to_sandbox`) | `ITopologyRepository` (`PostgresTopologyRepository` in DB mode; `InMemoryTopologyRepository` in explicit memory mode) |
| `_AUDIT_LOGS` | `backend/app/domains/sandbox/service.py` | `SandboxService` & `TopologyService` audit appends | `IAuditLogRepository` (`PostgresAuditLogRepository` in DB mode; `InMemoryAuditLogRepository` in explicit memory mode) |

---

## 2. Route-to-Service-to-Repository Dependency Map

### A. Request-Scoped Dependency Injection (`backend/app/api/dependencies.py` / `backend/app/domains/auth/dependencies.py` & `core/database.py`)
- **`get_db_session()`:** Yields one `AsyncSession` per HTTP request when `db_manager.is_connected` is `True`, committing on success and rolling back on exception.
- **Centralized Repository Providers (in `backend/app/repositories/providers.py`):**
  - `get_sandbox_repository(session)` → `PostgresSandboxRepository(session)` (DB mode) or shared `InMemorySandboxRepository` singleton (explicit non-prod `in_memory` mode).
  - `get_topology_repository(session)` → `PostgresTopologyRepository(session)` (DB mode) or shared `InMemoryTopologyRepository` singleton (explicit non-prod `in_memory` mode).
  - `get_audit_repository(session)` → `PostgresAuditLogRepository(session)` (DB mode) or shared `InMemoryAuditLogRepository` singleton (explicit non-prod `in_memory` mode).
- **Service Providers:**
  - `get_sandbox_service_dep()` in `backend/app/api/v1/sandboxes.py` builds `SandboxService` per request with the request-scoped repositories (preserving `get_sandbox_service()` / `set_sandbox_service()` overrides for unit tests).
  - `get_topology_service_dep()` in `backend/app/api/v1/topologies.py` builds `TopologyService` per request with the request-scoped repositories (preserving `get_topology_service()` / `set_topology_service()` overrides for unit tests).

### B. HTTP Route Flows

| HTTP Endpoint | Domain Service Method | Repository Methods | Transaction Boundary |
| :--- | :--- | :--- | :--- |
| `POST /api/v1/sandboxes` | `SandboxService.create_sandbox` | `ISandboxRepository.check_and_create_idempotent`, `IAuditLogRepository.append` | Request `AsyncSession` commits `IdempotencyRecordModel` + `SandboxModel` + `AuditLogModel` atomically before spawning background `_provision_workflow` |
| `GET /api/v1/sandboxes` | `SandboxService.list_sandboxes` | `ISandboxRepository.list_by_tenant` | Request `AsyncSession` (read-only) |
| `GET /api/v1/sandboxes/{id}` | `SandboxService.get_sandbox` | `ISandboxRepository.get_by_id` | Request `AsyncSession` (read-only) |
| `GET /api/v1/sandboxes/{id}/status` | `SandboxService.get_sandbox_status` | `ISandboxRepository.get_by_id` | Request `AsyncSession` (read-only) |
| `DELETE /api/v1/sandboxes/{id}` | `SandboxService.terminate_sandbox` | `ISandboxRepository.get_by_id`, `ISandboxRepository.update`, `IAuditLogRepository.append` | Request `AsyncSession` commits `TERMINATED` state + audit event |
| `POST /api/v1/sandboxes/reconcile` | `SandboxReconciler.run_reconciliation` | Own independent `AsyncSession` via `db_manager.session_factory()` | Reconciler-scoped `AsyncSession` |
| `POST /api/v1/topologies` | `TopologyService.create_topology` | `ITopologyRepository.create`, `ITopologyRepository.add_version`, `IAuditLogRepository.append` | Request `AsyncSession` commits topology + v1 snapshot + audit event atomically |
| `GET /api/v1/topologies` | `TopologyService.list_topologies` | `ITopologyRepository.list_by_tenant` | Request `AsyncSession` (read-only) |
| `GET /api/v1/topologies/{id}` | `TopologyService.get_topology` | `ITopologyRepository.get_by_id` | Request `AsyncSession` (read-only) |
| `PUT /api/v1/topologies/{id}` | `TopologyService.update_topology` | `ITopologyRepository.get_by_id`, `ITopologyRepository.update`, `ITopologyRepository.add_version`, `IAuditLogRepository.append` | Request `AsyncSession` commits updated topology + new version snapshot + audit event atomically |
| `GET /api/v1/topologies/{id}/versions` | `TopologyService.list_versions` | `ITopologyRepository.get_by_id`, `ITopologyRepository.get_versions` | Request `AsyncSession` (read-only) |
| `POST /api/v1/topologies/{id}/revert` | `TopologyService.revert_to_version` | `ITopologyRepository.get_by_id`, `ITopologyRepository.get_versions`, `ITopologyRepository.update`, `ITopologyRepository.add_version`, `IAuditLogRepository.append` | Request `AsyncSession` commits reverted topology + new version snapshot + audit event atomically |
| `POST /api/v1/topologies/{id}/deploy` | `TopologyService.deploy_topology_to_sandbox` | `ISandboxRepository.get_by_id`, `ITopologyRepository.get_by_id`, `ISandboxRepository.update`, `IAuditLogRepository.append` | Request `AsyncSession` commits updated sandbox workloads + `topology_id` + audit event |

---

## 3. Background Task & Reconciler Session Ownership
- **`_provision_workflow(sandbox_id, tenant_id)`:** Never reuses the HTTP request's `AsyncSession`. When `db_manager.is_connected` is `True`, it opens its own `async with db_manager.session_factory() as session:` inside `_provision_workflow`, constructs fresh `PostgresSandboxRepository(session)` and `PostgresAuditLogRepository(session)`, and commits/rolls back cleanly. In memory mode, it uses the injected in-memory repositories.
- **`SandboxReconciler`:** Accepts optional `sandbox_repository` (in-memory for unit tests) or opens its own `AsyncSession` from `db_manager.session_factory()` in database mode. Also supports `list_all_for_reconciliation()` on `ISandboxRepository` so reconciliation works across all tenants without reading `_SANDBOX_DB`.

---

## 4. Persistent Idempotency & Concurrency Safety
- `SandboxService.create_sandbox` computes a deterministic SHA-256 hash of the canonical JSON request payload (`project_id`, `name`, `cluster_id`, `topology_id`, `resource_profile`, `ttl_hours`).
- Calls `self.repo.check_and_create_idempotent(tenant_id, idempotency_key, request_hash, record)`.
- If `PostgresSandboxRepository.check_and_create_idempotent` encounters an `IntegrityError` from a concurrent duplicate insert on `uq_tenant_idempotency_key`, it rolls back the savepoint (`begin_nested()`), re-queries `IdempotencyRecordModel`, verifies `request_hash`, and returns `(existing_sb, True)` or raises `IdempotencyConflictException` (mapped to HTTP `409 Conflict`).

---

## 5. Verification Plan
1. Unit & API tests in `in_memory` mode (`pytest backend/tests`).
2. SQLite end-to-end HTTP integration tests (verifying full `TestClient` → FastAPI `Depends` → `Postgres*Repository` → DB round-trips, restart persistence across separate app/engine lifecycles, idempotency conflicts, concurrent duplicate requests, audit logs, and cross-tenant isolation).
3. Live PostgreSQL 16 integration verification if PostgreSQL is accessible; otherwise explicitly report any PostgreSQL-specific gap without fabricating results.
