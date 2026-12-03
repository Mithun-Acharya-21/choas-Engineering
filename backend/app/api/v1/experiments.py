"""FastAPI REST endpoints for tenant-scoped chaos experiments (baseline, latency, connection failure)."""

from typing import Optional
from uuid import UUID
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status

from backend.app.api.v1.proxies import get_proxy_lifecycle_service
from backend.app.domains.auth.dependencies import (
    AuthContext,
    require_sandbox_operator,
    require_sandbox_viewer,
)
from backend.app.domains.experiment.models import (
    ExperimentCreateRequest,
    ExperimentListResponse,
    ExperimentRecord,
    ExperimentRunListResponse,
    ExperimentRunRecord,
    ExperimentRunRequest,
    ExperimentStopResponse,
)
from backend.app.domains.experiment.service import (
    ExperimentConflictError,
    ExperimentService,
    ExperimentStateError,
)
from backend.app.domains.proxy.service import (
    ProxyLifecycleService,
    ProxyStateConflictError,
    ProxyUpstreamRejectionError,
    ProxyUpstreamUnavailableError,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
)
from backend.app.repositories.experiment_repository import IExperimentRepository
from backend.app.repositories.providers import get_audit_repository, get_experiment_repository

router = APIRouter(prefix="/experiments", tags=["Chaos Experiments"])


def get_experiment_service(
    experiment_repo: IExperimentRepository = Depends(get_experiment_repository),
    proxy_service: ProxyLifecycleService = Depends(get_proxy_lifecycle_service),
    audit_repo: IAuditLogRepository = Depends(get_audit_repository),
) -> ExperimentService:
    """Provides a request-scoped ExperimentService."""
    return ExperimentService(
        experiment_repo=experiment_repo,
        proxy_service=proxy_service,
        audit_repo=audit_repo,
    )


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    response_model=ExperimentRecord,
    summary="Create a tenant-scoped chaos experiment specification",
)
async def create_experiment(
    request: ExperimentCreateRequest,
    response: Response,
    auth: AuthContext = Depends(require_sandbox_operator),
    idempotency_key: Optional[str] = Header(None, alias="Idempotency-Key"),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentRecord:
    try:
        record = await svc.create_experiment(
            request=request,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            idempotency_key=idempotency_key,
        )
        response.headers["Location"] = f"/api/v1/experiments/{record.id}"
        return record
    except IdempotencyConflictException as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))


@router.get(
    "",
    response_model=ExperimentListResponse,
    summary="List chaos experiments owned by the authenticated tenant",
)
async def list_experiments(
    project_id: Optional[UUID] = Query(default=None),
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentListResponse:
    items = await svc.list_experiments(tenant_id=auth.tenant_id, project_id=project_id)
    return ExperimentListResponse(items=items, total=len(items))


@router.get(
    "/{experiment_id}",
    response_model=ExperimentRecord,
    summary="Get a tenant-owned chaos experiment specification",
)
async def get_experiment(
    experiment_id: UUID,
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentRecord:
    try:
        return await svc.get_experiment(tenant_id=auth.tenant_id, experiment_id=experiment_id)
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))


@router.post(
    "/{experiment_id}/run",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=ExperimentRunRecord,
    summary="Execute a baseline, latency, or connection-failure experiment",
)
async def run_experiment(
    experiment_id: UUID,
    request: ExperimentRunRequest = ExperimentRunRequest(),
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentRunRecord:
    try:
        return await svc.run_experiment(
            experiment_id=experiment_id,
            request=request,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except (
        ExperimentConflictError,
        ExperimentStateError,
        ProxyStateConflictError,
        DuplicateEntityException,
    ) as ex:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(ex))
    except ProxyUpstreamRejectionError as ex:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.post(
    "/{experiment_id}/runs/{run_id}/postmortem",
    summary="Generate an evidence-grounded AI postmortem from real experiment run telemetry",
)
async def generate_run_postmortem(
    experiment_id: UUID,
    run_id: UUID,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ExperimentService = Depends(get_experiment_service),
):
    try:
        return await svc.generate_run_postmortem(
            experiment_id=experiment_id,
            run_id=run_id,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))


@router.get(
    "/{experiment_id}/runs",
    response_model=ExperimentRunListResponse,
    summary="List execution runs for a tenant-owned chaos experiment",
)
async def list_experiment_runs(
    experiment_id: UUID,
    auth: AuthContext = Depends(require_sandbox_viewer),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentRunListResponse:
    try:
        await svc.get_experiment(tenant_id=auth.tenant_id, experiment_id=experiment_id)
        items = await svc.list_runs(tenant_id=auth.tenant_id, experiment_id=experiment_id)
        return ExperimentRunListResponse(items=items, total=len(items))
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))


@router.post(
    "/{experiment_id}/stop",
    response_model=ExperimentStopResponse,
    summary="Kill switch: revoke active toxics and abort a running experiment",
)
async def stop_experiment(
    experiment_id: UUID,
    run_id: Optional[UUID] = Query(default=None),
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ExperimentService = Depends(get_experiment_service),
) -> ExperimentStopResponse:
    try:
        return await svc.stop_experiment(
            experiment_id=experiment_id,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
            run_id=run_id,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
    except ProxyUpstreamUnavailableError as ex:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(ex))


@router.post(
    "/{experiment_id}/runs/{run_id}/postmortem",
    summary="Generate an evidence-grounded AI postmortem from real experiment run telemetry",
)
async def generate_run_postmortem(
    experiment_id: UUID,
    run_id: UUID,
    auth: AuthContext = Depends(require_sandbox_operator),
    svc: ExperimentService = Depends(get_experiment_service),
):
    try:
        return await svc.generate_run_postmortem(
            experiment_id=experiment_id,
            run_id=run_id,
            tenant_id=auth.tenant_id,
            user_id=auth.user_id,
        )
    except EntityNotFoundException as ex:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(ex))
