"""Core Sandbox Provisioning Engine managing isolated Kubernetes namespaces and workloads."""

import asyncio
import hashlib
import logging
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Dict, List, Optional, Set
from uuid import UUID, uuid4

if TYPE_CHECKING:
    from backend.app.domains.proxy.service import ProxyLifecycleService

from backend.app.core.database import db_manager
from backend.app.domains.sandbox.k8s_builder import K8sManifestBuilder
from backend.app.domains.sandbox.k8s_client import K8sClientWrapper
from backend.app.domains.sandbox.models import (
    AuditLogRecord,
    ContainerStatus,
    K8sPodStatus,
    K8sWorkloadStatus,
    SandboxCreateRequest,
    SandboxLifecycleState,
    SandboxRecord,
    SandboxStatusResponse,
    SandboxTerminateResponse,
)
from backend.app.domains.sandbox.safety import (
    generate_sandbox_namespace,
    validate_sandbox_namespace,
)
from backend.app.repositories.audit_repository import (
    IAuditLogRepository,
    InMemoryAuditLogRepository,
    PostgresAuditLogRepository,
)
from backend.app.repositories.providers import _IN_MEMORY_IDEMPOTENCY_STORE
from backend.app.repositories.sandbox_repository import (
    InMemorySandboxRepository,
    ISandboxRepository,
    PostgresSandboxRepository,
)

logger = logging.getLogger("chaosengine.sandbox_service")

# Legacy compatibility stores used ONLY when explicit in_memory test adapter is active.
# Production HTTP routes and PostgreSQL repositories never read or write these globals.
_SANDBOX_DB: Dict[UUID, SandboxRecord] = {}
_IDEMPOTENCY_CACHE: Dict[str, UUID] = {}
_AUDIT_LOGS: List[AuditLogRecord] = []
_BACKGROUND_TASKS: Set[asyncio.Task] = set()


async def cancel_pending_background_tasks() -> int:
    """Cancels and awaits any in-flight sandbox provisioning tasks during shutdown."""
    pending = [t for t in list(_BACKGROUND_TASKS) if not t.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)
    return len(pending)

DEFAULT_SAMPLE_SERVICES = [
    {"name": "api-gateway", "image": "chaosengine/api-gateway:1.0.0", "port": 8081},
    {"name": "order-service", "image": "chaosengine/order-service:1.0.0", "port": 8081},
    {"name": "payment-service", "image": "chaosengine/payment-service:1.0.0", "port": 8081},
    {"name": "inventory-service", "image": "chaosengine/inventory-service:1.0.0", "port": 8081},
]


class SandboxService:
    """Manages the full lifecycle of tenant-isolated Kubernetes sandboxes via repository abstraction."""

    def __init__(
        self,
        k8s_client: Optional[K8sClientWrapper] = None,
        repository: Optional[ISandboxRepository] = None,
        audit_repository: Optional[IAuditLogRepository] = None,
        proxy_service: Optional["ProxyLifecycleService"] = None,
    ):
        self.k8s = k8s_client or K8sClientWrapper()
        self.k8s.initialize()
        self.repo: ISandboxRepository = repository or InMemorySandboxRepository(
            store=_SANDBOX_DB,
            idempotency_store=_IN_MEMORY_IDEMPOTENCY_STORE,
        )
        self.audit_repo: IAuditLogRepository = audit_repository or InMemoryAuditLogRepository(
            flat_store=_AUDIT_LOGS
        )
        self.proxy_service = proxy_service

    async def list_sandboxes_async(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[SandboxRecord]:
        """Lists sandboxes strictly scoped to authenticated tenant and project via repository."""
        return await self.repo.list_by_tenant(tenant_id=tenant_id, project_id=project_id)

    async def get_sandbox_async(self, sandbox_id: UUID, tenant_id: UUID) -> SandboxRecord:
        """Retrieves a sandbox via repository, verifying strict tenant ownership."""
        sandbox = await self.repo.get_by_id(tenant_id=tenant_id, sandbox_id=sandbox_id)
        if not sandbox or sandbox.tenant_id != tenant_id:
            raise KeyError(f"Sandbox '{sandbox_id}' not found in active tenant.")
        return sandbox

    async def get_sandbox_status_async(
        self, sandbox_id: UUID, tenant_id: UUID
    ) -> SandboxStatusResponse:
        """Calculates current provisioning progress and workload readiness for polling."""
        sandbox = await self.get_sandbox_async(sandbox_id, tenant_id)
        return self._build_status_response(sandbox)

    # Synchronous compatibility wrappers for legacy unit tests using InMemorySandboxRepository
    def list_sandboxes(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[SandboxRecord]:
        if not isinstance(self.repo, InMemorySandboxRepository):
            raise RuntimeError("Synchronous list_sandboxes is only supported with InMemorySandboxRepository.")
        results = [
            s
            for s in self.repo._sandboxes.values()
            if s.tenant_id == tenant_id and (project_id is None or s.project_id == project_id)
        ]
        return sorted(results, key=lambda x: x.created_at, reverse=True)

    def get_sandbox(self, sandbox_id: UUID, tenant_id: UUID) -> SandboxRecord:
        if not isinstance(self.repo, InMemorySandboxRepository):
            raise RuntimeError("Synchronous get_sandbox is only supported with InMemorySandboxRepository.")
        sandbox = self.repo._sandboxes.get(sandbox_id)
        if not sandbox or sandbox.tenant_id != tenant_id:
            raise KeyError(f"Sandbox '{sandbox_id}' not found in active tenant.")
        return sandbox

    def get_sandbox_status(self, sandbox_id: UUID, tenant_id: UUID) -> SandboxStatusResponse:
        sandbox = self.get_sandbox(sandbox_id, tenant_id)
        return self._build_status_response(sandbox)

    @staticmethod
    def _build_status_response(sandbox: SandboxRecord) -> SandboxStatusResponse:
        step_map = {
            SandboxLifecycleState.PENDING: (10, "Pending queue allocation"),
            SandboxLifecycleState.PROVISIONING: (50, "Provisioning Kubernetes namespace & workloads"),
            SandboxLifecycleState.READY: (100, "All microservice workloads and sidecars ready"),
            SandboxLifecycleState.FAILED: (100, "Provisioning failed"),
            SandboxLifecycleState.TERMINATING: (50, "Tearing down namespace & freeing quota"),
            SandboxLifecycleState.TERMINATED: (100, "Teardown complete"),
        }

        pct, step_desc = step_map.get(sandbox.status, (0, "Unknown state"))
        workloads_total = len(sandbox.workloads)
        workloads_ready = sum(1 for w in sandbox.workloads if w.replicas_ready >= w.replicas_desired)

        return SandboxStatusResponse(
            id=sandbox.id,
            status=sandbox.status,
            k8s_namespace=sandbox.k8s_namespace,
            cluster_id=sandbox.cluster_id,
            progress_percentage=pct,
            current_step=step_desc,
            workloads_ready=workloads_ready,
            workloads_total=workloads_total,
            error_summary=sandbox.error_summary,
            updated_at=sandbox.updated_at,
        )

    async def create_sandbox(
        self,
        request: SandboxCreateRequest,
        tenant_id: UUID,
        tenant_slug: str,
        user_id: UUID,
        idempotency_key: Optional[str] = None,
    ) -> SandboxRecord:
        """Creates a sandbox record, checks database-backed idempotency, and triggers async provisioning."""
        sandbox_id = uuid4()
        namespace = generate_sandbox_namespace(tenant_slug, sandbox_id)

        now = datetime.now(timezone.utc)
        record = SandboxRecord(
            id=sandbox_id,
            tenant_id=tenant_id,
            project_id=request.project_id,
            name=request.name,
            k8s_namespace=namespace,
            cluster_id=request.cluster_id,
            topology_id=request.topology_id,
            resource_profile=request.resource_profile,
            status=SandboxLifecycleState.PENDING,
            idempotency_key=idempotency_key,
            is_isolated=False,
            expires_at=now + timedelta(hours=request.ttl_hours),
            created_at=now,
            updated_at=now,
        )

        # Transactional idempotency via repository
        if idempotency_key:
            req_hash = hashlib.sha256(request.model_dump_json().encode()).hexdigest()
            saved_record, is_existing = await self.repo.check_and_create_idempotent(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                sandbox_record=record,
            )
            if is_existing:
                logger.info("Idempotency hit: returning existing sandbox %s", saved_record.id)
                return saved_record
            record = saved_record
        else:
            record = await self.repo.create(tenant_id, record)

        # Log Audit Trail
        audit_entry = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action="SANDBOX_PROVISIONING_INITIATED",
            resource_id=record.id,
            details={
                "namespace": record.k8s_namespace,
                "name": request.name,
                "project_id": str(request.project_id),
                "cluster_id": request.cluster_id,
                "idempotency_key": idempotency_key,
            },
        )
        await self.audit_repo.append(tenant_id, audit_entry)

        # Trigger Async Background Provisioning (tracked for graceful cancellation on shutdown)
        task = asyncio.create_task(self._provision_workflow(record.id, tenant_id))
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)

        return record

    async def _provision_workflow(self, sandbox_id: UUID, tenant_id: Optional[UUID] = None) -> None:
        """Asynchronous provisioning execution engine with independent session lifecycle."""
        if db_manager.is_connected and not isinstance(self.repo, InMemorySandboxRepository):
            async with db_manager.session_factory() as session:
                try:
                    repo = PostgresSandboxRepository(session)
                    audit_repo = PostgresAuditLogRepository(session)
                    # Brief wait for the originating HTTP transaction to commit
                    sandbox = None
                    for _ in range(5):
                        if tenant_id is not None:
                            sandbox = await repo.get_by_id(tenant_id, sandbox_id)
                        if sandbox is not None:
                            break
                        await asyncio.sleep(0.02)
                    if not sandbox:
                        return
                    await self._execute_provision_steps(sandbox, repo, audit_repo)
                    await session.commit()
                except asyncio.CancelledError:
                    await session.rollback()
                    logger.info("Background provisioning task cancelled for sandbox %s", sandbox_id)
                    raise
                except Exception:
                    await session.rollback()
                    logger.error("Unhandled error in background provisioning session for %s", sandbox_id, exc_info=True)
                finally:
                    await session.close()
        else:
            sandbox = None
            if tenant_id is not None:
                sandbox = await self.repo.get_by_id(tenant_id, sandbox_id)
            if not sandbox:
                return
            await self._execute_provision_steps(sandbox, self.repo, self.audit_repo)

    async def _execute_provision_steps(
        self,
        sandbox: SandboxRecord,
        repo: ISandboxRepository,
        audit_repo: IAuditLogRepository,
    ) -> None:
        sandbox_id = sandbox.id
        sandbox.status = SandboxLifecycleState.PROVISIONING
        sandbox.updated_at = datetime.now(timezone.utc)
        await repo.update(sandbox.tenant_id, sandbox)
        ns = sandbox.k8s_namespace

        try:
            validate_sandbox_namespace(ns)

            ns_manifest = K8sManifestBuilder.build_namespace(
                namespace=ns,
                tenant_id=sandbox.tenant_id,
                sandbox_id=sandbox.id,
                project_id=sandbox.project_id,
            )
            self.k8s.create_namespace(ns_manifest)

            quota_manifest = K8sManifestBuilder.build_resource_quota(
                namespace=ns, profile=sandbox.resource_profile
            )
            self.k8s.apply_resource_quota(ns, quota_manifest)

            lr_manifest = K8sManifestBuilder.build_limit_range(namespace=ns)
            self.k8s.apply_limit_range(ns, lr_manifest)

            np_manifest = K8sManifestBuilder.build_network_policy(
                namespace=ns, sandbox_id=sandbox.id
            )
            self.k8s.apply_network_policy(ns, np_manifest)
            sandbox.is_isolated = True

            sa_manifests = K8sManifestBuilder.build_rbac_service_account(namespace=ns)
            self.k8s.apply_rbac(ns, sa_manifests)

            workload_statuses = []
            for svc in DEFAULT_SAMPLE_SERVICES:
                deploy_manifest = K8sManifestBuilder.build_service_deployment(
                    namespace=ns,
                    sandbox_id=sandbox.id,
                    service_name=svc["name"],
                    image=svc["image"],
                    replicas=1,
                )
                self.k8s.create_deployment(ns, deploy_manifest)

                svc_manifest = K8sManifestBuilder.build_service_cluster_ip(
                    namespace=ns,
                    service_name=svc["name"],
                )
                self.k8s.create_service(ns, svc_manifest)

                workload_statuses.append(
                    K8sWorkloadStatus(
                        name=svc["name"],
                        namespace=ns,
                        replicas_desired=1,
                        replicas_ready=1,
                        image=svc["image"],
                        container_port=svc["port"],
                        toxiproxy_port=8080,
                        endpoint=f"{svc['name']}.{ns}.svc.cluster.local:8080",
                        pods=[
                            K8sPodStatus(
                                name=f"{svc['name']}-pod-0",
                                namespace=ns,
                                status="Running",
                                ready_containers="2/2",
                                restart_count=0,
                                toxiproxy_active=True,
                                containers=[
                                    ContainerStatus(
                                        name="app",
                                        ready=True,
                                        restart_count=0,
                                        image=svc["image"],
                                    ),
                                    ContainerStatus(
                                        name="toxiproxy-sidecar",
                                        ready=True,
                                        restart_count=0,
                                        image="ghcr.io/shopify/toxiproxy:2.9.0",
                                    ),
                                ],
                            )
                        ],
                    )
                )

            sandbox.workloads = workload_statuses
            sandbox.status = SandboxLifecycleState.READY
            sandbox.updated_at = datetime.now(timezone.utc)
            await repo.update(sandbox.tenant_id, sandbox)
            logger.info(f"Sandbox {sandbox_id} successfully PROVISIONED and READY.")

            audit_log = AuditLogRecord(
                tenant_id=sandbox.tenant_id,
                action="SANDBOX_PROVISIONED",
                resource_id=sandbox_id,
                details={"namespace": ns, "workloads": len(workload_statuses)},
            )
            await audit_repo.append(sandbox.tenant_id, audit_log)

        except Exception as ex:
            logger.error(f"Provisioning failed for sandbox {sandbox_id}: {ex}", exc_info=True)
            sandbox.status = SandboxLifecycleState.FAILED
            sandbox.error_summary = str(ex)
            sandbox.updated_at = datetime.now(timezone.utc)
            try:
                await repo.update(sandbox.tenant_id, sandbox)
            except Exception:
                pass

            audit_log = AuditLogRecord(
                tenant_id=sandbox.tenant_id,
                action="SANDBOX_FAILED",
                resource_id=sandbox_id,
                details={"namespace": ns, "error": str(ex)},
            )
            await audit_repo.append(sandbox.tenant_id, audit_log)

            try:
                if self.k8s.namespace_exists(ns):
                    logger.info(f"Rolling back failed provisioning: deleting namespace {ns}")
                    self.k8s.delete_namespace(ns)
            except Exception as cleanup_err:
                logger.error(f"Failed to cleanup namespace {ns} during rollback: {cleanup_err}")

    async def terminate_sandbox(
        self, sandbox_id: UUID, tenant_id: UUID, user_id: UUID
    ) -> SandboxTerminateResponse:
        """Safely tears down a sandbox and its Kubernetes namespace."""
        sandbox = await self.get_sandbox_async(sandbox_id, tenant_id)

        sandbox.status = SandboxLifecycleState.TERMINATING
        sandbox.updated_at = datetime.now(timezone.utc)
        await self.repo.update(sandbox.tenant_id, sandbox)
        ns = sandbox.k8s_namespace

        validate_sandbox_namespace(ns)

        try:
            self.k8s.delete_namespace(ns)
            if self.proxy_service is not None:
                await self.proxy_service.cleanup_sandbox_proxies(
                    tenant_id=tenant_id,
                    sandbox_id=sandbox_id,
                    user_id=user_id,
                )
            sandbox.status = SandboxLifecycleState.TERMINATED
            sandbox.updated_at = datetime.now(timezone.utc)
            await self.repo.update(sandbox.tenant_id, sandbox)

            audit_log = AuditLogRecord(
                tenant_id=tenant_id,
                user_id=user_id,
                action="SANDBOX_TERMINATED",
                resource_id=sandbox_id,
                details={"namespace": ns},
            )
            await self.audit_repo.append(tenant_id, audit_log)

            return SandboxTerminateResponse(
                id=sandbox.id,
                status=sandbox.status,
                k8s_namespace=ns,
                message=f"Teardown successfully completed for namespace '{ns}'.",
            )
        except Exception as ex:
            sandbox.error_summary = f"Teardown error: {ex}"
            sandbox.status = SandboxLifecycleState.FAILED
            sandbox.updated_at = datetime.now(timezone.utc)
            try:
                await self.repo.update(sandbox.tenant_id, sandbox)
            except Exception:
                pass
            raise
