"""P3 Identity, Tenant, Project, Security, and Complete E2E Demo Workflow tests."""

import asyncio
import datetime as dt
import os
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from backend.app.core.config import settings
from backend.app.core.database import db_manager
from backend.app.core.security import create_access_token, hash_password
from backend.app.db.models.audit import AuditLogModel
from backend.app.db.models.experiment import ExperimentModel, ExperimentRunModel
from backend.app.db.models.project import ProjectModel
from backend.app.db.models.proxy import ToxiproxyProxyModel
from backend.app.db.models.tenant import Tenant, TenantMembership, User
from backend.app.domains.auth.service import AuthService, RegisterRequest
from backend.app.main import app
from backend.app.repositories.base import DuplicateEntityException
from backend.app.repositories.tenant_repository import InMemoryTenantRepository

LIVE_DATABASE_URL = os.getenv(
    "LIVE_TEST_DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@127.0.0.1:5433/chaosengine",
)
LIVE_TOXIPROXY_URL = os.getenv("LIVE_TEST_TOXIPROXY_URL", "http://127.0.0.1:8474")


def test_auth_register_login_refresh_me_and_security_controls(client: TestClient):
    # 1. Missing auth -> 401
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/tenants").status_code == 401
    assert client.get("/api/v1/projects").status_code == 401

    # 2. Successful registration (password hash must never be exposed)
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@acme.io",
            "password": "StrongPassword123!",
            "full_name": "Alice SRE",
            "tenant_name": "Acme Chaos",
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    reg = reg_resp.json()
    assert reg["email"] == "alice@acme.io"
    assert reg["role"] == "TenantOwner"
    assert "hashed_password" not in reg
    assert "StrongPassword123!" not in str(reg)

    # 3. Duplicate registration -> 409; Weak password & invalid email -> 422
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "email": "weak@acme.io",
                "password": "short",
                "full_name": "Weak",
                "tenant_name": "Weak Org",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/auth/register",
            json={
                "email": "not-an-email",
                "password": "StrongPassword123!",
                "full_name": "Bad Email",
                "tenant_name": "Bad Org",
            },
        ).status_code
        == 422
    )

    dup_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@acme.io",
            "password": "StrongPassword123!",
            "full_name": "Alice Duplicate",
            "tenant_name": "Acme Dup",
        },
    )
    assert dup_resp.status_code == 409

    # 4. Incorrect password -> 401; SQLi attempt -> 401/422
    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"username": "alice@acme.io", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401

    sqli = client.post(
        "/api/v1/auth/login",
        json={"username": "alice@acme.io' OR '1'='1", "password": "x"},
    )
    assert sqli.status_code == 401

    # 5. Successful login
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"username": "alice@acme.io", "password": "StrongPassword123!"},
    )
    assert login_resp.status_code == 200, login_resp.text
    login_data = login_resp.json()
    access_token = login_data["access_token"]
    refresh_token = login_data["refresh_token"]
    assert login_data["user"]["email"] == "alice@acme.io"

    # 6. Refresh token cannot be used as access token -> 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {refresh_token}"},
        ).status_code
        == 401
    )

    # 7. Valid refresh issues new access token
    ref_resp = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": refresh_token},
    )
    assert ref_resp.status_code == 200
    assert ref_resp.json()["access_token"]

    # 8. Invalid signature & expired JWT -> 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer invalid.jwt.signature"},
        ).status_code
        == 401
    )
    expired = create_access_token(
        user_id=reg["user_id"],
        tenant_id=reg["tenant_id"],
        role="TenantOwner",
        email="alice@acme.io",
        expires_delta=dt.timedelta(minutes=-5),
    )
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {expired}"},
        ).status_code
        == 401
    )

    # 9. /auth/me succeeds with valid access token
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@acme.io"


def test_concurrent_duplicate_registration_is_deterministic():
    async def _run():
        repo = InMemoryTenantRepository()
        svc = AuthService(tenant_repo=repo)
        req = RegisterRequest(
            email="race@acme.io",
            password="StrongPassword123!",
            full_name="Race User",
            tenant_name="Race Org",
        )
        res = await asyncio.gather(svc.register(req), svc.register(req), return_exceptions=True)
        ok = [r for r in res if not isinstance(r, Exception)]
        dups = [r for r in res if isinstance(r, DuplicateEntityException)]
        assert len(ok) == 1
        assert len(dups) == 1

    asyncio.run(_run())


def test_registration_atomic_rollback_on_tenant_and_membership_failure():
    """Database transaction must roll back User and Tenant if tenant or membership creation fails."""
    import tempfile
    from sqlalchemy import select
    from backend.app.db.base import Base
    from backend.app.repositories.providers import get_identity_repository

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

    try:
        with TestClient(app) as tc:
            # 1. Fail during create_tenant -> User must be rolled back
            orig_create_tenant = None

            async def fail_tenant_override(repo=None):
                async with db_manager.session_factory() as session:
                    from backend.app.repositories.tenant_repository import PostgresTenantRepository

                    r = PostgresTenantRepository(session)

                    async def _boom(*_a, **_kw):
                        raise RuntimeError("Simulated tenant creation failure")

                    r.create_tenant = _boom  # type: ignore[method-assign]
                    try:
                        yield r
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
                    finally:
                        await session.close()

            app.dependency_overrides[get_identity_repository] = fail_tenant_override
            try:
                with pytest.raises(RuntimeError, match="Simulated tenant creation failure"):
                    tc.post(
                        "/api/v1/auth/register",
                        json={
                            "email": "rollback-tenant@acme.io",
                            "password": "StrongPassword123!",
                            "full_name": "Rollback Tenant",
                            "tenant_name": "Rollback Org",
                        },
                    )
            finally:
                app.dependency_overrides.pop(get_identity_repository, None)

            # 2. Fail during add_membership -> both User and Tenant must be rolled back
            async def fail_membership_override():
                async with db_manager.session_factory() as session:
                    from backend.app.repositories.tenant_repository import PostgresTenantRepository

                    r = PostgresTenantRepository(session)

                    async def _boom(*_a, **_kw):
                        raise RuntimeError("Simulated membership creation failure")

                    r.add_membership = _boom  # type: ignore[method-assign]
                    try:
                        yield r
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
                    finally:
                        await session.close()

            app.dependency_overrides[get_identity_repository] = fail_membership_override
            try:
                with pytest.raises(RuntimeError, match="Simulated membership creation failure"):
                    tc.post(
                        "/api/v1/auth/register",
                        json={
                            "email": "rollback-member@acme.io",
                            "password": "StrongPassword123!",
                            "full_name": "Rollback Member",
                            "tenant_name": "Rollback Org 2",
                        },
                    )
            finally:
                app.dependency_overrides.pop(get_identity_repository, None)

        async def _verify_no_orphans():
            await db_manager.initialize(custom_url=db_url)
            try:
                async with db_manager.session_factory() as session:
                    users = (await session.execute(select(User))).scalars().all()
                    tenants = (await session.execute(select(Tenant))).scalars().all()
                    memberships = (await session.execute(select(TenantMembership))).scalars().all()
                    assert users == []
                    assert tenants == []
                    assert memberships == []
            finally:
                await db_manager.dispose()

        asyncio.run(_verify_no_orphans())
    finally:
        settings.APP_ENV = orig_env
        settings.PERSISTENCE_BACKEND = orig_backend
        settings.DATABASE_URL = orig_url
        if os.path.exists(db_path):
            os.remove(db_path)


def test_tenant_and_project_isolation_rbac_and_soft_delete(client: TestClient):
    # Register User A (Tenant A) and User B (Tenant B)
    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "email": "usera@tenanta.io",
            "password": "StrongPassword123!",
            "full_name": "User A",
            "tenant_name": "Tenant A",
        },
    ).json()
    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "email": "userb@tenantb.io",
            "password": "StrongPassword123!",
            "full_name": "User B",
            "tenant_name": "Tenant B",
        },
    ).json()

    tok_a = reg_a["access_token"]
    tok_b = reg_b["access_token"]
    tid_a = reg_a["tenant_id"]
    tid_b = reg_b["tenant_id"]

    # User A lists only Tenant A
    list_a = client.get("/api/v1/tenants", headers={"Authorization": f"Bearer {tok_a}"})
    assert list_a.status_code == 200
    assert [t["id"] for t in list_a.json()["items"]] == [tid_a]

    # User B cannot read or update Tenant A -> 403
    assert (
        client.get(
            f"/api/v1/tenants/{tid_a}",
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/tenants/{tid_a}",
            headers={"Authorization": f"Bearer {tok_b}"},
            json={"name": "Hijacked"},
        ).status_code
        == 403
    )

    # User A creates a project in Tenant A
    proj_resp = client.post(
        "/api/v1/projects",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"name": "Checkout Service", "slug": "checkout-svc", "description": "Core payments"},
    )
    assert proj_resp.status_code == 201, proj_resp.text
    proj_id = proj_resp.json()["id"]

    # Cross-tenant project access by User B -> 404
    assert (
        client.get(
            f"/api/v1/projects/{proj_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/projects/{proj_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
            json={"name": "Hacked"},
        ).status_code
        == 404
    )
    assert (
        client.delete(
            f"/api/v1/projects/{proj_id}",
            headers={"Authorization": f"Bearer {tok_b}"},
        ).status_code
        == 404
    )

    # User A updates & soft-deletes project
    upd = client.patch(
        f"/api/v1/projects/{proj_id}",
        headers={"Authorization": f"Bearer {tok_a}"},
        json={"name": "Checkout Service v2"},
    )
    assert upd.status_code == 200
    assert upd.json()["name"] == "Checkout Service v2"

    del_resp = client.delete(
        f"/api/v1/projects/{proj_id}",
        headers={"Authorization": f"Bearer {tok_a}"},
    )
    assert del_resp.status_code == 200
    assert del_resp.json()["is_active"] is False

    # Soft-deleted project no longer appears in active list
    list_proj = client.get("/api/v1/projects", headers={"Authorization": f"Bearer {tok_a}"})
    assert list_proj.status_code == 200
    assert list_proj.json()["total"] == 0

    # Privilege escalation check: Viewer token cannot create project -> 403
    viewer_tok = create_access_token(
        user_id=str(uuid4()),
        tenant_id=tid_b,
        role="Viewer",
        email="viewer@tenantb.io",
    )
    assert (
        client.post(
            "/api/v1/projects",
            headers={"Authorization": f"Bearer {viewer_tok}"},
            json={"name": "Blocked"},
        ).status_code
        == 403
    )


def test_complete_e2e_workflow_postgres_toxiproxy_and_ai_postmortem():
    """Live E2E: Register -> Login -> Tenant -> Project -> Proxy -> Latency Experiment -> AI Postmortem."""
    try:
        r = httpx.get(f"{LIVE_TOXIPROXY_URL}/version", timeout=1.5)
        r.raise_for_status()
    except Exception as exc:
        pytest.skip(f"Live Toxiproxy not reachable at {LIVE_TOXIPROXY_URL}: {exc}")

    orig_backend = settings.PERSISTENCE_BACKEND
    orig_url = settings.DATABASE_URL
    orig_env = settings.APP_ENV
    orig_tp = settings.TOXIPROXY_BASE_URL
    orig_llm = settings.LLM_PROVIDER

    settings.APP_ENV = "development"
    settings.PERSISTENCE_BACKEND = "database"
    settings.DATABASE_URL = LIVE_DATABASE_URL
    settings.TOXIPROXY_BASE_URL = LIVE_TOXIPROXY_URL
    settings.LLM_PROVIDER = "mock"

    email = f"demo-{uuid4().hex[:6]}@chaos.dev"
    created_tenant_ids = []
    created_user_id = None
    created_tp_names = []

    async def _cleanup():
        for tp_name in created_tp_names:
            try:
                httpx.delete(f"{LIVE_TOXIPROXY_URL}/proxies/{tp_name}", timeout=2.0)
            except Exception:
                pass
        if not created_tenant_ids and not created_user_id:
            return
        await db_manager.initialize(custom_url=LIVE_DATABASE_URL)
        try:
            async with db_manager.session_factory() as session:
                if created_tenant_ids:
                    await session.execute(
                        delete(AuditLogModel).where(AuditLogModel.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(ExperimentRunModel).where(ExperimentRunModel.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(ExperimentModel).where(ExperimentModel.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(ToxiproxyProxyModel).where(ToxiproxyProxyModel.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(ProjectModel).where(ProjectModel.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(TenantMembership).where(TenantMembership.tenant_id.in_(created_tenant_ids))
                    )
                    await session.execute(
                        delete(Tenant).where(Tenant.id.in_(created_tenant_ids))
                    )
                if created_user_id:
                    await session.execute(delete(User).where(User.id == created_user_id))
                await session.commit()
        finally:
            await db_manager.dispose()

    try:
        asyncio.run(db_manager.dispose())
        with TestClient(app) as tc:
            # 1. Register
            reg = tc.post(
                "/api/v1/auth/register",
                json={
                    "email": email,
                    "password": "DemoPassword123!",
                    "full_name": "Demo SRE",
                    "tenant_name": "Demo Corp",
                },
            )
            assert reg.status_code == 201, reg.text
            reg_data = reg.json()
            created_user_id = reg_data["user_id"]
            created_tenant_ids.append(reg_data["tenant_id"])

            # 2. Login
            login = tc.post(
                "/api/v1/auth/login",
                json={"username": email, "password": "DemoPassword123!"},
            )
            assert login.status_code == 200, login.text
            token = login.json()["access_token"]
            headers = {"Authorization": f"Bearer {token}"}

            # 3. Verify /auth/me & /tenants
            assert tc.get("/api/v1/auth/me", headers=headers).status_code == 200
            tenants_resp = tc.get("/api/v1/tenants", headers=headers)
            assert tenants_resp.status_code == 200
            assert tenants_resp.json()["total"] == 1

            # 4. Create Project
            proj = tc.post(
                "/api/v1/projects",
                headers=headers,
                json={"name": "Payment Gateway", "slug": f"pay-{uuid4().hex[:6]}"},
            )
            assert proj.status_code == 201, proj.text
            project_id = proj.json()["id"]

            # 5. Create Proxy
            proxy = tc.post(
                "/api/v1/proxies",
                headers=headers,
                json={
                    "name": "demo-pay-proxy",
                    "listen_host": "0.0.0.0",
                    "listen_port": 20017,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert proxy.status_code == 201, proxy.text
            proxy_id = proxy.json()["id"]
            created_tp_names.append(proxy.json()["toxiproxy_name"])

            # 6. Create & Run real 150ms Latency Experiment
            exp = tc.post(
                "/api/v1/experiments",
                headers=headers,
                json={
                    "project_id": project_id,
                    "name": "Demo 150ms Latency",
                    "fault_type": "latency",
                    "configuration": {
                        "proxy_id": proxy_id,
                        "latency_ms": 150,
                        "jitter_ms": 10,
                        "probe_path": "/api/ping",
                        "probe_count": 3,
                    },
                },
            )
            assert exp.status_code == 201, exp.text
            exp_id = exp.json()["id"]

            run = tc.post(f"/api/v1/experiments/{exp_id}/run", headers=headers, json={})
            assert run.status_code == 202, run.text
            run_data = run.json()
            run_id = run_data["id"]
            assert run_data["telemetry_snapshot"]["success_count"] == 3
            assert run_data["telemetry_snapshot"]["p50_ms"] >= 140.0

            # 7. Generate Evidence-Grounded AI Postmortem
            pm = tc.post(
                f"/api/v1/experiments/{exp_id}/runs/{run_id}/postmortem",
                headers=headers,
            )
            assert pm.status_code == 200, pm.text
            pm_data = pm.json()
            assert pm_data["explanation"]["executive_summary"]
            assert pm_data["explanation"]["hallucination_detected"] is False
    finally:
        try:
            asyncio.run(_cleanup())
        finally:
            settings.APP_ENV = orig_env
            settings.PERSISTENCE_BACKEND = orig_backend
            settings.DATABASE_URL = orig_url
            settings.TOXIPROXY_BASE_URL = orig_tp
            settings.LLM_PROVIDER = orig_llm
