"""Authentication service handling registration, login, token refresh, and profile lookup."""

import re
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID, uuid4
from pydantic import BaseModel, Field, field_validator

from backend.app.core.config import settings
from backend.app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_refresh_token,
    hash_password,
    verify_password,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException
from backend.app.repositories.tenant_repository import ITenantRepository
from backend.app.domains.sandbox.models import AuditLogRecord


class AuthError(Exception):
    """Raised when authentication fails."""


_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().lower()).strip("-")
    return (slug[:48] or "tenant")


class RegisterRequest(BaseModel):
    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=10, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=128)
    tenant_name: str = Field(..., min_length=1, max_length=128)
    tenant_slug: Optional[str] = Field(default=None, min_length=2, max_length=64)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not _EMAIL_RE.match(cleaned):
            raise ValueError("Invalid email address format.")
        return cleaned


class LoginRequest(BaseModel):
    username: Optional[str] = None
    email: Optional[str] = None
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: Optional[str] = None


class AuthService:
    """Manages user registration, credential verification, and JWT issuance."""

    def __init__(
        self,
        tenant_repo: ITenantRepository,
        audit_repo: Optional[IAuditLogRepository] = None,
    ):
        self.repo = tenant_repo
        self.audit_repo = audit_repo

    async def register(self, request: RegisterRequest) -> dict:
        email = str(request.email).strip().lower()
        existing = await self.repo.get_user_by_email(email)
        if existing:
            raise DuplicateEntityException(f"Account with email '{email}' already exists.")

        base_slug = _slugify(request.tenant_slug or request.tenant_name)
        slug = base_slug
        if await self.repo.get_by_slug(slug):
            if request.tenant_slug:
                raise DuplicateEntityException(f"Tenant slug '{slug}' is already taken.")
            slug = f"{base_slug}-{uuid4().hex[:6]}"

        pw_hash = hash_password(request.password)
        user = await self.repo.create_user(
            email=email,
            hashed_password=pw_hash,
            full_name=request.full_name.strip(),
        )
        tenant = await self.repo.create_tenant(
            slug=slug,
            name=request.tenant_name.strip(),
            tier="standard",
        )
        membership = await self.repo.add_membership(
            tenant_id=tenant.id,
            user_id=user.id,
            role="TenantOwner",
        )

        if self.audit_repo is not None:
            await self.audit_repo.append(
                tenant.id,
                AuditLogRecord(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    action="AUTH_REGISTER",
                    resource_type="user",
                    resource_id=user.id,
                    details={"tenant_slug": tenant.slug, "role": membership.role},
                ),
            )

        access_token = create_access_token(
            user_id=str(user.id),
            tenant_id=str(tenant.id),
            role=membership.role,
            email=user.email,
        )
        refresh_token = create_refresh_token(
            user_id=str(user.id),
            tenant_id=str(tenant.id),
            email=user.email,
        )
        return {
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name or "",
            "tenant_id": str(tenant.id),
            "tenant_slug": tenant.slug,
            "role": membership.role,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "created_at": (user.created_at or datetime.now(timezone.utc)).isoformat(),
        }

    async def login(self, request: LoginRequest) -> dict:
        identifier = (request.email or request.username or "").strip().lower()
        if not identifier:
            raise AuthError("Invalid email or password.")

        user = await self.repo.get_user_by_email(identifier)
        if not user or not user.is_active or not verify_password(request.password, user.hashed_password):
            raise AuthError("Invalid email or password.")

        tenants = await self.repo.list_tenants_for_user(user.id)
        if not tenants:
            raise AuthError("No active tenant membership found for this account.")

        tenant, membership = tenants[0]
        access_token = create_access_token(
            user_id=str(user.id),
            tenant_id=str(tenant.id),
            role=membership.role,
            email=user.email,
        )
        refresh_token = create_refresh_token(
            user_id=str(user.id),
            tenant_id=str(tenant.id),
            email=user.email,
        )

        if self.audit_repo is not None:
            await self.audit_repo.append(
                tenant.id,
                AuditLogRecord(
                    tenant_id=tenant.id,
                    user_id=user.id,
                    action="AUTH_LOGIN",
                    resource_type="user",
                    resource_id=user.id,
                    details={"tenant_id": str(tenant.id)},
                ),
            )

        return {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            "user": {
                "id": str(user.id),
                "email": user.email,
                "full_name": user.full_name or "",
                "active_tenant_id": str(tenant.id),
                "role": membership.role,
            },
        }

    async def refresh(self, refresh_token: str) -> dict:
        try:
            payload = decode_refresh_token(refresh_token)
            user_id = UUID(str(payload["sub"]))
            tenant_id = UUID(str(payload["tenant_id"]))
        except Exception as exc:
            raise AuthError(f"Invalid refresh token: {exc}") from exc

        user = await self.repo.get_user_by_id(user_id)
        if not user or not user.is_active:
            raise AuthError("User account is inactive or missing.")

        membership = await self.repo.get_membership(tenant_id, user_id)
        if not membership or membership.status != "active":
            raise AuthError("Active tenant membership not found.")

        access_token = create_access_token(
            user_id=str(user.id),
            tenant_id=str(tenant_id),
            role=membership.role,
            email=user.email,
        )
        new_refresh = create_refresh_token(
            user_id=str(user.id),
            tenant_id=str(tenant_id),
            email=user.email,
        )
        return {
            "access_token": access_token,
            "refresh_token": new_refresh,
            "token_type": "bearer",
            "expires_in": settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        }
