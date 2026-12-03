"""Application-level tenant-scoped Toxiproxy proxy lifecycle service."""

import hashlib
import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from backend.app.core.observability import reliability_metrics
from backend.app.domains.proxy.models import (
    ProxyCreateRequest,
    ProxyDeleteResponse,
    ProxyLifecycleState,
    ProxyRecord,
    ProxyUpdateRequest,
    SandboxProxyCleanupResult,
)
from backend.app.domains.sandbox.models import AuditLogRecord, SandboxLifecycleState
from backend.app.integrations.toxiproxy import (
    AsyncToxiproxyClient,
    ProxyCreateRequest as ToxiproxyCreateRequest,
    ProxyUpdateRequest as ToxiproxyUpdateRequest,
    ToxicCreateRequest,
    ToxicResponse,
    ToxicUpdateRequest,
    ToxiproxyBadRequestError,
    ToxiproxyConflictError,
    ToxiproxyConnectionError,
    ToxiproxyError,
    ToxiproxyNotFoundError,
    ToxiproxyServerError,
    ToxiproxyTimeoutError,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException, EntityNotFoundException
from backend.app.repositories.proxy_repository import IProxyRepository
from backend.app.repositories.sandbox_repository import ISandboxRepository

logger = logging.getLogger("chaosengine.proxy_lifecycle")


class ProxyServiceError(Exception):
    """Base exception for proxy lifecycle service operations."""


class ProxyStateConflictError(ProxyServiceError):
    """Raised when a proxy or owning sandbox is in an incompatible lifecycle state."""


class ProxyUpstreamUnavailableError(ProxyServiceError):
    """Raised when the Toxiproxy control-plane API is unreachable or times out."""


class ProxyUpstreamRejectionError(ProxyServiceError):
    """Raised when Toxiproxy rejects a proxy or toxic configuration (4xx)."""


def _sanitize_error_message(exc: Exception, auth_token: Optional[str] = None) -> str:
    """Strips any sensitive token material from exception messages before persisting or returning."""
    msg = str(exc) or type(exc).__name__
    if auth_token:
        msg = msg.replace(auth_token, "[REDACTED]")
    return msg[:500]


def _build_toxiproxy_name(tenant_id: UUID, name: str, proxy_id: UUID) -> str:
    """Builds a globally unique Toxiproxy proxy name scoped to tenant + proxy UUID."""
    safe_name = name[:32]
    return f"ce-{tenant_id.hex[:8]}-{safe_name}-{proxy_id.hex[:8]}"


def _compute_create_hash(tenant_id: UUID, request: ProxyCreateRequest) -> str:
    payload = {
        "tenant_id": str(tenant_id),
        "name": request.name,
        "listen_host": request.listen_host,
        "listen_port": request.listen_port,
        "upstream_host": request.upstream_host,
        "upstream_port": request.upstream_port,
        "enabled": request.enabled,
        "sandbox_id": str(request.sandbox_id) if request.sandbox_id else None,
        "metadata": request.metadata,
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class ProxyLifecycleService:
    """Manages tenant-owned Toxiproxy proxies with explicit ownership, audit, and compensation."""

    def __init__(
        self,
        proxy_repo: IProxyRepository,
        toxiproxy_client: AsyncToxiproxyClient,
        audit_repo: IAuditLogRepository,
        sandbox_repo: Optional[ISandboxRepository] = None,
    ):
        self.proxy_repo = proxy_repo
        self.toxiproxy = toxiproxy_client
        self.audit_repo = audit_repo
        self.sandbox_repo = sandbox_repo

    @property
    def _auth_token(self) -> Optional[str]:
        cfg = getattr(self.toxiproxy, "config", None)
        return getattr(cfg, "auth_token", None)

    async def _audit(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID],
        action: str,
        resource_id: UUID,
        details: Dict[str, Any],
    ) -> None:
        log = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            resource_type="toxiproxy_proxy",
            resource_id=resource_id,
            details=details,
        )
        await self.audit_repo.append(tenant_id, log)

    async def _ensure_sandbox_active_if_linked(
        self,
        tenant_id: UUID,
        sandbox_id: Optional[UUID],
    ) -> None:
        if sandbox_id is None or self.sandbox_repo is None:
            return
        sandbox = await self.sandbox_repo.get_by_id(tenant_id=tenant_id, sandbox_id=sandbox_id)
        if not sandbox:
            raise EntityNotFoundException(
                f"Sandbox '{sandbox_id}' was not found in active tenant."
            )
        if sandbox.status in (
            SandboxLifecycleState.TERMINATING,
            SandboxLifecycleState.TERMINATED,
        ):
            raise ProxyStateConflictError(
                f"Cannot create proxy for sandbox '{sandbox_id}' in state '{sandbox.status.value}'."
            )

    async def create_proxy(
        self,
        request: ProxyCreateRequest,
        tenant_id: UUID,
        user_id: UUID,
        idempotency_key: Optional[str] = None,
    ) -> ProxyRecord:
        """Creates a tenant-scoped proxy in PostgreSQL and Toxiproxy with compensation on failure."""
        await self._ensure_sandbox_active_if_linked(tenant_id, request.sandbox_id)

        proxy_id = uuid4()
        now = datetime.now(timezone.utc)
        record = ProxyRecord(
            id=proxy_id,
            tenant_id=tenant_id,
            sandbox_id=request.sandbox_id,
            name=request.name,
            toxiproxy_name=_build_toxiproxy_name(tenant_id, request.name, proxy_id),
            listen_host=request.listen_host,
            listen_port=request.listen_port,
            upstream_host=request.upstream_host,
            upstream_port=request.upstream_port,
            enabled=request.enabled,
            status=ProxyLifecycleState.CREATING,
            idempotency_key=idempotency_key,
            config_metadata=dict(request.metadata),
            created_at=now,
            updated_at=now,
        )

        if idempotency_key:
            req_hash = _compute_create_hash(tenant_id, request)
            persisted, is_existing = await self.proxy_repo.check_and_create_idempotent(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                proxy_record=record,
            )
            if is_existing:
                return persisted
            record = persisted
        else:
            existing = await self.proxy_repo.get_by_name(
                tenant_id=tenant_id,
                name=request.name,
                include_deleted=False,
            )
            if existing:
                raise DuplicateEntityException(
                    f"Active proxy with name '{request.name}' already exists in tenant."
                )
            record = await self.proxy_repo.create(tenant_id=tenant_id, record=record)

        # Call Toxiproxy control plane
        try:
            await self.toxiproxy.create_proxy(
                ToxiproxyCreateRequest(
                    name=record.toxiproxy_name,
                    listen=record.listen_addr,
                    upstream=record.upstream_addr,
                    enabled=record.enabled,
                )
            )
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            sanitized = _sanitize_error_message(exc, self._auth_token)
            record.status = ProxyLifecycleState.FAILED
            record.error_summary = sanitized
            record.updated_at = datetime.now(timezone.utc)
            await self.proxy_repo.update(tenant_id, record)
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_CREATE_FAILED",
                record.id,
                {"name": record.name, "toxiproxy_name": record.toxiproxy_name, "error": sanitized},
            )
            raise ProxyUpstreamUnavailableError(
                f"Toxiproxy control plane unavailable while creating proxy '{record.name}': {sanitized}"
            ) from exc
        except (ToxiproxyBadRequestError, ToxiproxyConflictError, ToxiproxyError) as exc:
            sanitized = _sanitize_error_message(exc, self._auth_token)
            record.status = ProxyLifecycleState.FAILED
            record.error_summary = sanitized
            record.updated_at = datetime.now(timezone.utc)
            await self.proxy_repo.update(tenant_id, record)
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_CREATE_FAILED",
                record.id,
                {"name": record.name, "toxiproxy_name": record.toxiproxy_name, "error": sanitized},
            )
            raise ProxyUpstreamRejectionError(
                f"Toxiproxy rejected proxy '{record.name}': {sanitized}"
            ) from exc

        # Re-check sandbox status in case termination began concurrently during Toxiproxy call
        try:
            await self._ensure_sandbox_active_if_linked(tenant_id, request.sandbox_id)
        except (ProxyStateConflictError, EntityNotFoundException):
            await self._compensate_delete_in_toxiproxy(record.toxiproxy_name)
            record.status = ProxyLifecycleState.DELETED
            record.deleted_at = datetime.now(timezone.utc)
            record.updated_at = record.deleted_at
            record.error_summary = "Compensated: owning sandbox terminated during proxy creation."
            await self.proxy_repo.update(tenant_id, record)
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_COMPENSATED",
                record.id,
                {"name": record.name, "sandbox_id": str(request.sandbox_id)},
            )
            raise

        # Finalize ACTIVE state in DB; compensate Toxiproxy if DB persistence fails
        try:
            record.status = ProxyLifecycleState.ACTIVE
            record.error_summary = None
            record.updated_at = datetime.now(timezone.utc)
            record = await self.proxy_repo.update(tenant_id, record)
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_CREATED",
                record.id,
                {
                    "name": record.name,
                    "toxiproxy_name": record.toxiproxy_name,
                    "listen": record.listen_addr,
                    "upstream": record.upstream_addr,
                    "sandbox_id": str(record.sandbox_id) if record.sandbox_id else None,
                },
            )
            return record
        except Exception as db_exc:
            logger.error(
                "DB persistence failed after Toxiproxy create for %s; compensating delete in Toxiproxy.",
                record.toxiproxy_name,
            )
            await self._compensate_delete_in_toxiproxy(record.toxiproxy_name)
            raise db_exc

    async def _compensate_delete_in_toxiproxy(self, toxiproxy_name: str) -> None:
        try:
            await self.toxiproxy.delete_proxy(toxiproxy_name)
        except ToxiproxyNotFoundError:
            pass
        except Exception as comp_exc:
            logger.warning(
                "Compensation delete in Toxiproxy failed for %s: %s",
                toxiproxy_name,
                _sanitize_error_message(comp_exc, self._auth_token),
            )

    async def get_proxy(self, tenant_id: UUID, proxy_id: UUID) -> ProxyRecord:
        record = await self.proxy_repo.get_by_id(tenant_id=tenant_id, proxy_id=proxy_id)
        if not record:
            raise EntityNotFoundException(
                f"Proxy '{proxy_id}' was not found in active tenant."
            )
        return record

    async def list_proxies(
        self,
        tenant_id: UUID,
        sandbox_id: Optional[UUID] = None,
        include_deleted: bool = False,
    ) -> List[ProxyRecord]:
        return await self.proxy_repo.list_by_tenant(
            tenant_id=tenant_id,
            sandbox_id=sandbox_id,
            include_deleted=include_deleted,
        )

    async def update_proxy(
        self,
        tenant_id: UUID,
        user_id: UUID,
        proxy_id: UUID,
        request: ProxyUpdateRequest,
    ) -> ProxyRecord:
        record = await self.get_proxy(tenant_id, proxy_id)
        if record.status in (ProxyLifecycleState.DELETING, ProxyLifecycleState.DELETED):
            raise ProxyStateConflictError(
                f"Cannot update proxy '{record.name}' in state '{record.status.value}'."
            )

        new_listen_host = request.listen_host or record.listen_host
        new_listen_port = request.listen_port if request.listen_port is not None else record.listen_port
        new_upstream_host = request.upstream_host or record.upstream_host
        new_upstream_port = (
            request.upstream_port if request.upstream_port is not None else record.upstream_port
        )
        new_enabled = request.enabled if request.enabled is not None else record.enabled

        upstream_changed = (
            request.listen_host is not None
            or request.listen_port is not None
            or request.upstream_host is not None
            or request.upstream_port is not None
            or request.enabled is not None
        )

        if upstream_changed:
            try:
                await self.toxiproxy.update_proxy(
                    record.toxiproxy_name,
                    ToxiproxyUpdateRequest(
                        listen=f"{new_listen_host}:{new_listen_port}",
                        upstream=f"{new_upstream_host}:{new_upstream_port}",
                        enabled=new_enabled,
                    ),
                )
            except ToxiproxyNotFoundError as exc:
                raise EntityNotFoundException(
                    f"Backing Toxiproxy instance '{record.toxiproxy_name}' was not found."
                ) from exc
            except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
                sanitized = _sanitize_error_message(exc, self._auth_token)
                raise ProxyUpstreamUnavailableError(
                    f"Toxiproxy unavailable during update of '{record.name}': {sanitized}"
                ) from exc
            except ToxiproxyError as exc:
                sanitized = _sanitize_error_message(exc, self._auth_token)
                raise ProxyUpstreamRejectionError(
                    f"Toxiproxy rejected update for '{record.name}': {sanitized}"
                ) from exc

        record.listen_host = new_listen_host
        record.listen_port = new_listen_port
        record.upstream_host = new_upstream_host
        record.upstream_port = new_upstream_port
        record.enabled = new_enabled
        if request.metadata is not None:
            record.config_metadata = dict(request.metadata)
        record.updated_at = datetime.now(timezone.utc)

        updated = await self.proxy_repo.update(tenant_id, record)
        await self._audit(
            tenant_id,
            user_id,
            "PROXY_UPDATED",
            updated.id,
            {
                "name": updated.name,
                "listen": updated.listen_addr,
                "upstream": updated.upstream_addr,
                "enabled": updated.enabled,
            },
        )
        return updated

    async def delete_proxy(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID],
        proxy_id: UUID,
    ) -> ProxyDeleteResponse:
        record = await self.get_proxy(tenant_id, proxy_id)

        # Idempotent terminal state
        if record.status == ProxyLifecycleState.DELETED:
            return ProxyDeleteResponse(
                id=record.id,
                name=record.name,
                toxiproxy_name=record.toxiproxy_name,
                status=ProxyLifecycleState.DELETED,
                message=f"Proxy '{record.name}' is already deleted.",
            )

        record.status = ProxyLifecycleState.DELETING
        record.updated_at = datetime.now(timezone.utc)
        record = await self.proxy_repo.update(tenant_id, record)

        try:
            await self.toxiproxy.delete_proxy(record.toxiproxy_name)
        except ToxiproxyNotFoundError:
            # Proxy is already absent in Toxiproxy; proceed to mark DELETED cleanly
            logger.info(
                "Proxy %s already missing in Toxiproxy; finalizing DELETED state.",
                record.toxiproxy_name,
            )
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            sanitized = _sanitize_error_message(exc, self._auth_token)
            record.status = ProxyLifecycleState.FAILED
            record.error_summary = f"Cleanup retry required: {sanitized}"
            record.updated_at = datetime.now(timezone.utc)
            await self.proxy_repo.update(tenant_id, record)
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_DELETE_FAILED",
                record.id,
                {"name": record.name, "error": sanitized},
            )
            raise ProxyUpstreamUnavailableError(
                f"Toxiproxy unavailable while deleting proxy '{record.name}': {sanitized}"
            ) from exc

        now = datetime.now(timezone.utc)
        record.status = ProxyLifecycleState.DELETED
        record.deleted_at = now
        record.updated_at = now
        record.error_summary = None
        record = await self.proxy_repo.update(tenant_id, record)

        await self._audit(
            tenant_id,
            user_id,
            "PROXY_DELETED",
            record.id,
            {"name": record.name, "toxiproxy_name": record.toxiproxy_name},
        )
        return ProxyDeleteResponse(
            id=record.id,
            name=record.name,
            toxiproxy_name=record.toxiproxy_name,
            status=record.status,
            message=f"Proxy '{record.name}' deleted.",
        )

    async def cleanup_sandbox_proxies(
        self,
        tenant_id: UUID,
        sandbox_id: UUID,
        user_id: Optional[UUID] = None,
    ) -> SandboxProxyCleanupResult:
        """Cleans up all non-deleted proxies associated with a terminating sandbox."""
        proxies = await self.proxy_repo.list_by_tenant(
            tenant_id=tenant_id,
            sandbox_id=sandbox_id,
            include_deleted=False,
        )
        cleaned_ids: List[UUID] = []
        failed_ids: List[UUID] = []

        for proxy in proxies:
            try:
                await self.delete_proxy(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    proxy_id=proxy.id,
                )
                cleaned_ids.append(proxy.id)
                reliability_metrics.inc("proxies_cleaned")
            except Exception as exc:
                reliability_metrics.inc("cleanup_failures")
                logger.warning(
                    "Sandbox %s cleanup failed for proxy %s: %s",
                    sandbox_id,
                    proxy.id,
                    _sanitize_error_message(exc, self._auth_token),
                )
                failed_ids.append(proxy.id)

        if proxies:
            await self._audit(
                tenant_id,
                user_id,
                "PROXY_SANDBOX_CLEANUP",
                sandbox_id,
                {
                    "sandbox_id": str(sandbox_id),
                    "cleaned_count": len(cleaned_ids),
                    "failed_count": len(failed_ids),
                    "cleaned_proxy_ids": [str(pid) for pid in cleaned_ids],
                    "failed_proxy_ids": [str(pid) for pid in failed_ids],
                },
            )

        return SandboxProxyCleanupResult(
            sandbox_id=sandbox_id,
            cleaned_count=len(cleaned_ids),
            failed_count=len(failed_ids),
            cleaned_proxy_ids=cleaned_ids,
            failed_proxy_ids=failed_ids,
        )

    # ==========================================================================
    # Toxic Management (Tenant-Scoped Delegation to AsyncToxiproxyClient)
    # ==========================================================================

    async def _require_active_proxy(self, tenant_id: UUID, proxy_id: UUID) -> ProxyRecord:
        record = await self.get_proxy(tenant_id, proxy_id)
        if record.status != ProxyLifecycleState.ACTIVE:
            raise ProxyStateConflictError(
                f"Proxy '{record.name}' is in state '{record.status.value}' and cannot manage toxics."
            )
        return record

    async def list_toxics(self, tenant_id: UUID, proxy_id: UUID) -> List[ToxicResponse]:
        record = await self._require_active_proxy(tenant_id, proxy_id)
        try:
            return await self.toxiproxy.list_toxics(record.toxiproxy_name)
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            raise ProxyUpstreamUnavailableError(_sanitize_error_message(exc, self._auth_token)) from exc
        except ToxiproxyNotFoundError as exc:
            raise EntityNotFoundException(
                f"Backing Toxiproxy instance '{record.toxiproxy_name}' was not found."
            ) from exc

    async def add_toxic(
        self,
        tenant_id: UUID,
        user_id: UUID,
        proxy_id: UUID,
        request: ToxicCreateRequest,
    ) -> ToxicResponse:
        record = await self._require_active_proxy(tenant_id, proxy_id)
        try:
            toxic = await self.toxiproxy.add_toxic(record.toxiproxy_name, request)
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            raise ProxyUpstreamUnavailableError(_sanitize_error_message(exc, self._auth_token)) from exc
        except ToxiproxyConflictError as exc:
            raise DuplicateEntityException(_sanitize_error_message(exc, self._auth_token)) from exc
        except ToxiproxyError as exc:
            raise ProxyUpstreamRejectionError(_sanitize_error_message(exc, self._auth_token)) from exc

        await self._audit(
            tenant_id,
            user_id,
            "PROXY_TOXIC_ADDED",
            record.id,
            {"proxy_name": record.name, "toxic_name": toxic.name, "toxic_type": toxic.type},
        )
        return toxic

    async def update_toxic(
        self,
        tenant_id: UUID,
        user_id: UUID,
        proxy_id: UUID,
        toxic_name: str,
        request: ToxicUpdateRequest,
    ) -> ToxicResponse:
        record = await self._require_active_proxy(tenant_id, proxy_id)
        try:
            toxic = await self.toxiproxy.update_toxic(record.toxiproxy_name, toxic_name, request)
        except ToxiproxyNotFoundError as exc:
            raise EntityNotFoundException(
                f"Toxic '{toxic_name}' not found on proxy '{record.name}'."
            ) from exc
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            raise ProxyUpstreamUnavailableError(_sanitize_error_message(exc, self._auth_token)) from exc
        except ToxiproxyError as exc:
            raise ProxyUpstreamRejectionError(_sanitize_error_message(exc, self._auth_token)) from exc

        await self._audit(
            tenant_id,
            user_id,
            "PROXY_TOXIC_UPDATED",
            record.id,
            {"proxy_name": record.name, "toxic_name": toxic.name},
        )
        return toxic

    async def delete_toxic(
        self,
        tenant_id: UUID,
        user_id: UUID,
        proxy_id: UUID,
        toxic_name: str,
    ) -> None:
        record = await self._require_active_proxy(tenant_id, proxy_id)
        try:
            await self.toxiproxy.delete_toxic(record.toxiproxy_name, toxic_name)
        except ToxiproxyNotFoundError:
            # Idempotent delete if toxic already missing
            return
        except (ToxiproxyConnectionError, ToxiproxyTimeoutError, ToxiproxyServerError) as exc:
            raise ProxyUpstreamUnavailableError(_sanitize_error_message(exc, self._auth_token)) from exc
        except ToxiproxyError as exc:
            raise ProxyUpstreamRejectionError(_sanitize_error_message(exc, self._auth_token)) from exc

        await self._audit(
            tenant_id,
            user_id,
            "PROXY_TOXIC_DELETED",
            record.id,
            {"proxy_name": record.name, "toxic_name": toxic_name},
        )
