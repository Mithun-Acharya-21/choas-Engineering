"""Repository interfaces, implementations, and centralized FastAPI dependency providers."""

from backend.app.repositories.base import (
    DatabaseConnectionException,
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
    IRepository,
    RepositoryException,
    TenantIsolationViolationException,
)
from backend.app.repositories.audit_repository import (
    IAuditLogRepository,
    InMemoryAuditLogRepository,
    PostgresAuditLogRepository,
)
from backend.app.repositories.experiment_repository import (
    IExperimentRepository,
    InMemoryExperimentRepository,
    PostgresExperimentRepository,
)
from backend.app.repositories.proxy_repository import (
    InMemoryProxyRepository,
    IProxyRepository,
    PostgresProxyRepository,
)
from backend.app.repositories.sandbox_repository import (
    InMemorySandboxRepository,
    ISandboxRepository,
    PostgresSandboxRepository,
)
from backend.app.repositories.tenant_repository import (
    InMemoryTenantRepository,
    ITenantRepository,
    PostgresTenantRepository,
)
from backend.app.repositories.topology_repository import (
    InMemoryTopologyRepository,
    ITopologyRepository,
    PostgresTopologyRepository,
)
from backend.app.repositories.providers import (
    get_audit_repository,
    get_experiment_repository,
    get_optional_db_session,
    get_proxy_repository,
    get_sandbox_repository,
    get_tenant_repository,
    get_topology_repository,
)

__all__ = [
    "IRepository",
    "RepositoryException",
    "EntityNotFoundException",
    "DuplicateEntityException",
    "TenantIsolationViolationException",
    "IdempotencyConflictException",
    "DatabaseConnectionException",
    "ISandboxRepository",
    "PostgresSandboxRepository",
    "InMemorySandboxRepository",
    "ITopologyRepository",
    "PostgresTopologyRepository",
    "InMemoryTopologyRepository",
    "ITenantRepository",
    "PostgresTenantRepository",
    "InMemoryTenantRepository",
    "IAuditLogRepository",
    "PostgresAuditLogRepository",
    "InMemoryAuditLogRepository",
    "IProxyRepository",
    "PostgresProxyRepository",
    "InMemoryProxyRepository",
    "IExperimentRepository",
    "PostgresExperimentRepository",
    "InMemoryExperimentRepository",
    "get_optional_db_session",
    "get_sandbox_repository",
    "get_topology_repository",
    "get_tenant_repository",
    "get_audit_repository",
    "get_proxy_repository",
    "get_experiment_repository",
]
