"""FastAPI REST endpoints for user registration, login, token refresh, and profile."""

from typing import Optional
from fastapi import APIRouter, Body, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from backend.app.domains.auth.dependencies import AuthContext, get_current_user
from backend.app.domains.auth.service import (
    AuthError,
    AuthService,
    LoginRequest,
    RefreshRequest,
    RegisterRequest,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException
from backend.app.repositories.providers import get_audit_repository, get_identity_repository
from backend.app.repositories.tenant_repository import ITenantRepository

router = APIRouter(prefix="/auth", tags=["Authentication"])
_bearer = HTTPBearer(auto_error=False)


def get_auth_service(
    repo: ITenantRepository = Depends(get_identity_repository),
    audit_repo: IAuditLogRepository = Depends(get_audit_repository),
) -> AuthService:
    return AuthService(tenant_repo=repo, audit_repo=audit_repo)


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user and initial tenant organization",
)
async def register(
    request: RegisterRequest,
    svc: AuthService = Depends(get_auth_service),
):
    try:
        return await svc.register(request)
    except DuplicateEntityException as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))


@router.post(
    "/login",
    summary="Authenticate user credentials and issue JWT access & refresh tokens",
)
async def login(
    request: LoginRequest,
    svc: AuthService = Depends(get_auth_service),
):
    try:
        return await svc.login(request)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.post(
    "/refresh",
    summary="Issue a new short-lived access token using a refresh token",
)
async def refresh(
    body: Optional[RefreshRequest] = Body(default=None),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer),
    svc: AuthService = Depends(get_auth_service),
):
    token = (body.refresh_token if body and body.refresh_token else None) or (
        credentials.credentials if credentials else None
    )
    if not token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token missing.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    try:
        return await svc.refresh(token)
    except AuthError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        )


@router.get(
    "/me",
    summary="Return authenticated user and active tenant context",
)
async def get_me(
    auth: AuthContext = Depends(get_current_user),
    repo: ITenantRepository = Depends(get_identity_repository),
):
    user = await repo.get_user_by_id(auth.user_id)
    return {
        "id": str(auth.user_id),
        "email": auth.email,
        "full_name": user.full_name if user else "",
        "active_tenant_id": str(auth.tenant_id),
        "tenant_slug": auth.tenant_slug,
        "role": auth.role,
        "is_active": user.is_active if user else True,
    }
