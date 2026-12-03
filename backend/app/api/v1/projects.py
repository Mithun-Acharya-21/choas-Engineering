"""FastAPI REST endpoints for tenant-scoped project management."""

from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.app.domains.auth.dependencies import (
    AuthContext,
    require_sandbox_operator,
    require_sandbox_viewer,
)
from backend.app.domains.project.models import (
    ProjectCreateRequest,
    ProjectDeleteResponse,
    ProjectListResponse,
    ProjectRecord,
    ProjectUpdateRequest,
)
from backend.app.domains.project.service import ProjectService
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException, EntityNotFoundException
from backend.app.repositories.project_repository import IProjectRepository
from backend.app.repositories.providers import get_audit_repository, get_project_repository

router = APIRouter(prefix="/projects", tags=["Projects"])


def get_project_service(
    repo: IProjectRepository = Depends(get_project_repository),
    audit_repo: IAuditLogRepository = Depends(get_audit_repository),
) -> ProjectService:
    return ProjectService(project_repo=repo, audit_repo=audit_repo)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ProjectRecord,
    summary="Create a tenant-scoped project",
)
async def create_project(
    request: ProjectCreateRequest,
    response: Response,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProjectService = Depends(get_project_service),
) -> ProjectRecord:
    try:
        proj = await svc.create_project(
            request=request,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
        )
        response.headers["Location"] = f"/api/v1/projects/{proj.id}"
        return proj
    except DuplicateEntityException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get(
    "",
    response_model=ProjectListResponse,
    summary="List active projects in the authenticated tenant",
)
async def list_projects(
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ProjectService = Depends(get_project_service),
) -> ProjectListResponse:
    items = await svc.list_projects(tenant_id=auth.tenant_id)
    return ProjectListResponse(items=items, total=len(items))


@router.get(
    "/{project_id}",
    response_model=ProjectRecord,
    summary="Retrieve a tenant-owned project",
)
async def get_project(
    project_id: UUID,
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ProjectService = Depends(get_project_service),
) -> ProjectRecord:
    try:
        return await svc.get_project(tenant_id=auth.tenant_id, project_id=project_id)
    except EntityNotFoundException as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.patch(
    "/{project_id}",
    response_model=ProjectRecord,
    summary="Update a tenant-owned project",
)
async def update_project(
    project_id: UUID,
    request: ProjectUpdateRequest,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProjectService = Depends(get_project_service),
) -> ProjectRecord:
    try:
        return await svc.update_project(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            project_id=project_id,
            request=request,
        )
    except EntityNotFoundException as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.delete(
    "/{project_id}",
    response_model=ProjectDeleteResponse,
    summary="Soft-delete a tenant-owned project",
)
async def delete_project(
    project_id: UUID,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProjectService = Depends(get_project_service),
) -> ProjectDeleteResponse:
    try:
        return await svc.delete_project(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            project_id=project_id,
        )
    except EntityNotFoundException as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
