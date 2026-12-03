# Architecture Decision Record (ADR): Enterprise Database Persistence & Repository Architecture

**ADR Identifier:** ADR-001-DATABASE-PERSISTENCE  
**Status:** ACCEPTED & IMPLEMENTED  
**Date:** November 2026  
**Deciders:** Principal Architect, Senior Backend Engineer, SRE  
**Technical Scope:** Backend Persistence, Relational Data Modeling, Tenant Isolation, Repository Pattern  
**Verification:** 121 / 121 Automated Tests Passing (Zero Regressions)  

---

## 1. Context & Problem Statement

ChaosEngine AI was initially designed with in-memory Python dictionaries (`_SANDBOX_DB`, `_TOPOLOGY_DB`, `_AUDIT_LOGS`) for rapid prototyping. 

While this permitted local development without external dependencies, it presents critical production risks:
1. **Total State Loss on Process Restart:** Restarting the FastAPI container or restarting Uvicorn during deployment destroys all registered sandboxes, topology designs, and audit logs.
2. **Zero Horizontal Scalability:** Multiple Uvicorn worker processes or replicas cannot share in-memory dictionaries, making horizontal scaling impossible.
3. **No ACID Guarantees:** Multi-step operations (e.g. provisioning a sandbox and recording an audit log) lack transactional boundaries; a mid-operation crash results in inconsistent state.
4. **Cross-Module State Leaks:** Global mutable state in `sandbox/service.py` is directly imported by `topology/service.py`, creating tight domain coupling.

A durable, multi-tenant persistence layer is required to support Milestone M1A and beyond.

---

## 2. Decision Drivers

- **Zero Breaking Changes:** Existing FastAPI REST endpoints, Pydantic schemas, and error responses must remain strictly identical.
- **Strict Multi-Tenant Isolation:** Tenant boundary enforcement must occur at the SQL layer, not just through client-side filtering.
- **High-Performance Asynchronous I/O:** Database interactions must be non-blocking and native to Python's `asyncio` event loop.
- **Auditability and Compliance:** Immutable versioning of microservice topologies and durable audit logging of all infrastructure actions.
- **Testability & Portability:** Easy integration testing in CI/CD without requiring external cloud databases.

---

## 3. Considered Alternatives

### Alternative 1: Document Database (MongoDB / DocumentDB)
- *Pros:* Flexible schema for topologies and workloads without relational normalization.
- *Cons:* Lacks strong cross-collection transactional constraints; enforcing strict foreign-key integrity between tenants, sandboxes, and users requires custom application-level code.

### Alternative 2: Raw SQL with `asyncpg` (No ORM)
- *Pros:* Maximum raw throughput; zero ORM abstraction overhead.
- *Cons:* High maintenance burden; manual SQL query string concatenation; repetitive manual mapping between SQL tuples and Pydantic models; complex migration management.

### Alternative 3: SQLAlchemy 2.0 with PostgreSQL 16 & Async Repository Pattern (Selected)
- *Pros:*
  - Full relational integrity: Foreign keys, cascade deletions, unique constraints, and check constraints.
  - Native asynchronous I/O via `asyncpg` with connection pooling.
  - Declarative Base models decoupled from domain Pydantic schemas via the Repository Pattern.
  - Managed migrations via Alembic.
  - Dual-driver compatibility: supports PostgreSQL in production and SQLite (`aiosqlite`) for fast unit tests.
- *Cons:* Minor ORM overhead (~3–5%); requires careful session lifecycle management in FastAPI.

---

## 4. Decision Outcome

We choose **SQLAlchemy 2.0 Async with PostgreSQL 16 and the Repository Pattern**.

### Architectural Tenets:
1. **Repository Pattern Boundary:** Domain services (`SandboxService`, `TopologyService`) interact exclusively with abstract repository interfaces (`ISandboxRepository`, `ITopologyRepository`). Direct SQL statements and ORM queries are strictly prohibited inside domain business logic.
2. **SQL-Level Tenant Scoping:** Every repository method signature mandates `tenant_id: UUID`. All generated SQL queries include `WHERE tenant_id = :tenant_id`, guaranteeing zero cross-tenant data leakage.
3. **Session Per Request:** FastAPI dependency injection yields an `AsyncSession` per HTTP request, auto-closing the session and returning connections to the pool upon completion.
4. **JSONB for Semi-Structured Graphs:** Microservice nodes, edges, groups, and workload container statuses are stored as PostgreSQL `JSONB` columns, combining relational foreign-key integrity with schema flexibility for dynamic topologies.

---

## 5. Consequences & Trade-offs

### Positive Consequences
- **Persistence Across Restarts:** Sandboxes, topologies, versions, and audit logs persist indefinitely.
- **Horizontal Scalability:** Multiple FastAPI replicas can now run behind a load balancer pointing to the same PostgreSQL instance.
- **Transaction Rollback:** Multi-table writes (e.g. topology creation + version snapshot + audit log) commit atomically; if an error occurs, the transaction rolls back cleanly.
- **Clean Architecture:** Domain services are decoupled from persistence mechanics.

### Negative Consequences / Mitigations
- **Operational Dependency:** Requires a running PostgreSQL instance in development and production.
  - *Mitigation:* Add `postgres:16-alpine` to `docker-compose.yml` with health checks; provide `aiosqlite` compatibility for local standalone unit test execution.
- **Session Leak Risks:** If database sessions are not cleanly closed, connection pool exhaustion can occur.
  - *Mitigation:* Enforce `async with session.begin()` and FastAPI `yield` dependency patterns ensuring guaranteed session closure.
