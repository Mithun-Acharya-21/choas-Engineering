"""Audit log repository interface, PostgreSQL implementation, and in-memory adapter."""

from abc import abstractmethod
from typing import Dict, List, Optional
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.audit import AuditLogModel
from backend.app.domains.sandbox.models import AuditLogRecord
from backend.app.repositories.base import IRepository


class IAuditLogRepository(IRepository[AuditLogRecord]):
    """Abstract interface for immutable, append-only tenant audit logging."""

    @abstractmethod
    async def append(self, tenant_id: UUID, log: AuditLogRecord) -> AuditLogRecord:
        """Appends an immutable audit log entry."""
        pass

    @abstractmethod
    async def list_by_tenant(
        self, tenant_id: UUID, limit: int = 100
    ) -> List[AuditLogRecord]:
        """Lists audit logs for a tenant, ordered newest first."""
        pass


class PostgresAuditLogRepository(IAuditLogRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation."""

    def __init__(self, session: AsyncSession):
        self.session = session

    def _to_domain(self, m: AuditLogModel) -> AuditLogRecord:
        return AuditLogRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            user_id=m.user_id,
            action=m.action,
            resource_type=m.resource_type,
            resource_id=m.resource_id,
            client_ip=m.client_ip,
            details=m.details or {},
            created_at=m.created_at,
        )

    def _from_domain(self, r: AuditLogRecord) -> AuditLogModel:
        return AuditLogModel(
            id=r.id,
            tenant_id=r.tenant_id,
            user_id=r.user_id,
            action=r.action,
            resource_type=r.resource_type,
            resource_id=r.resource_id,
            client_ip=r.client_ip,
            details=r.details,
            created_at=r.created_at,
        )

    async def append(self, tenant_id: UUID, log: AuditLogRecord) -> AuditLogRecord:
        log.tenant_id = tenant_id
        model = self._from_domain(log)
        self.session.add(model)
        await self.session.flush()
        return self._to_domain(model)

    async def list_by_tenant(
        self, tenant_id: UUID, limit: int = 100
    ) -> List[AuditLogRecord]:
        stmt = (
            select(AuditLogModel)
            .where(AuditLogModel.tenant_id == tenant_id)
            .order_by(AuditLogModel.created_at.desc())
            .limit(limit)
        )
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]


class InMemoryAuditLogRepository(IAuditLogRepository):
    """In-memory adapter for unit testing and offline development."""

    def __init__(self, flat_store: Optional[List[AuditLogRecord]] = None):
        self._logs: Dict[UUID, List[AuditLogRecord]] = {}
        self._flat_store = flat_store

    async def append(self, tenant_id: UUID, log: AuditLogRecord) -> AuditLogRecord:
        log.tenant_id = tenant_id
        if tenant_id not in self._logs:
            self._logs[tenant_id] = []
        self._logs[tenant_id].append(log)
        if self._flat_store is not None:
            self._flat_store.append(log)
        return log

    async def list_by_tenant(
        self, tenant_id: UUID, limit: int = 100
    ) -> List[AuditLogRecord]:
        items = self._logs.get(tenant_id, [])
        return sorted(items, key=lambda l: l.created_at, reverse=True)[:limit]
