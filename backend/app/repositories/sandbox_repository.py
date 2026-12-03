"""Sandbox repository interfaces, PostgreSQL implementation, and in-memory adapter."""

from abc import abstractmethod
from typing import Dict, List, Optional, Tuple
from uuid import UUID
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.idempotency import IdempotencyRecordModel
from backend.app.db.models.sandbox import SandboxModel
from backend.app.domains.sandbox.models import (
    K8sPodStatus,
    K8sWorkloadStatus,
    ResourceProfile,
    SandboxLifecycleState,
    SandboxRecord,
)
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
    IRepository,
)


class ISandboxRepository(IRepository[SandboxRecord]):
    """Abstract interface for sandbox persistence with zero-trust tenant isolation."""

    @abstractmethod
    async def get_by_id(self, tenant_id: UUID, sandbox_id: UUID) -> Optional[SandboxRecord]:
        """Fetches a sandbox strictly scoped to tenant_id."""
        pass

    @abstractmethod
    async def get_by_namespace(self, tenant_id: UUID, namespace: str) -> Optional[SandboxRecord]:
        """Fetches a sandbox by its unique Kubernetes namespace."""
        pass

    @abstractmethod
    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[SandboxRecord]:
        """Lists sandboxes for a tenant, optionally filtered by project."""
        pass

    @abstractmethod
    async def create(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        """Persists a new sandbox record."""
        pass

    @abstractmethod
    async def update(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        """Updates an existing sandbox record."""
        pass

    @abstractmethod
    async def delete(self, tenant_id: UUID, sandbox_id: UUID) -> bool:
        """Deletes a sandbox record."""
        pass

    @abstractmethod
    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        sandbox_record: SandboxRecord,
    ) -> Tuple[SandboxRecord, bool]:
        """Transactionally checks for existing idempotency key or creates resource atomically.

        Returns: (SandboxRecord, is_existing: bool)
        """
        pass

    @abstractmethod
    async def get_idempotent_resource(
        self, tenant_id: UUID, idempotency_key: str
    ) -> Optional[UUID]:
        """Looks up an existing resource ID by tenant and idempotency key."""
        pass

    @abstractmethod
    async def list_all_for_reconciliation(self) -> List[SandboxRecord]:
        """Lists sandboxes across tenants for system watchdog reconciliation."""
        pass


class PostgresSandboxRepository(ISandboxRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation."""

    def __init__(self, session: AsyncSession):
        self.session = session

    def _to_domain(self, m: SandboxModel) -> SandboxRecord:
        workloads = [K8sWorkloadStatus(**w) for w in (m.workloads or [])]
        return SandboxRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            project_id=m.project_id,
            name=m.name,
            k8s_namespace=m.k8s_namespace,
            cluster_id=m.cluster_id,
            topology_id=m.topology_id,
            resource_profile=ResourceProfile(**m.resource_profile),
            status=SandboxLifecycleState(m.status),
            idempotency_key=m.idempotency_key,
            workloads=workloads,
            is_isolated=m.is_isolated,
            error_summary=m.error_summary,
            expires_at=m.expires_at,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )

    def _from_domain(self, r: SandboxRecord) -> SandboxModel:
        return SandboxModel(
            id=r.id,
            tenant_id=r.tenant_id,
            project_id=r.project_id,
            name=r.name,
            k8s_namespace=r.k8s_namespace,
            cluster_id=r.cluster_id,
            topology_id=r.topology_id,
            resource_profile=r.resource_profile.model_dump(),
            status=r.status.value,
            idempotency_key=r.idempotency_key,
            workloads=[w.model_dump() for w in r.workloads],
            is_isolated=r.is_isolated,
            error_summary=r.error_summary,
            expires_at=r.expires_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    async def get_by_id(self, tenant_id: UUID, sandbox_id: UUID) -> Optional[SandboxRecord]:
        stmt = (
            select(SandboxModel)
            .where(SandboxModel.tenant_id == tenant_id)
            .where(SandboxModel.id == sandbox_id)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def get_by_namespace(self, tenant_id: UUID, namespace: str) -> Optional[SandboxRecord]:
        stmt = (
            select(SandboxModel)
            .where(SandboxModel.tenant_id == tenant_id)
            .where(SandboxModel.k8s_namespace == namespace)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[SandboxRecord]:
        stmt = select(SandboxModel).where(SandboxModel.tenant_id == tenant_id)
        if project_id:
            stmt = stmt.where(SandboxModel.project_id == project_id)
        stmt = stmt.order_by(SandboxModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]

    async def create(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        record.tenant_id = tenant_id
        model = self._from_domain(record)
        self.session.add(model)
        await self.session.flush()
        return self._to_domain(model)

    async def update(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        stmt = (
            select(SandboxModel)
            .where(SandboxModel.tenant_id == tenant_id)
            .where(SandboxModel.id == record.id)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if not model:
            raise EntityNotFoundException(f"Sandbox '{record.id}' not found for tenant '{tenant_id}'.")

        model.name = record.name
        model.status = record.status.value
        model.topology_id = UUID(str(record.topology_id)) if record.topology_id else None
        model.workloads = [w.model_dump() for w in record.workloads]
        model.is_isolated = record.is_isolated
        model.error_summary = record.error_summary
        model.expires_at = record.expires_at
        model.updated_at = record.updated_at

        await self.session.flush()
        return self._to_domain(model)

    async def delete(self, tenant_id: UUID, sandbox_id: UUID) -> bool:
        stmt = (
            delete(SandboxModel)
            .where(SandboxModel.tenant_id == tenant_id)
            .where(SandboxModel.id == sandbox_id)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount > 0

    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        sandbox_record: SandboxRecord,
    ) -> Tuple[SandboxRecord, bool]:
        # 1. Check existing idempotency record scoped to tenant
        stmt = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.tenant_id == tenant_id,
            IdempotencyRecordModel.idempotency_key == idempotency_key,
        )
        result = await self.session.execute(stmt)
        existing_idempotency = result.scalar_one_or_none()

        if existing_idempotency:
            if existing_idempotency.request_hash != request_hash:
                raise IdempotencyConflictException(
                    f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                )
            # Same key, same hash -> fetch existing sandbox
            if existing_idempotency.resource_id:
                existing_sb = await self.get_by_id(tenant_id, existing_idempotency.resource_id)
                if existing_sb:
                    return (existing_sb, True)

        # 2. Key does not exist: create IdempotencyRecord + Sandbox atomically inside a savepoint
        #    so concurrent duplicate requests hitting uq_tenant_idempotency_key resolve cleanly.
        try:
            async with self.session.begin_nested():
                idemp_model = IdempotencyRecordModel(
                    tenant_id=tenant_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    resource_id=sandbox_record.id,
                    execution_status="STARTED",
                    response_payload={"sandbox_id": str(sandbox_record.id)},
                )
                self.session.add(idemp_model)

                sandbox_record.tenant_id = tenant_id
                sandbox_model = self._from_domain(sandbox_record)
                sandbox_model.idempotency_key = idempotency_key
                self.session.add(sandbox_model)
                await self.session.flush()
            return (self._to_domain(sandbox_model), False)
        except IntegrityError:
            # Concurrent request won the race; re-read committed/in-flight idempotency record
            result = await self.session.execute(stmt)
            existing_idempotency = result.scalar_one_or_none()
            if existing_idempotency:
                if existing_idempotency.request_hash != request_hash:
                    raise IdempotencyConflictException(
                        f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                    )
                if existing_idempotency.resource_id:
                    existing_sb = await self.get_by_id(tenant_id, existing_idempotency.resource_id)
                    if existing_sb:
                        return (existing_sb, True)
            raise

    async def get_idempotent_resource(
        self, tenant_id: UUID, idempotency_key: str
    ) -> Optional[UUID]:
        stmt = select(IdempotencyRecordModel.resource_id).where(
            IdempotencyRecordModel.tenant_id == tenant_id,
            IdempotencyRecordModel.idempotency_key == idempotency_key,
        )
        result = await self.session.execute(stmt)
        return result.scalar_one_or_none()

    async def list_all_for_reconciliation(self) -> List[SandboxRecord]:
        stmt = select(SandboxModel).order_by(SandboxModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]


class InMemorySandboxRepository(ISandboxRepository):
    """In-memory adapter for unit testing and offline development."""

    def __init__(
        self,
        store: Optional[Dict[UUID, SandboxRecord]] = None,
        idempotency_store: Optional[Dict[Tuple[UUID, str], Tuple[str, UUID]]] = None,
    ):
        self._sandboxes: Dict[UUID, SandboxRecord] = store if store is not None else {}
        self._idempotency: Dict[Tuple[UUID, str], Tuple[str, UUID]] = (
            idempotency_store if idempotency_store is not None else {}
        )

    async def get_by_id(self, tenant_id: UUID, sandbox_id: UUID) -> Optional[SandboxRecord]:
        s = self._sandboxes.get(sandbox_id)
        if s and s.tenant_id == tenant_id:
            return s
        return None

    async def get_by_namespace(self, tenant_id: UUID, namespace: str) -> Optional[SandboxRecord]:
        for s in self._sandboxes.values():
            if s.tenant_id == tenant_id and s.k8s_namespace == namespace:
                return s
        return None

    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[SandboxRecord]:
        results = [s for s in self._sandboxes.values() if s.tenant_id == tenant_id]
        if project_id:
            results = [s for s in results if s.project_id == project_id]
        return sorted(results, key=lambda s: s.created_at, reverse=True)

    async def create(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        record.tenant_id = tenant_id
        self._sandboxes[record.id] = record
        return record

    async def update(self, tenant_id: UUID, record: SandboxRecord) -> SandboxRecord:
        existing = await self.get_by_id(tenant_id, record.id)
        if not existing:
            raise EntityNotFoundException(f"Sandbox '{record.id}' not found for tenant '{tenant_id}'.")
        self._sandboxes[record.id] = record
        return record

    async def delete(self, tenant_id: UUID, sandbox_id: UUID) -> bool:
        existing = await self.get_by_id(tenant_id, sandbox_id)
        if existing:
            del self._sandboxes[sandbox_id]
            return True
        return False

    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        sandbox_record: SandboxRecord,
    ) -> Tuple[SandboxRecord, bool]:
        key = (tenant_id, idempotency_key)
        if key in self._idempotency:
            stored_hash, resource_id = self._idempotency[key]
            if stored_hash != request_hash:
                raise IdempotencyConflictException(
                    f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                )
            existing = await self.get_by_id(tenant_id, resource_id)
            if existing:
                return (existing, True)

        self._idempotency[key] = (request_hash, sandbox_record.id)
        self._sandboxes[sandbox_record.id] = sandbox_record
        return (sandbox_record, False)

    async def get_idempotent_resource(
        self, tenant_id: UUID, idempotency_key: str
    ) -> Optional[UUID]:
        key = (tenant_id, idempotency_key)
        item = self._idempotency.get(key)
        return item[1] if item else None

    async def list_all_for_reconciliation(self) -> List[SandboxRecord]:
        return list(self._sandboxes.values())
