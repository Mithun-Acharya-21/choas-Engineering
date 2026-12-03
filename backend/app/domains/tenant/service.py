"""Tenant management service enforcing membership authorization and TenantOwner RBAC."""

import re
from datetime import datetime, timezone
from typing import List, Optional
from uuid import UUID
from pydantic import BaseModel, Field, field_validator

from backend.app.domains.sandbox.models import AuditLogRecord
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import EntityNotFoundException, TenantIsolationViolationException
from backend.app.repositories.tenant_repository import ITenantRepository

_SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,62}[a-z0-9]?$")


class TenantCreateRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    slug: str = Field(..., min_length=2, max_length=64)
    tier: str = Field(default="standard")

    @field_validator("slug")
    @classmethod
    def _validate_slug(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if not _SLUG_RE.match(cleaned):
            raise ValueError("Slug must contain lowercase alphanumeric characters and hyphens only.")
        return cleaned

    @field_validator("tier")
    @classmethod
    def _validate_tier(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if cleaned not in {"standard", "enterprise"}:
            raise ValueError("tier must be 'standard' or 'enterprise'.")
        return cleaned


class TenantUpdateRequest(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=255)
    tier: Optional[str] = None

    @field_validator("tier")
    @classmethod
    def _validate_tier(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip().lower()
        if cleaned not in {"standard", "enterprise"}:
            raise ValueError("tier must be 'standard' or 'enterprise'.")
        return cleaned


class TenantResponse(BaseModel):
    id: UUID
    name: str
    slug: str
    tier: str
    is_active: bool
    role: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class TenantListResponse(BaseModel):
    items: List[TenantResponse]
    total: int


class TenantService:
    """Manages multi-tenant organizations with membership verification."""

    def __init__(
        self,
        tenant_repo: ITenantRepository,
        audit_repo: Optional[IAuditLogRepository] = None,
    ):
        self.repo = tenant_repo
        self.audit_repo = audit_repo

    @staticmethod
    def _to_response(tenant, role: Optional[str] = None) -> TenantResponse:
        now = datetime.now(timezone.utc)
        return TenantResponse(
            id=tenant.id,
            name=tenant.name,
            slug=tenant.slug,
            tier=tenant.tier,
            is_active=tenant.is_active,
            role=role,
            created_at=tenant.created_at or now,
            updated_at=tenant.updated_at or now,
        )

    async def create_tenant(self, request: TenantCreateRequest, user_id: UUID) -> TenantResponse:
        tenant = await self.repo.create_tenant(
            slug=request.slug,
            name=request.name.strip(),
            tier=request.tier,
        )
        membership = await self.repo.add_membership(
            tenant_id=tenant.id,
            user_id=user_id,
            role="TenantOwner",
        )
        if self.audit_repo is not None:
            await self.audit_repo.append(
                tenant.id,
                AuditLogRecord(
                    tenant_id=tenant.id,
                    user_id=user_id,
                    action="TENANT_CREATED",
                    resource_type="tenant",
                    resource_id=tenant.id,
                    details={"slug": tenant.slug, "tier": tenant.tier},
                ),
            )
        return self._to_response(tenant, role=membership.role)

    async def list_user_tenants(self, user_id: UUID) -> List[TenantResponse]:
        pairs = await self.repo.list_tenants_for_user(user_id)
        return [self._to_response(tenant, role=membership.role) for tenant, membership in pairs]

    async def get_tenant(self, tenant_id: UUID, user_id: UUID) -> TenantResponse:
        membership = await self.repo.get_membership(tenant_id, user_id)
        if not membership or membership.status != "active":
            raise TenantIsolationViolationException(
                "Access Denied: Active membership for the requested tenant could not be verified."
            )
        tenant = await self.repo.get_by_id(tenant_id)
        if not tenant or not tenant.is_active:
            raise EntityNotFoundException(f"Tenant '{tenant_id}' not found.")
        return self._to_response(tenant, role=membership.role)

    async def update_tenant(
        self,
        tenant_id: UUID,
        user_id: UUID,
        request: TenantUpdateRequest,
    ) -> TenantResponse:
        membership = await self.repo.get_membership(tenant_id, user_id)
        if not membership or membership.status != "active":
            raise TenantIsolationViolationException(
                "Access Denied: Active membership for the requested tenant could not be verified."
            )
        if membership.role != "TenantOwner":
            raise PermissionError(
                f"Access Denied: Role '{membership.role}' cannot modify tenant settings. TenantOwner required."
            )

        updated = await self.repo.update_tenant(
            tenant_id=tenant_id,
            name=request.name.strip() if request.name is not None else None,
            tier=request.tier,
        )
        if not updated:
            raise EntityNotFoundException(f"Tenant '{tenant_id}' not found.")

        if self.audit_repo is not None:
            await self.audit_repo.append(
                tenant_id,
                AuditLogRecord(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    action="TENANT_UPDATED",
                    resource_type="tenant",
                    resource_id=tenant_id,
                    details={"name": updated.name, "tier": updated.tier},
                ),
            )
        return self._to_response(updated, role=membership.role)
