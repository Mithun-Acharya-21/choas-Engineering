"""Proxy repository interfaces, PostgreSQL implementation, and in-memory adapter."""

from abc import abstractmethod
from typing import Dict, List, Optional, Tuple
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.idempotency import IdempotencyRecordModel
from backend.app.db.models.proxy import ToxiproxyProxyModel
from backend.app.domains.proxy.models import ProxyLifecycleState, ProxyRecord
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
    IRepository,
)


class IProxyRepository(IRepository[ProxyRecord]):
    """Abstract interface for tenant-scoped Toxiproxy proxy persistence."""

    @abstractmethod
    async def get_by_id(self, tenant_id: UUID, proxy_id: UUID) -> Optional[ProxyRecord]:
        """Fetches a proxy strictly scoped to tenant_id."""
        pass

    @abstractmethod
    async def get_by_name(
        self,
        tenant_id: UUID,
        name: str,
        include_deleted: bool = False,
    ) -> Optional[ProxyRecord]:
        """Fetches a proxy by logical name within tenant_id."""
        pass

    @abstractmethod
    async def list_by_tenant(
        self,
        tenant_id: UUID,
        sandbox_id: Optional[UUID] = None,
        include_deleted: bool = False,
    ) -> List[ProxyRecord]:
        """Lists proxies owned by tenant_id, optionally filtered by sandbox_id."""
        pass

    @abstractmethod
    async def create(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        """Persists a new proxy ownership record."""
        pass

    @abstractmethod
    async def update(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        """Updates an existing tenant-owned proxy record."""
        pass

    @abstractmethod
    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        proxy_record: ProxyRecord,
    ) -> Tuple[ProxyRecord, bool]:
        """Atomically checks idempotency key or creates a CREATING proxy record."""
        pass


class PostgresProxyRepository(IProxyRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation for proxy ownership."""

    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _to_domain(m: ToxiproxyProxyModel) -> ProxyRecord:
        return ProxyRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            sandbox_id=m.sandbox_id,
            name=m.name,
            toxiproxy_name=m.toxiproxy_name,
            listen_host=m.listen_host,
            listen_port=m.listen_port,
            upstream_host=m.upstream_host,
            upstream_port=m.upstream_port,
            enabled=m.enabled,
            status=ProxyLifecycleState(m.status),
            idempotency_key=m.idempotency_key,
            config_metadata=m.config_metadata or {},
            error_summary=m.error_summary,
            deleted_at=m.deleted_at,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )

    @staticmethod
    def _from_domain(r: ProxyRecord) -> ToxiproxyProxyModel:
        return ToxiproxyProxyModel(
            id=r.id,
            tenant_id=r.tenant_id,
            sandbox_id=r.sandbox_id,
            name=r.name,
            toxiproxy_name=r.toxiproxy_name,
            listen_host=r.listen_host,
            listen_port=r.listen_port,
            upstream_host=r.upstream_host,
            upstream_port=r.upstream_port,
            enabled=r.enabled,
            status=r.status.value if isinstance(r.status, ProxyLifecycleState) else str(r.status),
            idempotency_key=r.idempotency_key,
            config_metadata=r.config_metadata,
            error_summary=r.error_summary,
            deleted_at=r.deleted_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    async def get_by_id(self, tenant_id: UUID, proxy_id: UUID) -> Optional[ProxyRecord]:
        stmt = select(ToxiproxyProxyModel).where(
            ToxiproxyProxyModel.tenant_id == tenant_id,
            ToxiproxyProxyModel.id == proxy_id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def get_by_name(
        self,
        tenant_id: UUID,
        name: str,
        include_deleted: bool = False,
    ) -> Optional[ProxyRecord]:
        stmt = select(ToxiproxyProxyModel).where(
            ToxiproxyProxyModel.tenant_id == tenant_id,
            ToxiproxyProxyModel.name == name,
        )
        if not include_deleted:
            stmt = stmt.where(ToxiproxyProxyModel.status != ProxyLifecycleState.DELETED.value)
        stmt = stmt.order_by(ToxiproxyProxyModel.created_at.desc())
        result = await self.session.execute(stmt)
        model = result.scalars().first()
        return self._to_domain(model) if model else None

    async def list_by_tenant(
        self,
        tenant_id: UUID,
        sandbox_id: Optional[UUID] = None,
        include_deleted: bool = False,
    ) -> List[ProxyRecord]:
        stmt = select(ToxiproxyProxyModel).where(ToxiproxyProxyModel.tenant_id == tenant_id)
        if sandbox_id is not None:
            stmt = stmt.where(ToxiproxyProxyModel.sandbox_id == sandbox_id)
        if not include_deleted:
            stmt = stmt.where(ToxiproxyProxyModel.status != ProxyLifecycleState.DELETED.value)
        stmt = stmt.order_by(ToxiproxyProxyModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]

    async def create(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        record.tenant_id = tenant_id
        model = self._from_domain(record)
        try:
            async with self.session.begin_nested():
                self.session.add(model)
                await self.session.flush()
            return self._to_domain(model)
        except IntegrityError as exc:
            raise DuplicateEntityException(
                f"Active proxy with name '{record.name}' already exists in tenant."
            ) from exc

    async def update(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        stmt = select(ToxiproxyProxyModel).where(
            ToxiproxyProxyModel.tenant_id == tenant_id,
            ToxiproxyProxyModel.id == record.id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if not model:
            raise EntityNotFoundException(
                f"Proxy '{record.id}' not found in tenant '{tenant_id}'."
            )

        model.sandbox_id = record.sandbox_id
        model.name = record.name
        model.toxiproxy_name = record.toxiproxy_name
        model.listen_host = record.listen_host
        model.listen_port = record.listen_port
        model.upstream_host = record.upstream_host
        model.upstream_port = record.upstream_port
        model.enabled = record.enabled
        model.status = (
            record.status.value if isinstance(record.status, ProxyLifecycleState) else str(record.status)
        )
        model.idempotency_key = record.idempotency_key
        model.config_metadata = record.config_metadata
        model.error_summary = record.error_summary
        model.deleted_at = record.deleted_at
        model.updated_at = record.updated_at

        await self.session.flush()
        return self._to_domain(model)

    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        proxy_record: ProxyRecord,
    ) -> Tuple[ProxyRecord, bool]:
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
            if existing_idempotency.resource_id:
                existing_proxy = await self.get_by_id(tenant_id, existing_idempotency.resource_id)
                if existing_proxy:
                    return (existing_proxy, True)

        try:
            async with self.session.begin_nested():
                idemp_model = IdempotencyRecordModel(
                    tenant_id=tenant_id,
                    idempotency_key=idempotency_key,
                    request_hash=request_hash,
                    resource_id=proxy_record.id,
                    execution_status="STARTED",
                    response_payload={"proxy_id": str(proxy_record.id)},
                )
                self.session.add(idemp_model)

                proxy_record.tenant_id = tenant_id
                proxy_record.idempotency_key = idempotency_key
                proxy_model = self._from_domain(proxy_record)
                self.session.add(proxy_model)
                await self.session.flush()
            return (self._to_domain(proxy_model), False)
        except IntegrityError as exc:
            result = await self.session.execute(stmt)
            existing_idempotency = result.scalar_one_or_none()
            if existing_idempotency:
                if existing_idempotency.request_hash != request_hash:
                    raise IdempotencyConflictException(
                        f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                    )
                if existing_idempotency.resource_id:
                    existing_proxy = await self.get_by_id(tenant_id, existing_idempotency.resource_id)
                    if existing_proxy:
                        return (existing_proxy, True)
            raise DuplicateEntityException(
                f"Active proxy with name '{proxy_record.name}' already exists in tenant."
            ) from exc


class InMemoryProxyRepository(IProxyRepository):
    """In-memory adapter for unit testing and explicit in-memory mode."""

    def __init__(
        self,
        store: Optional[Dict[UUID, ProxyRecord]] = None,
        idempotency_store: Optional[Dict[Tuple[UUID, str], Tuple[str, UUID]]] = None,
    ):
        self._proxies: Dict[UUID, ProxyRecord] = store if store is not None else {}
        self._idempotency: Dict[Tuple[UUID, str], Tuple[str, UUID]] = (
            idempotency_store if idempotency_store is not None else {}
        )

    async def get_by_id(self, tenant_id: UUID, proxy_id: UUID) -> Optional[ProxyRecord]:
        rec = self._proxies.get(proxy_id)
        if rec and rec.tenant_id == tenant_id:
            return rec.model_copy(deep=True)
        return None

    async def get_by_name(
        self,
        tenant_id: UUID,
        name: str,
        include_deleted: bool = False,
    ) -> Optional[ProxyRecord]:
        matches = [
            p
            for p in self._proxies.values()
            if p.tenant_id == tenant_id
            and p.name == name
            and (include_deleted or p.status != ProxyLifecycleState.DELETED)
        ]
        if not matches:
            return None
        matches.sort(key=lambda p: p.created_at, reverse=True)
        return matches[0].model_copy(deep=True)

    async def list_by_tenant(
        self,
        tenant_id: UUID,
        sandbox_id: Optional[UUID] = None,
        include_deleted: bool = False,
    ) -> List[ProxyRecord]:
        results = [
            p.model_copy(deep=True)
            for p in self._proxies.values()
            if p.tenant_id == tenant_id
            and (sandbox_id is None or p.sandbox_id == sandbox_id)
            and (include_deleted or p.status != ProxyLifecycleState.DELETED)
        ]
        return sorted(results, key=lambda p: p.created_at, reverse=True)

    async def create(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        existing = await self.get_by_name(tenant_id, record.name, include_deleted=False)
        if existing:
            raise DuplicateEntityException(
                f"Active proxy with name '{record.name}' already exists in tenant."
            )
        record.tenant_id = tenant_id
        stored = record.model_copy(deep=True)
        self._proxies[stored.id] = stored
        return stored.model_copy(deep=True)

    async def update(self, tenant_id: UUID, record: ProxyRecord) -> ProxyRecord:
        existing = self._proxies.get(record.id)
        if not existing or existing.tenant_id != tenant_id:
            raise EntityNotFoundException(
                f"Proxy '{record.id}' not found in tenant '{tenant_id}'."
            )
        stored = record.model_copy(deep=True)
        self._proxies[stored.id] = stored
        return stored.model_copy(deep=True)

    async def check_and_create_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        proxy_record: ProxyRecord,
    ) -> Tuple[ProxyRecord, bool]:
        key = (tenant_id, idempotency_key)
        if key in self._idempotency:
            existing_hash, existing_id = self._idempotency[key]
            if existing_hash != request_hash:
                raise IdempotencyConflictException(
                    f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                )
            existing = await self.get_by_id(tenant_id, existing_id)
            if existing:
                return (existing, True)

        created = await self.create(tenant_id, proxy_record)
        self._idempotency[key] = (request_hash, created.id)
        return (created, False)
