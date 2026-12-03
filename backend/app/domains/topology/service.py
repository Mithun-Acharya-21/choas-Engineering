"""Core Topology Management Service: handles versioning, DAG validation, and M3 sandbox deployment."""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional
from uuid import UUID, uuid4
from fastapi import HTTPException, status

from backend.app.domains.sandbox.k8s_builder import K8sManifestBuilder
from backend.app.domains.sandbox.k8s_client import K8sClientWrapper
from backend.app.domains.sandbox.models import (
    AuditLogRecord,
    ContainerStatus,
    K8sPodStatus,
    K8sWorkloadStatus,
    SandboxLifecycleState,
)
from backend.app.domains.sandbox.service import _AUDIT_LOGS, _SANDBOX_DB
from backend.app.domains.topology.models import (
    NodeType,
    TopologyCreateRequest,
    TopologyDeployResponse,
    TopologyEdge,
    TopologyNode,
    TopologyRecord,
    TopologyUpdateRequest,
    TopologyValidationResult,
    TopologyVersionRecord,
)
from backend.app.domains.topology.validator import TopologyValidator
from backend.app.repositories.audit_repository import (
    IAuditLogRepository,
    InMemoryAuditLogRepository,
)
from backend.app.repositories.sandbox_repository import (
    InMemorySandboxRepository,
    ISandboxRepository,
)
from backend.app.repositories.topology_repository import (
    InMemoryTopologyRepository,
    ITopologyRepository,
)

logger = logging.getLogger("chaosengine.topology_service")

# Legacy compatibility stores used ONLY when explicit in_memory test adapter is active.
# Production HTTP routes and PostgreSQL repositories never read or write these globals.
_TOPOLOGY_DB: Dict[UUID, TopologyRecord] = {}
_TOPOLOGY_VERSIONS: Dict[UUID, List[TopologyVersionRecord]] = {}


class TopologyService:
    """Manages project microservice topologies, version histories, and sandbox deployment via repository abstraction."""

    def __init__(
        self,
        k8s_client: Optional[K8sClientWrapper] = None,
        repository: Optional[ITopologyRepository] = None,
        audit_repository: Optional[IAuditLogRepository] = None,
        sandbox_repository: Optional[ISandboxRepository] = None,
    ):
        self.k8s = k8s_client or K8sClientWrapper()
        self.repo: ITopologyRepository = repository or InMemoryTopologyRepository(
            store=_TOPOLOGY_DB, versions_store=_TOPOLOGY_VERSIONS
        )
        self.audit_repo: IAuditLogRepository = audit_repository or InMemoryAuditLogRepository(
            flat_store=_AUDIT_LOGS
        )
        self.sandbox_repo: ISandboxRepository = sandbox_repository or InMemorySandboxRepository(
            store=_SANDBOX_DB
        )

    def validate_topology(
        self,
        nodes: List[TopologyNode],
        edges: List[TopologyEdge],
    ) -> TopologyValidationResult:
        """Runs graph validation without persisting."""
        return TopologyValidator.validate(nodes=nodes, edges=edges)

    def _build_initial_topology(
        self,
        request: TopologyCreateRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> tuple[TopologyRecord, TopologyVersionRecord, AuditLogRecord]:
        validation = TopologyValidator.validate(nodes=request.nodes, edges=request.edges)
        if not validation.is_valid:
            error_msgs = "; ".join([e.message for e in validation.errors])
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Topology validation failed: {error_msgs}",
            )

        topology_id = uuid4()
        now = datetime.now(timezone.utc)

        record = TopologyRecord(
            id=topology_id,
            tenant_id=tenant_id,
            project_id=request.project_id,
            name=request.name,
            description=request.description,
            version=1,
            nodes=request.nodes,
            edges=request.edges,
            groups=request.groups,
            created_at=now,
            updated_at=now,
            created_by=user_id,
        )

        version_snapshot = TopologyVersionRecord(
            id=uuid4(),
            topology_id=topology_id,
            version=1,
            name=record.name,
            nodes=record.nodes,
            edges=record.edges,
            groups=record.groups,
            created_at=now,
            created_by=user_id,
        )

        audit_log = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action="TOPOLOGY_CREATED",
            resource_type="TOPOLOGY",
            resource_id=topology_id,
            details={"name": record.name, "nodes": len(record.nodes), "version": 1},
        )
        return record, version_snapshot, audit_log

    async def create_topology_async(
        self,
        request: TopologyCreateRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> TopologyRecord:
        """Validates and persists a new microservice topology (Version 1) via repository."""
        record, version_snapshot, audit_log = self._build_initial_topology(request, tenant_id, user_id)
        created = await self.repo.create(tenant_id, record)
        await self.repo.add_version(tenant_id, version_snapshot)
        await self.audit_repo.append(tenant_id, audit_log)
        logger.info(f"Created topology {created.id} (version 1) for project {request.project_id}")
        return created

    async def get_topology_async(self, topology_id: UUID, tenant_id: UUID) -> TopologyRecord:
        """Retrieves topology strictly scoped to authenticated tenant via repository."""
        record = await self.repo.get_by_id(tenant_id, topology_id)
        if not record or record.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Topology {topology_id} not found",
            )
        return record

    async def list_topologies_async(
        self,
        tenant_id: UUID,
        project_id: Optional[UUID] = None,
    ) -> List[TopologyRecord]:
        """Lists topologies filtered by tenant and optional project via repository."""
        return await self.repo.list_by_tenant(tenant_id, project_id)

    async def update_topology_async(
        self,
        topology_id: UUID,
        request: TopologyUpdateRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> TopologyRecord:
        """Updates topology enforcing optimistic concurrency control via repository."""
        record = await self.get_topology_async(topology_id, tenant_id)
        updated, version_snapshot, audit_log = self._apply_topology_update(record, request, tenant_id, user_id)
        persisted = await self.repo.update(tenant_id, updated)
        await self.repo.add_version(tenant_id, version_snapshot)
        await self.audit_repo.append(tenant_id, audit_log)
        logger.info(f"Updated topology {topology_id} to version {persisted.version}")
        return persisted

    async def list_versions_async(self, topology_id: UUID, tenant_id: UUID) -> List[TopologyVersionRecord]:
        """Lists historical snapshots for a topology via repository."""
        await self.get_topology_async(topology_id, tenant_id)
        return await self.repo.get_versions(tenant_id, topology_id)

    async def revert_to_version_async(
        self,
        topology_id: UUID,
        target_version: int,
        tenant_id: UUID,
        user_id: UUID,
    ) -> TopologyRecord:
        """Reverts topology state to a historical version snapshot via repository."""
        record = await self.get_topology_async(topology_id, tenant_id)
        versions = await self.repo.get_versions(tenant_id, topology_id)
        reverted, revert_snapshot, audit_log = self._apply_topology_revert(
            record, versions, target_version, tenant_id, user_id
        )
        persisted = await self.repo.update(tenant_id, reverted)
        await self.repo.add_version(tenant_id, revert_snapshot)
        await self.audit_repo.append(tenant_id, audit_log)
        return persisted

    @staticmethod
    def _apply_topology_update(
        record: TopologyRecord,
        request: TopologyUpdateRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> tuple[TopologyRecord, TopologyVersionRecord, AuditLogRecord]:
        if record.version != request.expected_version:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Version conflict: current topology version is {record.version}, "
                    f"but update expected version {request.expected_version}. "
                    "Reload the topology before saving."
                ),
            )

        validation = TopologyValidator.validate(request.nodes, request.edges)
        if not validation.is_valid:
            error_msgs = "; ".join([e.message for e in validation.errors])
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Topology validation failed: {error_msgs}",
            )

        now = datetime.now(timezone.utc)
        new_version = record.version + 1

        if request.name:
            record.name = request.name
        if request.description is not None:
            record.description = request.description
        record.nodes = request.nodes
        record.edges = request.edges
        record.groups = request.groups
        record.version = new_version
        record.updated_at = now

        version_snapshot = TopologyVersionRecord(
            id=uuid4(),
            topology_id=record.id,
            version=new_version,
            name=record.name,
            nodes=record.nodes,
            edges=record.edges,
            groups=record.groups,
            created_at=now,
            created_by=user_id,
        )

        audit_log = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action="TOPOLOGY_UPDATED",
            resource_type="TOPOLOGY",
            resource_id=record.id,
            details={"version": new_version, "nodes": len(record.nodes)},
        )
        return record, version_snapshot, audit_log

    @staticmethod
    def _apply_topology_revert(
        record: TopologyRecord,
        versions: List[TopologyVersionRecord],
        target_version: int,
        tenant_id: UUID,
        user_id: UUID,
    ) -> tuple[TopologyRecord, TopologyVersionRecord, AuditLogRecord]:
        target_snapshot = next((v for v in versions if v.version == target_version), None)
        if not target_snapshot:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Version {target_version} not found for topology {record.id}",
            )

        now = datetime.now(timezone.utc)
        new_version = record.version + 1

        record.name = target_snapshot.name
        record.nodes = target_snapshot.nodes
        record.edges = target_snapshot.edges
        record.groups = target_snapshot.groups
        record.version = new_version
        record.updated_at = now

        revert_snapshot = TopologyVersionRecord(
            id=uuid4(),
            topology_id=record.id,
            version=new_version,
            name=f"{record.name} (reverted to v{target_version})",
            nodes=record.nodes,
            edges=record.edges,
            groups=record.groups,
            created_at=now,
            created_by=user_id,
        )

        audit_log = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action="TOPOLOGY_REVERTED",
            resource_type="TOPOLOGY",
            resource_id=record.id,
            details={"reverted_to": target_version, "new_version": new_version},
        )
        return record, revert_snapshot, audit_log

    # Synchronous compatibility wrappers for legacy unit tests
    def _ensure_in_memory(self) -> InMemoryTopologyRepository:
        if not isinstance(self.repo, InMemoryTopologyRepository):
            raise RuntimeError("Synchronous methods are only supported with InMemoryTopologyRepository.")
        return self.repo

    def create_topology(
        self, request: TopologyCreateRequest, tenant_id: UUID, user_id: UUID
    ) -> TopologyRecord:
        repo = self._ensure_in_memory()
        record, version_snapshot, audit_log = self._build_initial_topology(request, tenant_id, user_id)
        repo._topologies[record.id] = record
        repo._versions[record.id] = [version_snapshot]
        if isinstance(self.audit_repo, InMemoryAuditLogRepository) and self.audit_repo._flat_store is not None:
            self.audit_repo._flat_store.append(audit_log)
        return record

    def get_topology(self, topology_id: UUID, tenant_id: UUID) -> TopologyRecord:
        repo = self._ensure_in_memory()
        record = repo._topologies.get(topology_id)
        if not record or record.tenant_id != tenant_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Topology {topology_id} not found")
        return record

    def list_topologies(self, tenant_id: UUID, project_id: Optional[UUID] = None) -> List[TopologyRecord]:
        repo = self._ensure_in_memory()
        results = [
            t for t in repo._topologies.values()
            if t.tenant_id == tenant_id and (project_id is None or t.project_id == project_id)
        ]
        return sorted(results, key=lambda x: x.updated_at, reverse=True)

    def update_topology(
        self, topology_id: UUID, request: TopologyUpdateRequest, tenant_id: UUID, user_id: UUID
    ) -> TopologyRecord:
        repo = self._ensure_in_memory()
        record = self.get_topology(topology_id, tenant_id)
        updated, version_snapshot, audit_log = self._apply_topology_update(record, request, tenant_id, user_id)
        repo._topologies[topology_id] = updated
        repo._versions.setdefault(topology_id, []).append(version_snapshot)
        if isinstance(self.audit_repo, InMemoryAuditLogRepository) and self.audit_repo._flat_store is not None:
            self.audit_repo._flat_store.append(audit_log)
        return updated

    def list_versions(self, topology_id: UUID, tenant_id: UUID) -> List[TopologyVersionRecord]:
        repo = self._ensure_in_memory()
        self.get_topology(topology_id, tenant_id)
        return sorted(repo._versions.get(topology_id, []), key=lambda x: x.version, reverse=True)

    def revert_to_version(
        self, topology_id: UUID, target_version: int, tenant_id: UUID, user_id: UUID
    ) -> TopologyRecord:
        repo = self._ensure_in_memory()
        record = self.get_topology(topology_id, tenant_id)
        versions = repo._versions.get(topology_id, [])
        reverted, revert_snapshot, audit_log = self._apply_topology_revert(
            record, versions, target_version, tenant_id, user_id
        )
        repo._topologies[topology_id] = reverted
        repo._versions.setdefault(topology_id, []).append(revert_snapshot)
        if isinstance(self.audit_repo, InMemoryAuditLogRepository) and self.audit_repo._flat_store is not None:
            self.audit_repo._flat_store.append(audit_log)
        return reverted

    async def deploy_topology_to_sandbox(
        self,
        sandbox_id: UUID,
        topology_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
    ) -> TopologyDeployResponse:
        """Translates validated topology into approved Kubernetes manifests and deploys into sandbox."""
        sandbox = await self.sandbox_repo.get_by_id(tenant_id, sandbox_id)
        if not sandbox or sandbox.tenant_id != tenant_id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Sandbox {sandbox_id} not found in active tenant",
            )

        if sandbox.status != SandboxLifecycleState.READY:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Sandbox {sandbox_id} is in status '{sandbox.status}'. Topologies can only be deployed to READY sandboxes.",
            )

        topology = await self.get_topology_async(topology_id, tenant_id)
        validation = TopologyValidator.validate(topology.nodes, topology.edges)
        if not validation.is_valid:
            error_msgs = "; ".join([e.message for e in validation.errors])
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Topology contains invalid configurations: {error_msgs}",
            )

        ns = sandbox.k8s_namespace
        deployed_workloads: List[K8sWorkloadStatus] = []

        try:
            for node in topology.nodes:
                if node.node_type == NodeType.EXTERNAL:
                    logger.info(f"Skipping in-cluster deployment for EXTERNAL node '{node.id}'")
                    continue

                deploy_manifest = K8sManifestBuilder.build_service_deployment(
                    namespace=ns,
                    sandbox_id=sandbox_id,
                    service_name=node.id,
                    image=node.image,
                    replicas=node.replicas,
                )
                self.k8s.create_deployment(ns, deploy_manifest)

                svc_manifest = K8sManifestBuilder.build_service_cluster_ip(
                    namespace=ns,
                    service_name=node.id,
                )
                self.k8s.create_service(ns, svc_manifest)

                deployed_workloads.append(
                    K8sWorkloadStatus(
                        name=node.id,
                        namespace=ns,
                        replicas_desired=node.replicas,
                        replicas_ready=node.replicas,
                        image=node.image,
                        container_port=node.container_port,
                        toxiproxy_port=8080,
                        endpoint=f"{node.id}.{ns}.svc.cluster.local:8080",
                        pods=[
                            K8sPodStatus(
                                name=f"{node.id}-pod-0",
                                namespace=ns,
                                status="Running",
                                ready_containers=f"{node.replicas * 2}/{node.replicas * 2}",
                                restart_count=0,
                                toxiproxy_active=True,
                                containers=[
                                    ContainerStatus(
                                        name="app",
                                        ready=True,
                                        restart_count=0,
                                        image=node.image,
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

            sandbox.topology_id = str(topology_id)
            sandbox.workloads = deployed_workloads
            sandbox.updated_at = datetime.now(timezone.utc)
            await self.sandbox_repo.update(tenant_id, sandbox)

            audit_log = AuditLogRecord(
                tenant_id=tenant_id,
                user_id=user_id,
                action="TOPOLOGY_DEPLOYED_TO_SANDBOX",
                resource_type="TOPOLOGY",
                resource_id=topology_id,
                details={
                    "sandbox_id": str(sandbox_id),
                    "namespace": ns,
                    "version": topology.version,
                    "workloads_deployed": len(deployed_workloads),
                },
            )
            await self.audit_repo.append(tenant_id, audit_log)

            logger.info(
                f"Successfully deployed topology {topology_id} (v{topology.version}) "
                f"to sandbox {sandbox_id} ({len(deployed_workloads)} workloads)"
            )

            return TopologyDeployResponse(
                sandbox_id=sandbox_id,
                topology_id=topology_id,
                topology_version=topology.version,
                status="DEPLOYED",
                workloads_deployed=len(deployed_workloads),
                namespace=ns,
                message=f"Successfully deployed {len(deployed_workloads)} services to namespace {ns}",
                deployed_at=datetime.now(timezone.utc),
            )

        except HTTPException:
            raise
        except Exception as ex:
            logger.error(f"Deployment failed for topology {topology_id} to sandbox {sandbox_id}: {ex}", exc_info=True)
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"Kubernetes workload deployment failed: {str(ex)}",
            )
