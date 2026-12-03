"""Centralized FastAPI dependency providers for database sessions and repositories."""

import asyncio
from typing import AsyncGenerator, Dict, Optional, Tuple
from uuid import UUID
from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.core.config import settings, validate_persistence_configuration
from backend.app.core.database import db_manager
from backend.app.repositories.audit_repository import (
    IAuditLogRepository,
    InMemoryAuditLogRepository,
    PostgresAuditLogRepository,
)
from backend.app.repositories.tenant_repository import (
    InMemoryTenantRepository,
    ITenantRepository,
    PostgresTenantRepository,
)
from backend.app.repositories.project_repository import (
    IProjectRepository,
    InMemoryProjectRepository,
    PostgresProjectRepository,
)
from backend.app.repositories.sandbox_repository import (
    InMemorySandboxRepository,
    ISandboxRepository,
    PostgresSandboxRepository,
)
from backend.app.repositories.topology_repository import (
    InMemoryTopologyRepository,
    ITopologyRepository,
    PostgresTopologyRepository,
)
from backend.app.repositories.proxy_repository import (
    InMemoryProxyRepository,
    IProxyRepository,
    PostgresProxyRepository,
)
from backend.app.repositories.experiment_repository import (
    IExperimentRepository,
    InMemoryExperimentRepository,
    PostgresExperimentRepository,
)
from backend.app.domains.experiment.models import ExperimentRecord, ExperimentRunRecord
from backend.app.domains.project.models import ProjectRecord
from backend.app.domains.proxy.models import ProxyRecord


async def get_optional_db_session() -> AsyncGenerator[Optional[AsyncSession], None]:
    """Yields a single request-scoped AsyncSession in database mode, or None in explicit in-memory mode.

    - Enforces R3/R4 production persistence rules (never falls back silently to memory).
    - Guarantees commit on success, rollback on exception, and session closure.
    """
    mode = validate_persistence_configuration(
        app_env=settings.APP_ENV,
        persistence_backend=settings.PERSISTENCE_BACKEND,
        database_url=settings.DATABASE_URL,
    )

    if mode == "in_memory":
        yield None
        return

    current_loop = asyncio.get_running_loop()
    if not db_manager.is_ready_for(settings.DATABASE_URL, current_loop):
        if settings.APP_ENV.strip().lower() == "production":
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database connection is not available in production.",
            )
        await db_manager.initialize()
        if not db_manager.is_ready_for(settings.DATABASE_URL, current_loop):
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Database connection unavailable; no fallback to in-memory persistence is permitted.",
            )

    async with db_manager.session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


_IN_MEMORY_IDEMPOTENCY_STORE: Dict[Tuple[UUID, str], Tuple[str, UUID]] = {}
_IN_MEMORY_PROXY_DB: Dict[UUID, ProxyRecord] = {}
_IN_MEMORY_PROXY_IDEMPOTENCY_STORE: Dict[Tuple[UUID, str], Tuple[str, UUID]] = {}
_IN_MEMORY_EXPERIMENTS_DB: Dict[UUID, ExperimentRecord] = {}
_IN_MEMORY_EXPERIMENT_RUNS_DB: Dict[UUID, ExperimentRunRecord] = {}
_IN_MEMORY_EXPERIMENT_IDEMPOTENCY_STORE: Dict[Tuple[UUID, str], Tuple[str, UUID]] = {}
_IN_MEMORY_PROJECTS_DB: Dict[UUID, ProjectRecord] = {}
_IN_MEMORY_TENANT_REPO: InMemoryTenantRepository = InMemoryTenantRepository()


def _get_in_memory_sandbox_repo() -> InMemorySandboxRepository:
    from backend.app.domains.sandbox.service import _SANDBOX_DB
    return InMemorySandboxRepository(
        store=_SANDBOX_DB,
        idempotency_store=_IN_MEMORY_IDEMPOTENCY_STORE,
    )


def _get_in_memory_topology_repo() -> InMemoryTopologyRepository:
    from backend.app.domains.topology.service import _TOPOLOGY_DB, _TOPOLOGY_VERSIONS
    return InMemoryTopologyRepository(store=_TOPOLOGY_DB, versions_store=_TOPOLOGY_VERSIONS)


def _get_in_memory_audit_repo() -> InMemoryAuditLogRepository:
    from backend.app.domains.sandbox.service import _AUDIT_LOGS
    return InMemoryAuditLogRepository(flat_store=_AUDIT_LOGS)


def get_sandbox_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> ISandboxRepository:
    """Provides PostgresSandboxRepository in database mode, or InMemorySandboxRepository in memory mode."""
    if session is not None:
        return PostgresSandboxRepository(session)
    return _get_in_memory_sandbox_repo()


def get_topology_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> ITopologyRepository:
    """Provides PostgresTopologyRepository in database mode, or InMemoryTopologyRepository in memory mode."""
    if session is not None:
        return PostgresTopologyRepository(session)
    return _get_in_memory_topology_repo()


def get_audit_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> IAuditLogRepository:
    """Provides PostgresAuditLogRepository in database mode, or InMemoryAuditLogRepository in memory mode."""
    if session is not None:
        return PostgresAuditLogRepository(session)
    return _get_in_memory_audit_repo()


def get_proxy_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> IProxyRepository:
    """Provides PostgresProxyRepository in database mode, or InMemoryProxyRepository in memory mode."""
    if session is not None:
        return PostgresProxyRepository(session)
    return InMemoryProxyRepository(
        store=_IN_MEMORY_PROXY_DB,
        idempotency_store=_IN_MEMORY_PROXY_IDEMPOTENCY_STORE,
    )


def get_experiment_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> IExperimentRepository:
    """Provides PostgresExperimentRepository in database mode, or InMemoryExperimentRepository in memory mode."""
    if session is not None:
        return PostgresExperimentRepository(session)
    return InMemoryExperimentRepository(
        experiments_store=_IN_MEMORY_EXPERIMENTS_DB,
        runs_store=_IN_MEMORY_EXPERIMENT_RUNS_DB,
        idempotency_store=_IN_MEMORY_EXPERIMENT_IDEMPOTENCY_STORE,
    )


def get_tenant_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> Optional[ITenantRepository]:
    """Provides PostgresTenantRepository in database mode, or None in explicit non-production in-memory mode."""
    if session is not None:
        return PostgresTenantRepository(session)
    return None


def get_identity_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> ITenantRepository:
    """Provides PostgresTenantRepository in database mode, or shared InMemoryTenantRepository in memory mode."""
    if session is not None:
        return PostgresTenantRepository(session)
    return _IN_MEMORY_TENANT_REPO


def get_project_repository(
    session: Optional[AsyncSession] = Depends(get_optional_db_session),
) -> IProjectRepository:
    """Provides PostgresProjectRepository in database mode, or InMemoryProjectRepository in memory mode."""
    if session is not None:
        return PostgresProjectRepository(session)
    return InMemoryProjectRepository(store=_IN_MEMORY_PROJECTS_DB)
