"""FastAPI authentication, trusted tenant resolution, and RBAC dependency injection."""

from typing import List, Optional
from uuid import UUID
from fastapi import Depends, Header, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from backend.app.core.observability import set_request_context
from backend.app.core.security import decode_access_token
from backend.app.repositories.providers import get_tenant_repository
from backend.app.repositories.tenant_repository import ITenantRepository

security_bearer = HTTPBearer(auto_error=False)


class AuthenticatedUser(BaseModel):
    """Verified JWT identity prior to tenant membership resolution."""
    user_id: UUID
    jwt_tenant_id: UUID
    role: str
    email: str


class AuthContext(BaseModel):
    """Trusted, membership-verified request context passed to downstream services."""
    user_id: UUID
    tenant_id: UUID
    role: str  # TenantOwner, Engineer, Viewer
    email: str
    tenant_slug: str = "acme-corp"


async def authenticate_jwt(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
) -> AuthenticatedUser:
    """Validates Bearer JWT signature, expiration, issuer/audience, and required identity claims."""
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials missing or invalid. Pass 'Authorization: Bearer <token>' header.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = credentials.credentials
    try:
        payload = decode_access_token(token)
    except Exception as ex:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Token verification failed: {ex}",
            headers={"WWW-Authenticate": "Bearer"},
        )

    user_id_str = payload.get("sub")
    jwt_tenant_id_str = payload.get("tenant_id")
    role = payload.get("role", "Viewer")
    email = payload.get("email", "")

    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required 'sub' subject claim.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not jwt_tenant_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing required 'tenant_id' claim.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user_id = UUID(str(user_id_str))
        jwt_tenant_id = UUID(str(jwt_tenant_id_str))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid UUID format for 'sub' or 'tenant_id' token claim.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return AuthenticatedUser(
        user_id=user_id,
        jwt_tenant_id=jwt_tenant_id,
        role=role,
        email=email,
    )


# get_tenant_repository is imported from backend.app.repositories.providers and re-exported here
# so all repository providers share consistent persistence-mode and session lifecycle rules.


async def resolve_tenant_context(
    auth_user: AuthenticatedUser,
    x_tenant_id: Optional[str] = None,
    tenant_repo: Optional[ITenantRepository] = None,
) -> AuthContext:
    """Resolves and authorizes the active tenant context.

    - Never honors arbitrary X-Tenant-ID headers without verified active membership.
    - When no membership repository is active (non-production in-memory mode), rejects any
      X-Tenant-ID that conflicts with the verified JWT tenant_id.
    - When a membership repository is active, verifies active User, active Tenant, and
      active TenantMembership, and uses the authoritative database role.
    """
    target_tenant_id = auth_user.jwt_tenant_id
    if x_tenant_id is not None:
        try:
            target_tenant_id = UUID(str(x_tenant_id))
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid UUID format for X-Tenant-ID header.",
            )

    if tenant_repo is None:
        if x_tenant_id is not None and target_tenant_id != auth_user.jwt_tenant_id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Access Denied: X-Tenant-ID conflicts with authenticated token tenant.",
            )
        slug = auth_user.email.split("@")[-1].split(".")[0] if "@" in auth_user.email else "tenant"
        return AuthContext(
            user_id=auth_user.user_id,
            tenant_id=auth_user.jwt_tenant_id,
            role=auth_user.role,
            email=auth_user.email,
            tenant_slug=slug,
        )

    tenant = await tenant_repo.get_by_id(target_tenant_id)
    if not tenant or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Active tenant membership could not be verified.",
        )

    user = await tenant_repo.get_user_by_id(auth_user.user_id)
    if not user or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Active user account could not be verified.",
        )

    membership = await tenant_repo.get_membership(target_tenant_id, auth_user.user_id)
    if not membership or membership.status != "active":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access Denied: Active membership for the requested tenant could not be verified.",
        )

    return AuthContext(
        user_id=auth_user.user_id,
        tenant_id=target_tenant_id,
        role=membership.role,
        email=auth_user.email,
        tenant_slug=tenant.slug,
    )


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_bearer),
    x_tenant_id: Optional[str] = Header(None, alias="X-Tenant-ID"),
    tenant_repo: Optional[ITenantRepository] = Depends(get_tenant_repository),
) -> AuthContext:
    """Authenticates JWT access token and resolves authorized tenant context."""
    auth_user = await authenticate_jwt(credentials)
    resolved_repo = tenant_repo if isinstance(tenant_repo, ITenantRepository) else None
    ctx = await resolve_tenant_context(
        auth_user=auth_user,
        x_tenant_id=x_tenant_id,
        tenant_repo=resolved_repo,
    )
    set_request_context(tenant_id=str(ctx.tenant_id))
    return ctx


def require_roles(allowed_roles: List[str]):
    """Enforces role-based access control. Rejects unauthorized roles with 403 Forbidden."""

    def role_checker(auth: AuthContext = Depends(get_current_user)) -> AuthContext:
        if auth.role not in allowed_roles:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"Access Denied: Your role [{auth.role}] lacks required permission. "
                    f"Allowed roles: {allowed_roles}."
                ),
            )
        return auth

    return role_checker


# Role-based dependency shortcuts
require_sandbox_operator = require_roles(["TenantOwner", "Engineer"])
require_sandbox_viewer = require_roles(["TenantOwner", "Engineer", "Viewer"])
