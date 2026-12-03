"""Project repository interfaces, PostgreSQL implementation, and in-memory adapter."""

from abc import abstractmethod
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.project import ProjectModel
from backend.app.domains.project.models import ProjectRecord
from backend.app.repositories.base import DuplicateEntityException, EntityNotFoundException, IRepository


class IProjectRepository(IRepository[ProjectRecord]):
    """Abstract interface for tenant-scoped project persistence."""

    @abstractmethod
    async def create(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        pass

    @abstractmethod
    async def get_by_id(self, tenant_id: UUID, project_id: UUID) -> Optional[ProjectRecord]:
        pass

    @abstractmethod
    async def list_by_tenant(
        self, tenant_id: UUID, include_deleted: bool = False
    ) -> List[ProjectRecord]:
        pass

    @abstractmethod
    async def update(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        pass


class PostgresProjectRepository(IProjectRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation."""

    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _to_domain(m: ProjectModel) -> ProjectRecord:
        return ProjectRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            name=m.name,
            slug=m.slug,
            description=m.description,
            is_active=m.is_active,
            deleted_at=m.deleted_at,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )

    @staticmethod
    def _from_domain(r: ProjectRecord) -> ProjectModel:
        return ProjectModel(
            id=r.id,
            tenant_id=r.tenant_id,
            name=r.name,
            slug=r.slug,
            description=r.description,
            is_active=r.is_active,
            deleted_at=r.deleted_at,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    async def create(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        record.tenant_id = tenant_id
        model = self._from_domain(record)
        try:
            async with self.session.begin_nested():
                self.session.add(model)
                await self.session.flush()
            return self._to_domain(model)
        except IntegrityError as exc:
            raise DuplicateEntityException(
                f"Active project with slug '{record.slug}' already exists in tenant."
            ) from exc

    async def get_by_id(self, tenant_id: UUID, project_id: UUID) -> Optional[ProjectRecord]:
        stmt = select(ProjectModel).where(
            ProjectModel.tenant_id == tenant_id,
            ProjectModel.id == project_id,
            ProjectModel.is_active.is_(True),
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._to_domain(model) if model else None

    async def list_by_tenant(
        self, tenant_id: UUID, include_deleted: bool = False
    ) -> List[ProjectRecord]:
        stmt = select(ProjectModel).where(ProjectModel.tenant_id == tenant_id)
        if not include_deleted:
            stmt = stmt.where(ProjectModel.is_active.is_(True))
        stmt = stmt.order_by(ProjectModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._to_domain(m) for m in result.scalars().all()]

    async def update(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        stmt = select(ProjectModel).where(
            ProjectModel.tenant_id == tenant_id,
            ProjectModel.id == record.id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if not model:
            raise EntityNotFoundException(
                f"Project '{record.id}' not found in tenant '{tenant_id}'."
            )
        model.name = record.name
        model.description = record.description
        model.is_active = record.is_active
        model.deleted_at = record.deleted_at
        model.updated_at = record.updated_at
        await self.session.flush()
        return self._to_domain(model)


class InMemoryProjectRepository(IProjectRepository):
    """In-memory adapter for unit testing and explicit in-memory mode."""

    def __init__(self, store: Optional[Dict[UUID, ProjectRecord]] = None):
        self._projects: Dict[UUID, ProjectRecord] = store if store is not None else {}

    async def create(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        for p in self._projects.values():
            if p.tenant_id == tenant_id and p.slug == record.slug and p.is_active:
                raise DuplicateEntityException(
                    f"Active project with slug '{record.slug}' already exists in tenant."
                )
        record.tenant_id = tenant_id
        stored = record.model_copy(deep=True)
        self._projects[stored.id] = stored
        return stored.model_copy(deep=True)

    async def get_by_id(self, tenant_id: UUID, project_id: UUID) -> Optional[ProjectRecord]:
        rec = self._projects.get(project_id)
        if rec and rec.tenant_id == tenant_id and rec.is_active:
            return rec.model_copy(deep=True)
        return None

    async def list_by_tenant(
        self, tenant_id: UUID, include_deleted: bool = False
    ) -> List[ProjectRecord]:
        items = [
            p.model_copy(deep=True)
            for p in self._projects.values()
            if p.tenant_id == tenant_id and (include_deleted or p.is_active)
        ]
        return sorted(items, key=lambda p: p.created_at, reverse=True)

    async def update(self, tenant_id: UUID, record: ProjectRecord) -> ProjectRecord:
        existing = self._projects.get(record.id)
        if not existing or existing.tenant_id != tenant_id:
            raise EntityNotFoundException(
                f"Project '{record.id}' not found in tenant '{tenant_id}'."
            )
        stored = record.model_copy(deep=True)
        self._projects[stored.id] = stored
        return stored.model_copy(deep=True)
