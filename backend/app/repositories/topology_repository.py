"""Topology repository interfaces, PostgreSQL implementation, and in-memory adapter."""

from abc import abstractmethod
from typing import Dict, List, Optional
from uuid import UUID
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.topology import TopologyModel, TopologyVersionModel
from backend.app.domains.topology.models import (
    TopologyEdge,
    TopologyGroup,
    TopologyNode,
    TopologyRecord,
    TopologyVersionRecord,
)
from backend.app.repositories.base import EntityNotFoundException, IRepository


class ITopologyRepository(IRepository[TopologyRecord]):
    """Abstract interface for topology and version persistence with strict tenant isolation."""

    @abstractmethod
    async def get_by_id(self, tenant_id: UUID, topology_id: UUID) -> Optional[TopologyRecord]:
        """Fetches a topology strictly scoped to tenant_id."""
        pass

    @abstractmethod
    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[TopologyRecord]:
        """Lists topologies for a tenant, optionally filtered by project."""
        pass

    @abstractmethod
    async def create(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        """Persists a new topology record."""
        pass

    @abstractmethod
    async def update(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        """Updates an existing topology record."""
        pass

    @abstractmethod
    async def delete(self, tenant_id: UUID, topology_id: UUID) -> bool:
        """Deletes a topology and its cascading version history."""
        pass

    @abstractmethod
    async def get_versions(
        self, tenant_id: UUID, topology_id: UUID
    ) -> List[TopologyVersionRecord]:
        """Fetches immutable version history for a topology."""
        pass

    @abstractmethod
    async def add_version(
        self, tenant_id: UUID, version_record: TopologyVersionRecord
    ) -> TopologyVersionRecord:
        """Appends an immutable version snapshot."""
        pass


class PostgresTopologyRepository(ITopologyRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation."""

    def __init__(self, session: AsyncSession):
        self.session = session

    def _to_domain(self, m: TopologyModel) -> TopologyRecord:
        nodes = [TopologyNode(**n) for n in (m.nodes or [])]
        edges = [TopologyEdge(**e) for e in (m.edges or [])]
        groups = [TopologyGroup(**g) for g in (m.groups or [])]
        return TopologyRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            project_id=m.project_id,
            name=m.name,
            description=m.description,
            version=m.version,
            nodes=nodes,
            edges=edges,
            groups=groups,
            created_at=m.created_at,
            updated_at=m.updated_at,
            created_by=m.created_by,
        )

    def _from_domain(self, r: TopologyRecord) -> TopologyModel:
        return TopologyModel(
            id=r.id,
            tenant_id=r.tenant_id,
            project_id=r.project_id,
            name=r.name,
            description=r.description,
            version=r.version,
            nodes=[n.model_dump() for n in r.nodes],
            edges=[e.model_dump() for e in r.edges],
            groups=[g.model_dump() for g in r.groups],
            created_at=r.created_at,
            updated_at=r.updated_at,
            created_by=r.created_by,
        )

    def _version_to_domain(self, v: TopologyVersionModel) -> TopologyVersionRecord:
        nodes = [TopologyNode(**n) for n in (v.nodes or [])]
        edges = [TopologyEdge(**e) for e in (v.edges or [])]
        groups = [TopologyGroup(**g) for g in (v.groups or [])]
        return TopologyVersionRecord(
            id=v.id,
            topology_id=v.topology_id,
            version=v.version,
            name=v.name,
            nodes=nodes,
            edges=edges,
            groups=groups,
            created_at=v.created_at,
            created_by=v.created_by,
        )

    def _version_from_domain(self, v: TopologyVersionRecord) -> TopologyVersionModel:
        return TopologyVersionModel(
            id=v.id,
            topology_id=v.topology_id,
            version=v.version,
            name=v.name,
            nodes=[n.model_dump() for n in v.nodes],
            edges=[e.model_dump() for e in v.edges],
            groups=[g.model_dump() for g in v.groups],
            created_at=v.created_at,
            created_by=v.created_by,
        )

    async def get_by_id(self, tenant_id: UUID, topology_id: UUID) -> Optional[TopologyRecord]:
        stmt = (
            select(TopologyModel)
            .where(TopologyModel.tenant_id == tenant_id)
            .where(TopologyModel.id == topology_id)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[TopologyRecord]:
        stmt = select(TopologyModel).where(TopologyModel.tenant_id == tenant_id)
        if project_id:
            stmt = stmt.where(TopologyModel.project_id == project_id)
        stmt = stmt.order_by(TopologyModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]

    async def create(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        record.tenant_id = tenant_id
        model = self._from_domain(record)
        self.session.add(model)
        await self.session.flush()
        return self._to_domain(model)

    async def update(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        stmt = (
            select(TopologyModel)
            .where(TopologyModel.tenant_id == tenant_id)
            .where(TopologyModel.id == record.id)
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if not model:
            raise EntityNotFoundException(f"Topology '{record.id}' not found for tenant '{tenant_id}'.")

        model.name = record.name
        model.description = record.description
        model.version = record.version
        model.nodes = [n.model_dump() for n in record.nodes]
        model.edges = [e.model_dump() for e in record.edges]
        model.groups = [g.model_dump() for g in record.groups]
        model.updated_at = record.updated_at

        await self.session.flush()
        return self._to_domain(model)

    async def delete(self, tenant_id: UUID, topology_id: UUID) -> bool:
        stmt = (
            delete(TopologyModel)
            .where(TopologyModel.tenant_id == tenant_id)
            .where(TopologyModel.id == topology_id)
        )
        result = await self.session.execute(stmt)
        await self.session.flush()
        return result.rowcount > 0

    async def get_versions(
        self, tenant_id: UUID, topology_id: UUID
    ) -> List[TopologyVersionRecord]:
        # Enforce that parent topology belongs to tenant first
        parent = await self.get_by_id(tenant_id, topology_id)
        if not parent:
            return []

        stmt = (
            select(TopologyVersionModel)
            .where(TopologyVersionModel.topology_id == topology_id)
            .order_by(TopologyVersionModel.version.desc())
        )
        result = await self.session.execute(stmt)
        return [self._version_to_domain(v) for v in result.scalars().all()]

    async def add_version(
        self, tenant_id: UUID, version_record: TopologyVersionRecord
    ) -> TopologyVersionRecord:
        # Enforce tenant ownership of parent topology
        parent = await self.get_by_id(tenant_id, version_record.topology_id)
        if not parent:
            raise EntityNotFoundException(
                f"Parent topology '{version_record.topology_id}' not found for tenant '{tenant_id}'."
            )

        model = self._version_from_domain(version_record)
        self.session.add(model)
        await self.session.flush()
        return self._version_to_domain(model)


class InMemoryTopologyRepository(ITopologyRepository):
    """In-memory adapter for unit testing and offline development."""

    def __init__(
        self,
        store: Optional[Dict[UUID, TopologyRecord]] = None,
        versions_store: Optional[Dict[UUID, List[TopologyVersionRecord]]] = None,
    ):
        self._topologies: Dict[UUID, TopologyRecord] = store if store is not None else {}
        self._versions: Dict[UUID, List[TopologyVersionRecord]] = (
            versions_store if versions_store is not None else {}
        )

    async def get_by_id(self, tenant_id: UUID, topology_id: UUID) -> Optional[TopologyRecord]:
        t = self._topologies.get(topology_id)
        if t and t.tenant_id == tenant_id:
            return t
        return None

    async def list_by_tenant(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[TopologyRecord]:
        results = [t for t in self._topologies.values() if t.tenant_id == tenant_id]
        if project_id:
            results = [t for t in results if t.project_id == project_id]
        return sorted(results, key=lambda t: t.created_at, reverse=True)

    async def create(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        record.tenant_id = tenant_id
        self._topologies[record.id] = record
        return record

    async def update(self, tenant_id: UUID, record: TopologyRecord) -> TopologyRecord:
        existing = await self.get_by_id(tenant_id, record.id)
        if not existing:
            raise EntityNotFoundException(f"Topology '{record.id}' not found for tenant '{tenant_id}'.")
        self._topologies[record.id] = record
        return record

    async def delete(self, tenant_id: UUID, topology_id: UUID) -> bool:
        existing = await self.get_by_id(tenant_id, topology_id)
        if existing:
            del self._topologies[topology_id]
            if topology_id in self._versions:
                del self._versions[topology_id]
            return True
        return False

    async def get_versions(
        self, tenant_id: UUID, topology_id: UUID
    ) -> List[TopologyVersionRecord]:
        parent = await self.get_by_id(tenant_id, topology_id)
        if not parent:
            return []
        return sorted(self._versions.get(topology_id, []), key=lambda v: v.version, reverse=True)

    async def add_version(
        self, tenant_id: UUID, version_record: TopologyVersionRecord
    ) -> TopologyVersionRecord:
        parent = await self.get_by_id(tenant_id, version_record.topology_id)
        if not parent:
            raise EntityNotFoundException(
                f"Parent topology '{version_record.topology_id}' not found for tenant '{tenant_id}'."
            )
        if version_record.topology_id not in self._versions:
            self._versions[version_record.topology_id] = []
        self._versions[version_record.topology_id].append(version_record)
        return version_record
