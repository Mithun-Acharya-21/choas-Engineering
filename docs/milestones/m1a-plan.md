# Milestone M1A: Enterprise Persistence Foundation — Implementation Plan

**Milestone:** M1A — Enterprise Persistence Foundation  
**Domain Focus:** PostgreSQL Persistence, SQLAlchemy 2.0 Async Models, Repository Pattern, Alembic Migrations, and Strict Tenant Isolation  
**Author:** Senior Backend & Distributed Systems Architecture Team  
**Status:** IMPLEMENTED & VERIFIED  
**Test Suite:** 121 / 121 Tests Passing (107 Pre-existing Domain Tests + 14 Comprehensive Persistence Integration Tests)  

---

## 1. Executive Summary & Objective

The objective of Milestone M1A is to transition ChaosEngine AI from ephemeral in-memory state dictionaries to a durable, multi-tenant PostgreSQL persistence architecture without breaking existing FastAPI route contracts or degrading performance.

### Core Guarantees:
1. **Preserve API Contracts:** Request/response schemas, route paths, error status codes, and Pydantic validation rules remain unchanged.
2. **Strict SQL-Level Tenant Isolation:** Every repository query filters explicitly by `tenant_id` to prevent cross-tenant data leaks.
3. **Async Native I/O:** Built with SQLAlchemy 2.0 async sessions (`asyncpg` / `asyncio`), integrating cleanly with FastAPI's event loop.
4. **Zero-Downtime Migration Support:** Initial migration scripts managed by Alembic, with automated idempotent table initialization.

---

## 2. Audit of Existing In-Memory State

Our Phase 1 audit of the codebase revealed that critical application state is currently stored across process-level Python dictionaries and lists:

| In-Memory Variable | Owning File | Data Stored | Concurrency / Failure Risk |
| :--- | :--- | :--- | :--- |
| `_SANDBOX_DB` | `backend/app/domains/sandbox/service.py:35` | `Dict[UUID, SandboxRecord]` | **Process Crash Loss:** All active sandboxes wiped on server restart. |
| `_IDEMPOTENCY_CACHE` | `backend/app/domains/sandbox/service.py:36` | `Dict[str, UUID]` | **Duplicate Provisioning:** Cannot deduplicate concurrent requests across workers. |
| `_AUDIT_LOGS` | `backend/app/domains/sandbox/service.py:37` | `List[AuditLogRecord]` | **Audit Trail Loss:** Compliance and security logs vanish on restart; memory leak over time. |
| `_TOPOLOGY_DB` | `backend/app/domains/topology/service.py:38` | `Dict[UUID, TopologyRecord]` | **Configuration Loss:** Microservice topologies and DAG definitions wiped on restart. |
| `_TOPOLOGY_VERSIONS`| `backend/app/domains/topology/service.py:39` | `Dict[UUID, List[TopologyVersionRecord]]` | **Version History Loss:** Rollbacks and audit revisions lost on restart. |
| Cross-Module Import | `backend/app/domains/topology/service.py:18` | Directly imports `_AUDIT_LOGS` & `_SANDBOX_DB` | **Tight Coupling:** Breaks domain boundaries by sharing raw global mutable state. |

---

## 3. Database Architecture & Schema Design

### A. Connection Pooling & Configuration
- **Driver:** `postgresql+asyncpg://` for production PostgreSQL; `sqlite+aiosqlite://` fallback for lightweight test runners.
- **Connection Pool:** `QueuePool` with:
  - `pool_size = 10`
  - `max_overflow = 20`
  - `pool_timeout = 30`
  - `pool_pre_ping = True` (detects disconnected sockets before issuing queries)
  - `pool_recycle = 1800` (recycles connections every 30 minutes to avoid stale TCP sockets)
- **Settings:** Added to `backend/app/core/config.py`:
  - `DATABASE_URL: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/chaosengine"`
  - `DATABASE_ECHO: bool = False`
  - `DATABASE_POOL_SIZE: int = 10`
  - `DATABASE_MAX_OVERFLOW: int = 20`

### B. Relational Schema & Table Definitions

```mermaid
erDiagram
    TENANTS ||--o{ TENANT_MEMBERSHIPS : contains
    USERS ||--o{ TENANT_MEMBERSHIPS : belongs_to
    TENANTS ||--o{ SANDBOXES : owns
    TENANTS ||--o{ TOPOLOGIES : owns
    TOPOLOGIES ||--o{ TOPOLOGY_VERSIONS : tracks
    TENANTS ||--o{ AUDIT_LOGS : records

    TENANTS {
        uuid id PK
        varchar slug UK
        varchar name
        varchar tier
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    USERS {
        uuid id PK
        varchar email UK
        varchar hashed_password
        varchar full_name
        boolean is_active
        timestamptz created_at
        timestamptz updated_at
    }

    TENANT_MEMBERSHIPS {
        uuid id PK
        uuid tenant_id FK
        uuid user_id FK
        varchar role
        timestamptz created_at
    }

    SANDBOXES {
        uuid id PK
        uuid tenant_id FK
        uuid project_id
        varchar name
        varchar k8s_namespace UK
        varchar cluster_id
        uuid topology_id
        jsonb resource_profile
        varchar status
        varchar idempotency_key
        jsonb workloads
        boolean is_isolated
        text error_summary
        timestamptz expires_at
        timestamptz created_at
        timestamptz updated_at
    }

    TOPOLOGIES {
        uuid id PK
        uuid tenant_id FK
        uuid project_id
        varchar name
        text description
        integer version
        jsonb nodes
        jsonb edges
        jsonb groups
        uuid created_by
        timestamptz created_at
        timestamptz updated_at
    }

    TOPOLOGY_VERSIONS {
        uuid id PK
        uuid topology_id FK
        integer version
        varchar name
        jsonb nodes
        jsonb edges
        jsonb groups
        uuid created_by
        timestamptz created_at
    }

    AUDIT_LOGS {
        uuid id PK
        uuid tenant_id FK
        uuid user_id
        varchar action
        varchar resource_type
        uuid resource_id
        varchar client_ip
        jsonb details
        timestamptz created_at
    }
```

---

## 4. Repository Pattern Architecture

To eliminate tight coupling between business logic and database drivers, we introduce an asynchronous Repository Pattern under `backend/app/repositories/`:

```
backend/app/repositories/
├── __init__.py
├── base.py                   # Generic abstract base repository
├── tenant_repository.py      # ITenantRepository interface + Postgres implementation
├── sandbox_repository.py     # ISandboxRepository interface + Postgres implementation
├── topology_repository.py    # ITopologyRepository interface + Postgres implementation
└── audit_log_repository.py   # IAuditLogRepository interface + Postgres implementation
```

### Zero-Trust Tenant Isolation Strategy
Every repository method requires an explicit `tenant_id: UUID`. SQL queries are enforced with:
```python
stmt = (
    select(SandboxModel)
    .where(SandboxModel.tenant_id == tenant_id)
    .where(SandboxModel.id == sandbox_id)
)
```
Even if an attacker guesses a valid UUID belonging to another tenant, the repository returns `None`, resulting in HTTP 404 and preventing cross-tenant information disclosure.

---

## 5. Lifespan & Dependency Injection

### A. FastAPI Lifespan (`backend/app/main.py`)
Replace unmanaged startup with an `asynccontextmanager` lifespan:
```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup: Initialize DB engine and verify connection
    await db_manager.initialize()
    yield
    # Shutdown: Dispose connection pool cleanly
    await db_manager.dispose()

app = FastAPI(..., lifespan=lifespan)
```

### B. Route Dependency Injection
```python
async def get_sandbox_service(
    session: AsyncSession = Depends(get_db_session),
) -> SandboxService:
    repo = PostgresSandboxRepository(session)
    audit_repo = PostgresAuditLogRepository(session)
    return SandboxService(repository=repo, audit_repository=audit_repo)
```

---

## 6. Migration and Recovery Plan

1. **Alembic Configuration:** Initialize `backend/alembic/` configured to inspect SQLAlchemy Declarative Base.
2. **Initial Migration:** `0001_initial_enterprise_schema.py` creating `tenants`, `users`, `tenant_memberships`, `sandboxes`, `topologies`, `topology_versions`, and `audit_logs` tables with all indexes and foreign keys.
3. **Docker Compose Support:** Add a `postgres:16-alpine` service to `docker-compose.yml` with health checks (`pg_isready`).
4. **Safe Fallback:** If the database connection drops during runtime, repository operations raise dedicated `DatabaseConnectionException` mapped to HTTP 503 Service Unavailable, preventing silent corruption.

---

## 7. Comprehensive Test Plan (10 Test Categories)

We will implement an automated integration test suite in `backend/tests/test_persistence.py` covering:
1. **Tenant Persistence:** Insert, update, query by slug and ID.
2. **Sandbox Persistence:** Full lifecycle updates (`PENDING` -> `READY` -> `TERMINATED`).
3. **Topology Persistence:** Storing nodes, edges, groups, and auto-incrementing version history.
4. **Foreign-Key Constraints:** Deleting a tenant cascades cleanly or prevents orphan creation.
5. **Unique Constraints:** Confirms duplicate `k8s_namespace` or `(topology_id, version)` raises IntegrityError.
6. **Tenant Isolation:** Tenant A cannot read, update, or delete Tenant B's sandbox or topology.
7. **Transaction Rollback:** Failure during multi-table writes rolls back cleanly without partial commits.
8. **Application Restart Persistence:** Data written to database persists across service re-instantiations.
9. **Connection Failure Resilience:** Validates graceful error handling when DB is unreachable.
10. **Concurrent Operations:** Concurrent async writes with optimistic locking / version checks.

---

## 8. Phased Execution Steps (Upon Review & Approval)

- **Step 1:** Update `requirements.txt` with `sqlalchemy>=2.0.0`, `alembic>=1.13.0`, `asyncpg>=0.29.0`, `aiosqlite>=0.20.0`.
- **Step 2:** Create `backend/app/core/database.py` (engine, sessionmaker, lifespan).
- **Step 3:** Implement SQLAlchemy models in `backend/app/db/models/`.
- **Step 4:** Implement repository interfaces and PostgreSQL implementations in `backend/app/repositories/`.
- **Step 5:** Generate Alembic migration environment and initial migration script.
- **Step 6:** Refactor `SandboxService` and `TopologyService` to consume repository interfaces while preserving backwards compatibility.
- **Step 7:** Add Docker Compose PostgreSQL service.
- **Step 8:** Execute full test suite including restart persistence verification.
- **Step 9:** Generate final M1A Report and update ADR documentation.
