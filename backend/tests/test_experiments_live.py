"""Live integration tests for M1B-D against PostgreSQL 16, Toxiproxy 2.9.0, and sample-target."""

import asyncio
import os
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.core.security import create_access_token
from backend.app.db.models.audit import AuditLogModel
from backend.app.db.models.experiment import ExperimentModel, ExperimentRunModel
from backend.app.db.models.proxy import ToxiproxyProxyModel
from backend.app.db.models.tenant import Tenant, TenantMembership, User
from backend.app.main import app


LIVE_DATABASE_URL = os.getenv(
    "LIVE_TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine",
)
LIVE_TOXIPROXY_URL = os.getenv("LIVE_TEST_TOXIPROXY_URL", "http://127.0.0.1:8474")


def _require_live_toxiproxy() -> None:
    try:
        resp = httpx.get(f"{LIVE_TOXIPROXY_URL}/version", timeout=2.0)
        resp.raise_for_status()
    except Exception as exc:
        pytest.skip(f"Live Toxiproxy not reachable at {LIVE_TOXIPROXY_URL}: {exc}")


def test_live_baseline_latency_and_connection_failure_experiments():
    """Runs real baseline, 200ms latency, and reset_peer connection-failure experiments end-to-end."""
    _require_live_toxiproxy()

    orig_backend = settings.PERSISTENCE_BACKEND
    orig_url = settings.DATABASE_URL
    orig_env = settings.APP_ENV
    orig_tp_url = settings.TOXIPROXY_BASE_URL

    settings.APP_ENV = "development"
    settings.PERSISTENCE_BACKEND = "database"
    settings.DATABASE_URL = LIVE_DATABASE_URL
    settings.TOXIPROXY_BASE_URL = LIVE_TOXIPROXY_URL

    tenant_id = uuid4()
    user_id = uuid4()
    project_id = uuid4()
    created_tp_names = []

    async def _setup():
        await db_manager.dispose()
        await db_manager.initialize(custom_url=LIVE_DATABASE_URL)
        async with db_manager.session_factory() as session:
            session.add(
                Tenant(
                    id=tenant_id,
                    slug=f"exp-live-{tenant_id.hex[:6]}",
                    name="Live Experiment Tenant",
                    tier="enterprise",
                    is_active=True,
                )
            )
            session.add(
                User(
                    id=user_id,
                    email=f"exp-live-{user_id.hex[:6]}@example.com",
                    full_name="Live Experiment User",
                    is_active=True,
                )
            )
            await session.flush()
            session.add(
                TenantMembership(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    role="TenantOwner",
                    status="active",
                )
            )
            await session.commit()
        await db_manager.dispose()

    async def _teardown():
        for tp_name in created_tp_names:
            try:
                httpx.delete(f"{LIVE_TOXIPROXY_URL}/proxies/{tp_name}", timeout=2.0)
            except Exception:
                pass
        try:
            await db_manager.initialize(custom_url=LIVE_DATABASE_URL)
            async with db_manager.session_factory() as session:
                await session.execute(
                    delete(AuditLogModel).where(AuditLogModel.tenant_id == tenant_id)
                )
                await session.execute(
                    delete(ExperimentRunModel).where(ExperimentRunModel.tenant_id == tenant_id)
                )
                await session.execute(
                    delete(ExperimentModel).where(ExperimentModel.tenant_id == tenant_id)
                )
                await session.execute(
                    delete(ToxiproxyProxyModel).where(ToxiproxyProxyModel.tenant_id == tenant_id)
                )
                await session.execute(
                    delete(TenantMembership).where(TenantMembership.tenant_id == tenant_id)
                )
                await session.execute(delete(Tenant).where(Tenant.id == tenant_id))
                await session.execute(delete(User).where(User.id == user_id))
                await session.commit()
        finally:
            await db_manager.dispose()

    asyncio.run(_setup())
    try:
        token = create_access_token(
            user_id=str(user_id),
            tenant_id=str(tenant_id),
            role="TenantOwner",
            email="exp-live@example.com",
        )

        with TestClient(app) as client:
            proxy_resp = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "name": "live-exp-proxy",
                    "listen_host": "0.0.0.0",
                    "listen_port": 20020,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert proxy_resp.status_code == 201, proxy_resp.text
            proxy_id = proxy_resp.json()["id"]
            created_tp_names.append(proxy_resp.json()["toxiproxy_name"])

            base_exp = client.post(
                "/api/v1/experiments",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "project_id": str(project_id),
                    "name": "Live Baseline",
                    "fault_type": "baseline",
                    "configuration": {
                        "proxy_id": proxy_id,
                        "probe_path": "/api/ping",
                        "probe_count": 3,
                    },
                },
            )
            assert base_exp.status_code == 201, base_exp.text
            base_run = client.post(
                f"/api/v1/experiments/{base_exp.json()['id']}/run",
                headers={"Authorization": f"Bearer {token}"},
                json={},
            )
            assert base_run.status_code == 202, base_run.text
            base_snap = base_run.json()["telemetry_snapshot"]
            assert base_snap["success_count"] == 3
            assert base_snap["failure_count"] == 0

            lat_exp = client.post(
                "/api/v1/experiments",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "project_id": str(project_id),
                    "name": "Live 200ms Latency",
                    "fault_type": "latency",
                    "configuration": {
                        "proxy_id": proxy_id,
                        "latency_ms": 200,
                        "jitter_ms": 10,
                        "probe_path": "/api/ping",
                        "probe_count": 3,
                    },
                },
            )
            assert lat_exp.status_code == 201, lat_exp.text
            lat_run = client.post(
                f"/api/v1/experiments/{lat_exp.json()['id']}/run",
                headers={"Authorization": f"Bearer {token}"},
                json={},
            )
            assert lat_run.status_code == 202, lat_run.text
            lat_snap = lat_run.json()["telemetry_snapshot"]
            assert lat_snap["success_count"] == 3
            assert lat_snap["p50_ms"] >= 180.0

            cf_exp = client.post(
                "/api/v1/experiments",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "project_id": str(project_id),
                    "name": "Live Connection Reset",
                    "fault_type": "connection_failure",
                    "configuration": {
                        "proxy_id": proxy_id,
                        "failure_mode": "reset_peer",
                        "timeout_ms": 0,
                        "probe_path": "/api/ping",
                        "probe_count": 3,
                    },
                },
            )
            assert cf_exp.status_code == 201, cf_exp.text
            cf_run = client.post(
                f"/api/v1/experiments/{cf_exp.json()['id']}/run",
                headers={"Authorization": f"Bearer {token}"},
                json={},
            )
            assert cf_run.status_code == 202, cf_run.text
            cf_snap = cf_run.json()["telemetry_snapshot"]
            assert cf_snap["failure_count"] == 3
            assert cf_snap["error_rate"] == 1.0
    finally:
        try:
            asyncio.run(_teardown())
        finally:
            settings.APP_ENV = orig_env
            settings.PERSISTENCE_BACKEND = orig_backend
            settings.DATABASE_URL = orig_url
            settings.TOXIPROXY_BASE_URL = orig_tp_url
