"""Reconciliation watchdog engine.

Reconciles database records against live Kubernetes state, detects and purges
orphaned namespaces, recovers stuck provisioning workflows, and enforces TTL limits.
"""

import asyncio
from datetime import datetime, timezone
import logging
from typing import Any, Dict, Optional

from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.domains.sandbox.k8s_client import K8sClientWrapper
from backend.app.domains.sandbox.models import SandboxLifecycleState
from backend.app.domains.sandbox.safety import validate_sandbox_namespace
from backend.app.repositories.sandbox_repository import (
    InMemorySandboxRepository,
    ISandboxRepository,
    PostgresSandboxRepository,
)

logger = logging.getLogger("chaosengine.reconciler")


class SandboxReconciler:
    """Watchdog loop reconciling Kubernetes namespaces and PostgreSQL sandbox state."""

    def __init__(
        self,
        k8s_client: K8sClientWrapper,
        sandbox_repository: Optional[ISandboxRepository] = None,
    ):
        self.k8s = k8s_client
        self._explicit_repo = sandbox_repository

    async def run_reconciliation(self) -> Dict[str, Any]:
        """Executes a full reconciliation pass with an independent database session lifecycle."""
        if self._explicit_repo is not None:
            return await self._reconcile_with_repo(self._explicit_repo)

        if db_manager.is_connected:
            async with db_manager.session_factory() as session:
                try:
                    repo = PostgresSandboxRepository(session)
                    report = await self._reconcile_with_repo(repo)
                    await session.commit()
                    return report
                except asyncio.CancelledError:
                    await session.rollback()
                    logger.info("Sandbox reconciliation task cancelled gracefully.")
                    raise
                except Exception:
                    await session.rollback()
                    raise
                finally:
                    await session.close()

        from backend.app.domains.sandbox.service import _SANDBOX_DB
        return await self._reconcile_with_repo(InMemorySandboxRepository(store=_SANDBOX_DB))

    @staticmethod
    def _ensure_utc(dt: datetime) -> datetime:
        """Normalizes naive or offset-aware datetimes to timezone-aware UTC."""
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)

    async def _reconcile_with_repo(self, repo: ISandboxRepository) -> Dict[str, Any]:
        now = datetime.now(timezone.utc)
        report: Dict[str, Any] = {
            "stuck_sandboxes_recovered": 0,
            "expired_sandboxes_terminated": 0,
            "orphaned_namespaces_purged": 0,
            "timestamp": now.isoformat(),
        }

        all_sandboxes = await repo.list_all_for_reconciliation()

        # 1. Recover sandboxes stuck in PROVISIONING beyond timeout
        for sandbox in all_sandboxes:
            if sandbox.status == SandboxLifecycleState.PROVISIONING:
                updated_utc = self._ensure_utc(sandbox.updated_at)
                elapsed_seconds = (now - updated_utc).total_seconds()
                if elapsed_seconds > settings.K8S_PROVISIONING_TIMEOUT_SECONDS:
                    logger.warning(
                        f"Sandbox {sandbox.id} stuck in PROVISIONING for {elapsed_seconds}s. Marking FAILED."
                    )
                    sandbox.status = SandboxLifecycleState.FAILED
                    sandbox.error_summary = (
                        f"Provisioning timed out after {int(elapsed_seconds)} seconds."
                    )
                    sandbox.updated_at = now
                    await repo.update(sandbox.tenant_id, sandbox)
                    report["stuck_sandboxes_recovered"] += 1

                    if self.k8s.namespace_exists(sandbox.k8s_namespace):
                        try:
                            self.k8s.delete_namespace(sandbox.k8s_namespace)
                        except Exception as e:
                            logger.error(f"Failed to delete namespace for stuck sandbox: {e}")

        # 2. Terminate sandboxes exceeding expires_at TTL
        for sandbox in all_sandboxes:
            expires_utc = self._ensure_utc(sandbox.expires_at)
            if sandbox.status == SandboxLifecycleState.READY and now > expires_utc:
                logger.info(f"Sandbox {sandbox.id} reached TTL expiration ({sandbox.expires_at}). Terminating.")
                sandbox.status = SandboxLifecycleState.TERMINATING
                sandbox.updated_at = now
                await repo.update(sandbox.tenant_id, sandbox)
                try:
                    validate_sandbox_namespace(sandbox.k8s_namespace)
                    self.k8s.delete_namespace(sandbox.k8s_namespace)
                    sandbox.status = SandboxLifecycleState.TERMINATED
                    sandbox.updated_at = datetime.now(timezone.utc)
                    await repo.update(sandbox.tenant_id, sandbox)
                    report["expired_sandboxes_terminated"] += 1
                except Exception as ex:
                    logger.error(f"Error terminating expired sandbox {sandbox.id}: {ex}")

        # 3. Detect and purge orphaned Kubernetes namespaces
        active_k8s_namespaces = self.k8s.list_sandbox_namespaces()
        known_active_namespaces = {
            s.k8s_namespace
            for s in all_sandboxes
            if s.status in [SandboxLifecycleState.PENDING, SandboxLifecycleState.PROVISIONING, SandboxLifecycleState.READY]
        }

        for ns in active_k8s_namespaces:
            if ns not in known_active_namespaces:
                try:
                    validate_sandbox_namespace(ns)
                    logger.warning(f"Detected orphaned sandbox namespace in Kubernetes: '{ns}'. Purging.")
                    self.k8s.delete_namespace(ns)
                    report["orphaned_namespaces_purged"] += 1
                except Exception as ex:
                    logger.error(f"Safety guardrail or API error preventing orphan purge of '{ns}': {ex}")

        return report
