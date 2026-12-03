"""Domain models and validation schemas for tenant-scoped Toxiproxy proxy lifecycle."""

import re
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4
from pydantic import BaseModel, Field, field_validator

from backend.app.integrations.toxiproxy.models import ToxicResponse

_PROXY_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
_HOST_RE = re.compile(r"^[a-zA-Z0-9.-]{1,255}$")
_FORBIDDEN_METADATA_SUBSTRINGS = ("password", "secret", "token", "private_key", "api_key")


def _validate_host(value: str, field_name: str) -> str:
    cleaned = value.strip()
    if not cleaned or not _HOST_RE.match(cleaned):
        raise ValueError(
            f"{field_name} must be a valid hostname or IPv4 address without scheme, port, or whitespace."
        )
    return cleaned


def _validate_metadata_no_secrets(metadata: Dict[str, Any]) -> Dict[str, Any]:
    for key in metadata.keys():
        lowered = str(key).lower()
        if any(bad in lowered for bad in _FORBIDDEN_METADATA_SUBSTRINGS):
            raise ValueError(
                f"Metadata key '{key}' is not permitted; secrets must not be stored in proxy metadata."
            )
    return metadata


class ProxyLifecycleState(str, Enum):
    """Explicit lifecycle states for tenant-scoped Toxiproxy proxies."""

    CREATING = "CREATING"
    ACTIVE = "ACTIVE"
    DELETING = "DELETING"
    DELETED = "DELETED"
    FAILED = "FAILED"


class ProxyCreateRequest(BaseModel):
    """Request payload for creating a tenant-scoped Toxiproxy proxy.

    Note: Any tenant_id supplied in the request body is ignored; tenant ownership is
    strictly derived from the authenticated AuthContext.
    """

    name: str = Field(..., min_length=1, max_length=64)
    listen_host: str = Field(default="0.0.0.0", min_length=1, max_length=128)
    listen_port: int = Field(..., ge=1024, le=65535)
    upstream_host: str = Field(..., min_length=1, max_length=255)
    upstream_port: int = Field(..., ge=1, le=65535)
    enabled: bool = True
    sandbox_id: Optional[UUID] = None
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not _PROXY_NAME_RE.match(cleaned):
            raise ValueError(
                "Proxy name must start with an alphanumeric character and contain only "
                "alphanumeric characters, '.', '_', or '-' (max 64 chars)."
            )
        return cleaned

    @field_validator("listen_host")
    @classmethod
    def _validate_listen_host(cls, v: str) -> str:
        return _validate_host(v, "listen_host")

    @field_validator("upstream_host")
    @classmethod
    def _validate_upstream_host(cls, v: str) -> str:
        return _validate_host(v, "upstream_host")

    @field_validator("metadata")
    @classmethod
    def _validate_metadata(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        return _validate_metadata_no_secrets(v)


class ProxyUpdateRequest(BaseModel):
    """Request payload for updating safe configuration fields of an existing proxy."""

    listen_host: Optional[str] = Field(default=None, min_length=1, max_length=128)
    listen_port: Optional[int] = Field(default=None, ge=1024, le=65535)
    upstream_host: Optional[str] = Field(default=None, min_length=1, max_length=255)
    upstream_port: Optional[int] = Field(default=None, ge=1, le=65535)
    enabled: Optional[bool] = None
    metadata: Optional[Dict[str, Any]] = None

    @field_validator("listen_host")
    @classmethod
    def _validate_listen_host(cls, v: Optional[str]) -> Optional[str]:
        return _validate_host(v, "listen_host") if v is not None else None

    @field_validator("upstream_host")
    @classmethod
    def _validate_upstream_host(cls, v: Optional[str]) -> Optional[str]:
        return _validate_host(v, "upstream_host") if v is not None else None

    @field_validator("metadata")
    @classmethod
    def _validate_metadata(cls, v: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        return _validate_metadata_no_secrets(v) if v is not None else None


class ProxyRecord(BaseModel):
    """Domain representation of a tenant-owned Toxiproxy proxy."""

    id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    sandbox_id: Optional[UUID] = None
    name: str
    toxiproxy_name: str
    listen_host: str = "0.0.0.0"
    listen_port: int
    upstream_host: str
    upstream_port: int
    enabled: bool = True
    status: ProxyLifecycleState = ProxyLifecycleState.CREATING
    idempotency_key: Optional[str] = None
    config_metadata: Dict[str, Any] = Field(default_factory=dict)
    error_summary: Optional[str] = None
    deleted_at: Optional[datetime] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def listen_addr(self) -> str:
        return f"{self.listen_host}:{self.listen_port}"

    @property
    def upstream_addr(self) -> str:
        return f"{self.upstream_host}:{self.upstream_port}"


class ProxyListResponse(BaseModel):
    """Response wrapper for listing tenant-owned proxies."""

    items: List[ProxyRecord]
    total: int


class ProxyDeleteResponse(BaseModel):
    """Response payload for proxy deletion."""

    id: UUID
    name: str
    toxiproxy_name: str
    status: ProxyLifecycleState
    message: str


class ProxyToxicListResponse(BaseModel):
    """Response wrapper for listing toxics attached to a tenant-owned proxy."""

    proxy_id: UUID
    proxy_name: str
    items: List[ToxicResponse]
    total: int


class SandboxProxyCleanupResult(BaseModel):
    """Summary of proxy cleanup triggered by sandbox termination."""

    sandbox_id: UUID
    cleaned_count: int
    failed_count: int
    cleaned_proxy_ids: List[UUID] = Field(default_factory=list)
    failed_proxy_ids: List[UUID] = Field(default_factory=list)
