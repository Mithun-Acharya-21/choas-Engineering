"""Tenant-scoped project management service."""

import re
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID, uuid4

from backend.app.domains.project.models import (
    ProjectCreateRequest,
    ProjectDeleteResponse,
    ProjectRecord,
    ProjectUpdateRequest,
)
from backend.app.domains.sandbox.models import AuditLogRecord
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import EntityNotFoundException
from backend.app.repositories.project_repository import IProjectRepository


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", name.strip().lower()).strip("-")
    return slug[:64] or f"proj-{uuid4().hex[:6]}"


class ProjectService:
    """Manages tenant-isolated chaos projects with soft deletion."""

    def __init__(
        self,
        project_repo: IProjectRepository,
        audit_repo: IAuditLogRepository,
    ):
        self.repo = project_repo
        self.audit_repo = audit_repo

    async def create_project(
        self,
        request: ProjectCreateRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> ProjectRecord:
        now = datetime.now(timezone.utc)
        slug = request.slug or _slugify(request.name)
        record = ProjectRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            name=request.name.strip(),
            slug=slug,
            description=request.description,
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        created = await self.repo.create(tenant_id=tenant_id, record=record)
        await self.audit_repo.append(
            tenant_id,
            AuditLogRecord(
                tenant_id=tenant_id,
                user_id=user_id,
                action="PROJECT_CREATED",
                resource_type="project",
                resource_id=created.id,
                details={"name": created.name, "slug": created.slug},
            ),
        )
        return created

    async def list_projects(self, tenant_id: UUID) -> List[ProjectRecord]:
        return await self.repo.list_by_tenant(tenant_id=tenant_id, include_deleted=False)

    async def get_project(self, tenant_id: UUID, project_id: UUID) -> ProjectRecord:
        proj = await self.repo.get_by_id(tenant_id=tenant_id, project_id=project_id)
        if not proj:
            raise EntityNotFoundException(
                f"Project '{project_id}' was not found in active tenant."
            )
        return proj

    async def update_project(
        self,
        tenant_id: UUID,
        user_id: UUID,
        project_id: UUID,
        request: ProjectUpdateRequest,
    ) -> ProjectRecord:
        proj = await self.get_project(tenant_id=tenant_id, project_id=project_id)
        if request.name is not None:
            proj.name = request.name.strip()
        if request.description is not None:
            proj.description = request.description
        proj.updated_at = datetime.now(timezone.utc)
        updated = await self.repo.update(tenant_id=tenant_id, record=proj)
        await self.audit_repo.append(
            tenant_id,
            AuditLogRecord(
                tenant_id=tenant_id,
                user_id=user_id,
                action="PROJECT_UPDATED",
                resource_type="project",
                resource_id=updated.id,
                details={"name": updated.name},
            ),
        )
        return updated

    async def delete_project(
        self,
        tenant_id: UUID,
        user_id: UUID,
        project_id: UUID,
    ) -> ProjectDeleteResponse:
        proj = await self.get_project(tenant_id=tenant_id, project_id=project_id)
        now = datetime.now(timezone.utc)
        proj.is_active = False
        proj.deleted_at = now
        proj.updated_at = now
        await self.repo.update(tenant_id=tenant_id, record=proj)
        await self.audit_repo.append(
            tenant_id,
            AuditLogRecord(
                tenant_id=tenant_id,
                user_id=user_id,
                action="PROJECT_DELETED",
                resource_type="project",
                resource_id=proj.id,
                details={"slug": proj.slug},
            ),
        )
        return ProjectDeleteResponse(
            id=proj.id,
            slug=proj.slug,
            is_active=False,
            message=f"Project '{proj.name}' soft-deleted.",
        )
