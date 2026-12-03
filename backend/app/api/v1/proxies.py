"""FastAPI REST endpoints for tenant-scoped Toxiproxy proxy lifecycle management."""

from typing import AsyncGenerator, Optional
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from backend.app.domains.auth.dependencies import (
    AuthContext,
    require_sandbox_operator,
    require_sandbox_viewer,
)
from backend.app.domains.proxy.models import (
    ProxyCreateRequest,
    ProxyDeleteResponse,
    ProxyListResponse,
    ProxyRecord,
    ProxyToxicListResponse,
    ProxyUpdateRequest,
)
from backend.app.domains.proxy.service import (
    ProxyLifecycleService,
    ProxyStateConflictError,
    ProxyUpstreamRejectionError,
    ProxyUpstreamUnavailableError,
)
from backend.app.integrations.toxiproxy import (
    AsyncToxiproxyClient,
    ToxicCreateRequest,
    ToxicResponse,
    ToxicUpdateRequest,
    create_toxiproxy_client,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
)
from backend.app.repositories.providers import (
    get_audit_repository,
    get_proxy_repository,
    get_sandbox_repository,
)
from backend.app.repositories.proxy_repository import IProxyRepository
from backend.app.repositories.sandbox_repository import ISandboxRepository

router = APIRouter(prefix="/proxies", tags=["Toxiproxy Proxies"])


async def get_toxiproxy_client() -> AsyncGenerator[AsyncToxiproxyClient, None]:
    """Request-scoped AsyncToxiproxyClient with guaranteed connection pool cleanup."""
    client = create_toxiproxy_client()
    try:
        yield client
    finally:
        await client.close()


def get_proxy_lifecycle_service(
    proxy_repo: IProxyRepository = Depends(get_proxy_repository),
    audit_repo: IAuditLogRepository = Depends(get_audit_repository),
    sandbox_repo: ISandboxRepository = Depends(get_sandbox_repository),
    toxiproxy_client: AsyncToxiproxyClient = Depends(get_toxiproxy_client),
) -> ProxyLifecycleService:
    """Provides a request-scoped ProxyLifecycleService."""
    return ProxyLifecycleService(
        proxy_repo=proxy_repo,
        toxiproxy_client=toxiproxy_client,
        audit_repo=audit_repo,
        sandbox_repo=sandbox_repo,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ProxyRecord,
    summary="Create a tenant-scoped Toxiproxy proxy",
)
async def create_proxy(
    request: ProxyCreateRequest,
    response: Response,
    auth: AuthContext = Depends(require_sandbox_operator),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyRecord:
    try:
        record = await svc.create_proxy(
            request=request,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            idempotency_key=idempotency_key,
        )
        response.headers["Location"] = f"/api/v1/proxies/{record.id}"
        return record
    except (DuplicateEntityException, IdempotencyConflictException, ProxyStateConflictError) as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.get(
    "",
    response_model=ProxyListResponse,
    summary="List Toxiproxy proxies owned by the authenticated tenant",
)
async def list_proxies(
    sandbox_id: Optional[UUID] = Query(default=None),
    include_deleted: bool = Query(default=False),
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyListResponse:
    items = await svc.list_proxies(
        tenant_id=auth.tenant_id,
        sandbox_id=sandbox_id,
        include_deleted=include_deleted,
    )
    return ProxyListResponse(items=items, total=len(items))


@router.get(
    "/{proxy_id}",
    response_model=ProxyRecord,
    summary="Get a tenant-owned Toxiproxy proxy by ID",
)
async def get_proxy(
    proxy_id: UUID,
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyRecord:
    try:
        return await svc.get_proxy(tenant_id=auth.tenant_id, proxy_id=proxy_id)
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))


@router.patch(
    "/{proxy_id}",
    response_model=ProxyRecord,
    summary="Update safe configuration of a tenant-owned Toxiproxy proxy",
)
async def update_proxy(
    proxy_id: UUID,
    request: ProxyUpdateRequest,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyRecord:
    try:
        return await svc.update_proxy(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            proxy_id=proxy_id,
            request=request,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyStateConflictError as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.delete(
    "/{proxy_id}",
    response_model=ProxyDeleteResponse,
    summary="Delete a tenant-owned Toxiproxy proxy (idempotent)",
)
async def delete_proxy(
    proxy_id: UUID,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyDeleteResponse:
    try:
        return await svc.delete_proxy(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            proxy_id=proxy_id,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.get(
    "/{proxy_id}/toxics",
    response_model=ProxyToxicListResponse,
    summary="List toxics on a tenant-owned Toxiproxy proxy",
)
async def list_proxy_toxics(
    proxy_id: UUID,
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ProxyToxicListResponse:
    try:
        proxy = await svc.get_proxy(tenant_id=auth.tenant_id, proxy_id=proxy_id)
        items = await svc.list_toxics(tenant_id=auth.tenant_id, proxy_id=proxy_id)
        return ProxyToxicListResponse(
            proxy_id=proxy.id,
            proxy_name=proxy.name,
            items=items,
            total=len(items),
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyStateConflictError as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.post(
    "/{proxy_id}/toxics",
    status_code=status.HTTP_201_CREATED,
    response_model=ToxicResponse,
    summary="Attach a toxic to a tenant-owned Toxiproxy proxy",
)
async def add_proxy_toxic(
    proxy_id: UUID,
    request: ToxicCreateRequest,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ToxicResponse:
    try:
        return await svc.add_toxic(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            proxy_id=proxy_id,
            request=request,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except (DuplicateEntityException, ProxyStateConflictError) as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.patch(
    "/{proxy_id}/toxics/{toxic_name}",
    response_model=ToxicResponse,
    summary="Update a toxic on a tenant-owned Toxiproxy proxy",
)
async def update_proxy_toxic(
    proxy_id: UUID,
    toxic_name: str,
    request: ToxicUpdateRequest,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> ToxicResponse:
    try:
        return await svc.update_toxic(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            proxy_id=proxy_id,
            toxic_name=toxic_name,
            request=request,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyStateConflictError as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.delete(
    "/{proxy_id}/toxics/{toxic_name}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Remove a toxic from a tenant-owned Toxiproxy proxy",
)
async def delete_proxy_toxic(
    proxy_id: UUID,
    toxic_name: str,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
) -> Response:
    try:
        await svc.delete_toxic(
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            proxy_id=proxy_id,
            toxic_name=toxic_name,
        )
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyStateConflictError as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))
