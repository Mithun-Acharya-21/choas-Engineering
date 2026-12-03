"""FastAPI REST endpoints for tenant creation, listing, retrieval, and updates."""

from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Response, status

from backend.app.domains.auth.dependencies import AuthenticatedUser, authenticate_jwt
from backend.app.domains.tenant.service import (
    TenantCreateRequest,
    TenantListResponse,
    TenantResponse,
    TenantService,
    TenantUpdateRequest,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    TenantIsolationViolationException,
)
from backend.app.repositories.providers import get_audit_repository, get_identity_repository
from backend.app.repositories.tenant_repository import ITenantRepository

router = APIRouter(prefix="/tenants", tags=["Tenants"])


def get_tenant_service(
    repo: ITenantRepository = Depends(get_identity_repository),
    audit_repo: IAuditLogRepository = Depends(get_audit_repository),
) -> TenantService:
    return TenantService(tenant_repo=repo, audit_repo=audit_repo)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=TenantResponse,
    summary="Create a new tenant owned by the authenticated user",
)
async def create_tenant(
    request: TenantCreateRequest,
    response: Response,
    auth_user: AuthenticatedUser = Depends(authenticate_jwt),
    svc: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    try:
        tenant = await svc.create_tenant(request=request, user_id=auth_user.user_id)
        response.headers["Location"] = f"/api/v1/tenants/{tenant.id}"
        return tenant
    except DuplicateEntityException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.get(
    "",
    response_model=TenantListResponse,
    summary="List tenants where the authenticated user holds an active membership",
)
async def list_tenants(
    auth_user: AuthenticatedUser = Depends(authenticate_jwt),
    svc: TenantService = Depends(get_tenant_service),
) -> TenantListResponse:
    items = await svc.list_user_tenants(user_id=auth_user.user_id)
    return TenantListResponse(items=items, total=len(items))


@router.get(
    "/{tenant_id}",
    response_model=TenantResponse,
    summary="Get tenant details (requires active membership)",
)
async def get_tenant(
    tenant_id: UUID,
    auth_user: AuthenticatedUser = Depends(authenticate_jwt),
    svc: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    try:
        return await svc.get_tenant(tenant_id=tenant_id, user_id=auth_user.user_id)
    except TenantIsolationViolationException as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except EntityNotFoundException as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.patch(
    "/{tenant_id}",
    response_model=TenantResponse,
    summary="Update tenant settings (TenantOwner only)",
)
async def update_tenant(
    tenant_id: UUID,
    request: TenantUpdateRequest,
    auth_user: AuthenticatedUser = Depends(authenticate_jwt),
    svc: TenantService = Depends(get_tenant_service),
) -> TenantResponse:
    try:
        return await svc.update_tenant(
            tenant_id=tenant_id,
            user_id=auth_user.user_id,
            request=request,
        )
    except (TenantIsolationViolationException, PermissionError) as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
    except EntityNotFoundException as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))
