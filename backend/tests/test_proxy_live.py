"""Live integration tests for M1B-C against real PostgreSQL 16 and real Toxiproxy 2.9.0."""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.core.security import create_access_token
from backend.app.db.models.audit import AuditLogModel
from backend.app.db.models.proxy import ToxiproxyProxyModel
from backend.app.db.models.sandbox import SandboxModel
from backend.app.db.models.tenant import Tenant, TenantMembership, User
from backend.app.main import app


LIVE_DATABASE_URL = os.getenv(
    "LIVE_TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine",
)
LIVE_TOXIPROXY_URL = os.getenv("LIVE_TEST_TOXIPROXY_URL", "http://127.0.0.1:8474")


def _require_live_services() -> None:
    try:
        resp = httpx.get(f"{LIVE_TOXIPROXY_URL}/version", timeout=2.0)
        resp.raise_for_status()
    except Exception as exc:
        pytest.skip(f"Live Toxiproxy not reachable at {LIVE_TOXIPROXY_URL}: {exc}")


def test_live_postgres_and_toxiproxy_full_lifecycle():
    """End-to-end verification against real PostgreSQL 16 and real Toxiproxy 2.9.0."""
    _require_live_services()

    orig_backend = settings.PERSISTENCE_BACKEND
    orig_url = settings.DATABASE_URL
    orig_env = settings.APP_ENV
    orig_tp_url = settings.TOXIPROXY_BASE_URL

    settings.APP_ENV = "development"
    settings.PERSISTENCE_BACKEND = "database"
    settings.DATABASE_URL = LIVE_DATABASE_URL
    settings.TOXIPROXY_BASE_URL = LIVE_TOXIPROXY_URL

    tenant_a_id = uuid4()
    tenant_b_id = uuid4()
    user_a_id = uuid4()
    user_b_id = uuid4()
    project_id = uuid4()
    created_toxiproxy_names = []

    async def _setup():
        await db_manager.dispose()
        await db_manager.initialize(custom_url=LIVE_DATABASE_URL)
        async with db_manager.session_factory() as session:
            t_a = Tenant(
                id=tenant_a_id,
                slug=f"live-a-{tenant_a_id.hex[:6]}",
                name="Live Tenant A",
                tier="enterprise",
                is_active=True,
            )
            t_b = Tenant(
                id=tenant_b_id,
                slug=f"live-b-{tenant_b_id.hex[:6]}",
                name="Live Tenant B",
                tier="enterprise",
                is_active=True,
            )
            u_a = User(
                id=user_a_id,
                email=f"live-a-{user_a_id.hex[:6]}@example.com",
                full_name="Live User A",
                is_active=True,
            )
            u_b = User(
                id=user_b_id,
                email=f"live-b-{user_b_id.hex[:6]}@example.com",
                full_name="Live User B",
                is_active=True,
            )
            session.add_all([t_a, t_b, u_a, u_b])
            await session.flush()
            session.add_all(
                [
                    TenantMembership(
                        tenant_id=tenant_a_id,
                        user_id=user_a_id,
                        role="TenantOwner",
                        status="active",
                    ),
                    TenantMembership(
                        tenant_id=tenant_b_id,
                        user_id=user_b_id,
                        role="TenantOwner",
                        status="active",
                    ),
                ]
            )
            await session.commit()
        await db_manager.dispose()

    async def _teardown():
        for tp_name in created_toxiproxy_names:
            try:
                httpx.delete(f"{LIVE_TOXIPROXY_URL}/proxies/{tp_name}", timeout=2.0)
            except Exception:
                pass
        try:
            await db_manager.initialize(custom_url=LIVE_DATABASE_URL)
            async with db_manager.session_factory() as session:
                await session.execute(
                    delete(AuditLogModel).where(AuditLogModel.tenant_id.in_([tenant_a_id, tenant_b_id]))
                )
                await session.execute(
                    delete(ToxiproxyProxyModel).where(
                        ToxiproxyProxyModel.tenant_id.in_([tenant_a_id, tenant_b_id])
                    )
                )
                await session.execute(
                    delete(SandboxModel).where(SandboxModel.tenant_id.in_([tenant_a_id, tenant_b_id]))
                )
                await session.execute(
                    delete(TenantMembership).where(
                        TenantMembership.tenant_id.in_([tenant_a_id, tenant_b_id])
                    )
                )
                await session.execute(
                    delete(Tenant).where(Tenant.id.in_([tenant_a_id, tenant_b_id]))
                )
                await session.execute(
                    delete(User).where(User.id.in_([user_a_id, user_b_id]))
                )
                await session.commit()
        finally:
            await db_manager.dispose()

    asyncio.run(_setup())

    try:
        token_a = create_access_token(
            user_id=str(user_a_id),
            tenant_id=str(tenant_a_id),
            role="TenantOwner",
            email="live-a@example.com",
        )
        token_b = create_access_token(
            user_id=str(user_b_id),
            tenant_id=str(tenant_b_id),
            role="TenantOwner",
            email="live-b@example.com",
        )

        with TestClient(app) as client:
            # 1. Tenant A creates a proxy
            create_resp = client.post(
                "/api/v1/proxies",
                headers={
                    "Authorization": f"Bearer {token_a}",
                    "Idempotency-Key": f"live-idem-{uuid4().hex[:8]}",
                },
                json={
                    "name": "live-orders-proxy",
                    "listen_host": "0.0.0.0",
                    "listen_port": 20015,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                    "metadata": {"purpose": "m1b-c-live-acceptance"},
                },
            )
            assert create_resp.status_code == 201, create_resp.text
            proxy_data = create_resp.json()
            proxy_id = proxy_data["id"]
            tp_name = proxy_data["toxiproxy_name"]
            created_toxiproxy_names.append(tp_name)
            assert proxy_data["status"] == "ACTIVE"
            assert proxy_data["tenant_id"] == str(tenant_a_id)

            # 2. Proxy exists in live Toxiproxy
            tp_get = httpx.get(f"{LIVE_TOXIPROXY_URL}/proxies/{tp_name}", timeout=2.0)
            assert tp_get.status_code == 200
            assert tp_get.json()["name"] == tp_name

            # 3. Ownership record exists in PostgreSQL
            async def _verify_pg_active():
                eng = create_async_engine(LIVE_DATABASE_URL)
                sf = async_sessionmaker(bind=eng, class_=AsyncSession, expire_on_commit=False)
                try:
                    async with sf() as session:
                        row = (
                            await session.execute(
                                select(ToxiproxyProxyModel).where(ToxiproxyProxyModel.id == proxy_id)
                            )
                        ).scalar_one_or_none()
                        assert row is not None
                        assert str(row.tenant_id) == str(tenant_a_id)
                        assert row.status == "ACTIVE"
                        assert row.toxiproxy_name == tp_name
                finally:
                    await eng.dispose()

            asyncio.run(_verify_pg_active())

            # 4. Tenant B cannot access, modify, or delete it
            assert (
                client.get(
                    f"/api/v1/proxies/{proxy_id}",
                    headers={"Authorization": f"Bearer {token_b}"},
                ).status_code
                == 404
            )
            assert (
                client.delete(
                    f"/api/v1/proxies/{proxy_id}",
                    headers={"Authorization": f"Bearer {token_b}"},
                ).status_code
                == 404
            )
            list_b = client.get("/api/v1/proxies", headers={"Authorization": f"Bearer {token_b}"})
            assert list_b.status_code == 200
            assert list_b.json()["total"] == 0

            # Attach and remove a real toxic
            toxic_add = client.post(
                f"/api/v1/proxies/{proxy_id}/toxics",
                headers={"Authorization": f"Bearer {token_a}"},
                json={
                    "name": "live-latency",
                    "type": "latency",
                    "stream": "downstream",
                    "toxicity": 1.0,
                    "attributes": {"latency": 50, "jitter": 5},
                },
            )
            assert toxic_add.status_code == 201, toxic_add.text
            toxic_del = client.delete(
                f"/api/v1/proxies/{proxy_id}/toxics/live-latency",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert toxic_del.status_code == 204

            # 5. Tenant A deletes the proxy
            del_resp = client.delete(
                f"/api/v1/proxies/{proxy_id}",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert del_resp.status_code == 200
            assert del_resp.json()["status"] == "DELETED"

            # 6. Toxiproxy proxy is gone
            tp_after_del = httpx.get(f"{LIVE_TOXIPROXY_URL}/proxies/{tp_name}", timeout=2.0)
            assert tp_after_del.status_code == 404

            # 7. Ownership record has terminal DELETED state in PostgreSQL
            async def _verify_pg_deleted():
                eng = create_async_engine(LIVE_DATABASE_URL)
                sf = async_sessionmaker(bind=eng, class_=AsyncSession, expire_on_commit=False)
                try:
                    async with sf() as session:
                        row = (
                            await session.execute(
                                select(ToxiproxyProxyModel).where(ToxiproxyProxyModel.id == proxy_id)
                            )
                        ).scalar_one_or_none()
                        assert row is not None
                        assert row.status == "DELETED"
                        assert row.deleted_at is not None
                finally:
                    await eng.dispose()

            asyncio.run(_verify_pg_deleted())

            # 8. Repeated deletion is idempotent and does not corrupt state
            del_again = client.delete(
                f"/api/v1/proxies/{proxy_id}",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert del_again.status_code == 200
            assert del_again.json()["status"] == "DELETED"

            # 9. Sandbox termination triggers cleanup of sandbox-linked proxy
            sb_resp = client.post(
                "/api/v1/sandboxes",
                headers={"Authorization": f"Bearer {token_a}"},
                json={"name": "live-sb-cleanup", "project_id": str(project_id)},
            )
            assert sb_resp.status_code == 202, sb_resp.text
            sandbox_id = sb_resp.json()["id"]

            sb_proxy_resp = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {token_a}"},
                json={
                    "name": "sb-bound-proxy",
                    "listen_host": "0.0.0.0",
                    "listen_port": 20016,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                    "sandbox_id": sandbox_id,
                },
            )
            assert sb_proxy_resp.status_code == 201, sb_proxy_resp.text
            sb_proxy_id = sb_proxy_resp.json()["id"]
            sb_tp_name = sb_proxy_resp.json()["toxiproxy_name"]
            created_toxiproxy_names.append(sb_tp_name)

            assert httpx.get(f"{LIVE_TOXIPROXY_URL}/proxies/{sb_tp_name}", timeout=2.0).status_code == 200

            term_resp = client.delete(
                f"/api/v1/sandboxes/{sandbox_id}",
                headers={"Authorization": f"Bearer {token_a}"},
            )
            assert term_resp.status_code == 202, term_resp.text

            # Proxy is gone from Toxiproxy and marked DELETED in PostgreSQL
            assert httpx.get(f"{LIVE_TOXIPROXY_URL}/proxies/{sb_tp_name}", timeout=2.0).status_code == 404

            async def _verify_sb_cleanup_and_audits():
                eng = create_async_engine(LIVE_DATABASE_URL)
                sf = async_sessionmaker(bind=eng, class_=AsyncSession, expire_on_commit=False)
                try:
                    async with sf() as session:
                        row = (
                            await session.execute(
                                select(ToxiproxyProxyModel).where(ToxiproxyProxyModel.id == sb_proxy_id)
                            )
                        ).scalar_one_or_none()
                        assert row is not None
                        assert row.status == "DELETED"

                        audits = (
                            await session.execute(
                                select(AuditLogModel.action).where(
                                    AuditLogModel.tenant_id == tenant_a_id
                                )
                            )
                        ).scalars().all()
                        assert "PROXY_CREATED" in audits
                        assert "PROXY_DELETED" in audits
                        assert "PROXY_SANDBOX_CLEANUP" in audits
                finally:
                    await eng.dispose()

            asyncio.run(_verify_sb_cleanup_and_audits())
    finally:
        try:
            asyncio.run(_teardown())
        finally:
            settings.APP_ENV = orig_env
            settings.PERSISTENCE_BACKEND = orig_backend
            settings.DATABASE_URL = orig_url
            settings.TOXIPROXY_BASE_URL = orig_tp_url
