"""M1A-R5 End-to-End HTTP Persistence Integration Tests.

Tests the complete HTTP -> Auth -> Tenant Membership -> DB Session -> Repository -> Service -> DB flow,
including simulated FastAPI restarts, persistent idempotency, topology versioning, audit logs,
cross-tenant HTTP isolation, and reconciler database session lifecycle.
"""

import asyncio
import os
import tempfile
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.core.security import create_access_token
from backend.app.db.base import Base
from backend.app.db.models.audit import AuditLogModel
from backend.app.db.models.sandbox import SandboxModel
from backend.app.db.models.tenant import Tenant, TenantMembership, User
from backend.app.domains.sandbox.reconciler import SandboxReconciler
from backend.app.domains.sandbox.service import (
    _AUDIT_LOGS,
    _IDEMPOTENCY_CACHE,
    _SANDBOX_DB,
)
from backend.app.domains.topology.service import _TOPOLOGY_DB, _TOPOLOGY_VERSIONS
from backend.app.main import app


@pytest.fixture
def file_db_env():
    """Configures db_manager against a temporary on-disk SQLite database to test real restart persistence."""
    with tempfile.NamedTemporaryFile(suffix=".db", delete=False) as tmp:
        db_path = tmp.name

    db_url = f"sqlite+aiosqlite:///{db_path}"
    orig_backend = settings.PERSISTENCE_BACKEND
    orig_url = settings.DATABASE_URL
    orig_env = settings.APP_ENV

    settings.APP_ENV = "development"
    settings.PERSISTENCE_BACKEND = "database"
    settings.DATABASE_URL = db_url

    async def _init():
        await db_manager.dispose()
        await db_manager.initialize(custom_url=db_url)
        async with db_manager.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        await db_manager.dispose()

    asyncio.run(_init())

    yield db_url

    async def _cleanup():
        await db_manager.dispose()

    asyncio.run(_cleanup())
    settings.APP_ENV = orig_env
    settings.PERSISTENCE_BACKEND = orig_backend
    settings.DATABASE_URL = orig_url

    if os.path.exists(db_path):
        os.remove(db_path)


def _seed_tenant(slug: str, name: str, email: str, role: str = "TenantOwner"):
    async def _seed():
        await db_manager.initialize()
        async with db_manager.session_factory() as session:
            tenant = Tenant(id=uuid4(), slug=slug, name=name, tier="enterprise", is_active=True)
            user = User(id=uuid4(), email=email, full_name=name, is_active=True)
            session.add(tenant)
            session.add(user)
            await session.flush()
            membership = TenantMembership(
                id=uuid4(), tenant_id=tenant.id, user_id=user.id, role=role, status="active"
            )
            session.add(membership)
            await session.commit()
            result = (tenant, user)
        await db_manager.dispose()
        return result

    return asyncio.run(_seed())


def test_http_e2e_persistence_restart_idempotency_audit_and_isolation(file_db_env, mock_k8s):
    """Full end-to-end HTTP lifecycle with simulated FastAPI restart and zero in-memory globals."""
    from backend.app.api.v1.sandboxes import set_sandbox_service
    from backend.app.domains.sandbox.service import SandboxService

    set_sandbox_service(SandboxService(k8s_client=mock_k8s))

    tenant_a, user_a = _seed_tenant("acme-e2e", "Acme E2E", "owner@acme-e2e.com", role="TenantOwner")
    tenant_b, user_b = _seed_tenant("beta-e2e", "Beta E2E", "owner@beta-e2e.com", role="TenantOwner")

    token_a = create_access_token(
        user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="TenantOwner", email=user_a.email
    )
    token_b = create_access_token(
        user_id=str(user_b.id), tenant_id=str(tenant_b.id), role="TenantOwner", email=user_b.email
    )

    project_id = str(uuid4())

    with TestClient(app) as client:
        # 1. Create Sandbox via HTTP with Idempotency-Key
        sb_payload = {"name": "E2E Persistent Sandbox", "project_id": project_id}
        sb_resp_1 = client.post(
            "/api/v1/sandboxes",
            headers={"Authorization": f"Bearer {token_a}", "Idempotency-Key": "e2e-sb-key-001"},
            json=sb_payload,
        )
        assert sb_resp_1.status_code == 202
        sb_id = sb_resp_1.json()["id"]

        # 2. Repeat Sandbox creation with SAME Idempotency-Key & SAME payload -> returns same ID
        sb_resp_2 = client.post(
            "/api/v1/sandboxes",
            headers={"Authorization": f"Bearer {token_a}", "Idempotency-Key": "e2e-sb-key-001"},
            json=sb_payload,
        )
        assert sb_resp_2.status_code == 202
        assert sb_resp_2.json()["id"] == sb_id

        # 3. Repeat Sandbox creation with SAME Idempotency-Key & DIFFERENT payload -> 409 Conflict
        sb_resp_conflict = client.post(
            "/api/v1/sandboxes",
            headers={"Authorization": f"Bearer {token_a}", "Idempotency-Key": "e2e-sb-key-001"},
            json={"name": "Mutated Payload", "project_id": project_id},
        )
        assert sb_resp_conflict.status_code == 409

        # 4. Create Topology via HTTP (v1)
        top_resp = client.post(
            "/api/v1/topologies",
            headers={"Authorization": f"Bearer {token_a}"},
            json={
                "name": "E2E Checkout Topology",
                "project_id": project_id,
                "nodes": [
                    {"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}
                ],
                "edges": [],
            },
        )
        assert top_resp.status_code == 201
        top_id = top_resp.json()["id"]
        assert top_resp.json()["version"] == 1

        # 5. Update Topology via HTTP (v2)
        upd_resp = client.put(
            f"/api/v1/topologies/{top_id}",
            headers={"Authorization": f"Bearer {token_a}"},
            json={
                "name": "E2E Checkout Topology v2",
                "expected_version": 1,
                "nodes": [
                    {"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081},
                    {"id": "ord", "name": "Orders", "node_type": "app_service", "image": "chaosengine/order-service:1.0.0", "container_port": 8081},
                ],
                "edges": [{"id": "e1", "source": "gw", "target": "ord", "protocol": "HTTP"}],
            },
        )
        assert upd_resp.status_code == 200
        assert upd_resp.json()["version"] == 2

    # 6. SIMULATE FASTAPI RESTART: Dispose DB engine, clear ALL in-memory globals, re-initialize DB
    asyncio.run(db_manager.dispose())
    _SANDBOX_DB.clear()
    _IDEMPOTENCY_CACHE.clear()
    _TOPOLOGY_DB.clear()
    _TOPOLOGY_VERSIONS.clear()
    _AUDIT_LOGS.clear()

    with TestClient(app) as client_after_restart:
        # 7. Retrieve Sandbox after restart
        get_sb = client_after_restart.get(
            f"/api/v1/sandboxes/{sb_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert get_sb.status_code == 200
        assert get_sb.json()["name"] == "E2E Persistent Sandbox"

        # 8. Retrieve Topology & Version History after restart
        get_top = client_after_restart.get(
            f"/api/v1/topologies/{top_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert get_top.status_code == 200
        assert get_top.json()["version"] == 2
        assert get_top.json()["name"] == "E2E Checkout Topology v2"

        get_vers = client_after_restart.get(
            f"/api/v1/topologies/{top_id}/versions",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert get_vers.status_code == 200
        versions = get_vers.json()
        assert len(versions) == 2
        assert [v["version"] for v in versions] == [2, 1]

        # 9. Tenant B CANNOT access Tenant A's records or spoof X-Tenant-ID
        assert client_after_restart.get(
            f"/api/v1/sandboxes/{sb_id}", headers={"Authorization": f"Bearer {token_b}"}
        ).status_code == 404
        assert client_after_restart.get(
            f"/api/v1/topologies/{top_id}", headers={"Authorization": f"Bearer {token_b}"}
        ).status_code == 404
        assert client_after_restart.get(
            f"/api/v1/topologies/{top_id}/versions", headers={"Authorization": f"Bearer {token_b}"}
        ).status_code == 404
        assert client_after_restart.get(
            f"/api/v1/sandboxes/{sb_id}",
            headers={"Authorization": f"Bearer {token_b}", "X-Tenant-ID": str(tenant_a.id)},
        ).status_code == 403

        # 10. Delete Sandbox via HTTP
        del_sb = client_after_restart.delete(
            f"/api/v1/sandboxes/{sb_id}",
            headers={"Authorization": f"Bearer {token_a}"},
        )
        assert del_sb.status_code == 202
        assert del_sb.json()["status"] == "TERMINATED"

    # 11. Verify Audit Logs persisted in database (re-open after TestClient lifespan shutdown)
    async def _check_audit_rows():
        await db_manager.initialize(custom_url=file_db_env)
        async with db_manager.session_factory() as session:
            rows = (
                await session.execute(
                    select(AuditLogModel).where(AuditLogModel.tenant_id == tenant_a.id)
                )
            ).scalars().all()
            actions = {r.action for r in rows}
            assert "SANDBOX_PROVISIONING_INITIATED" in actions
            assert "TOPOLOGY_CREATED" in actions
            assert "TOPOLOGY_UPDATED" in actions
            assert "SANDBOX_TERMINATED" in actions

    asyncio.run(_check_audit_rows())


def test_reconciler_persists_state_with_independent_db_session(file_db_env, mock_k8s):
    """Verifies SandboxReconciler uses its own AsyncSession and persists stuck/expired transitions."""
    tenant, _ = _seed_tenant("rec-e2e", "Reconciler E2E", "rec@e2e.com")
    stuck_id = uuid4()
    expired_id = uuid4()

    async def _seed_sandboxes():
        await db_manager.initialize()
        async with db_manager.session_factory() as session:
            now = datetime.now(timezone.utc)
            session.add(
                SandboxModel(
                    id=stuck_id,
                    tenant_id=tenant.id,
                    project_id=uuid4(),
                    name="Stuck Sandbox",
                    k8s_namespace="sandbox-rec-stuck01",
                    cluster_id="cluster-1",
                    status="PROVISIONING",
                    resource_profile={"cpu_request": "1", "cpu_limit": "2", "memory_request": "1Gi", "memory_limit": "2Gi", "max_pods": 10},
                    workloads=[],
                    is_isolated=False,
                    expires_at=now + timedelta(hours=2),
                    created_at=now - timedelta(minutes=20),
                    updated_at=now - timedelta(minutes=20),
                )
            )
            session.add(
                SandboxModel(
                    id=expired_id,
                    tenant_id=tenant.id,
                    project_id=uuid4(),
                    name="Expired Sandbox",
                    k8s_namespace="sandbox-rec-exp01",
                    cluster_id="cluster-1",
                    status="READY",
                    resource_profile={"cpu_request": "1", "cpu_limit": "2", "memory_request": "1Gi", "memory_limit": "2Gi", "max_pods": 10},
                    workloads=[],
                    is_isolated=True,
                    expires_at=now - timedelta(minutes=10),
                    created_at=now - timedelta(hours=5),
                    updated_at=now - timedelta(hours=5),
                )
            )
            await session.commit()

    asyncio.run(_seed_sandboxes())

    reconciler = SandboxReconciler(k8s_client=mock_k8s)
    report = asyncio.run(reconciler.run_reconciliation())
    assert report["stuck_sandboxes_recovered"] == 1
    assert report["expired_sandboxes_terminated"] == 1

    async def _verify_db_state():
        await db_manager.initialize()
        async with db_manager.session_factory() as session:
            stuck = (await session.execute(select(SandboxModel).where(SandboxModel.id == stuck_id))).scalar_one()
            expired = (await session.execute(select(SandboxModel).where(SandboxModel.id == expired_id))).scalar_one()
            assert stuck.status == "FAILED"
            assert expired.status == "TERMINATED"

    asyncio.run(_verify_db_state())
