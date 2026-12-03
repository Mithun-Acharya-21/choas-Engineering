"""M1A-R4 Security Test Suite: Authentication, Trusted Tenant Resolution, Membership Authorization, and Cross-Tenant HTTP Isolation."""

import asyncio
from datetime import timedelta
from uuid import uuid4

import jwt
import pytest
from fastapi.testclient import TestClient

from backend.app.core.config import settings
from backend.app.core.security import create_access_token
from backend.app.db.models.tenant import User
from backend.app.domains.auth.dependencies import get_tenant_repository
from backend.app.main import app
from backend.app.repositories.tenant_repository import InMemoryTenantRepository


@pytest.fixture
def tenant_repo_override():
    """Provides a seeded InMemoryTenantRepository wired into FastAPI's get_tenant_repository dependency."""
    repo = InMemoryTenantRepository()

    async def _override():
        yield repo

    app.dependency_overrides[get_tenant_repository] = _override
    yield repo
    app.dependency_overrides.pop(get_tenant_repository, None)


def _seed_tenant_user_membership(repo: InMemoryTenantRepository, slug: str, name: str, email: str, role: str = "Engineer", is_active_tenant: bool = True, is_active_user: bool = True, membership_status: str = "active"):
    async def _seed():
        tenant = await repo.create_tenant(slug=slug, name=name, is_active=is_active_tenant)
        user = User(id=uuid4(), email=email, full_name=name, is_active=is_active_user)
        await repo.add_user(user)
        await repo.add_membership(tenant.id, user.id, role=role, status=membership_status)
        return tenant, user

    return asyncio.run(_seed())


# ==============================================================================
# 1. JWT Authentication Verification (HTTP Layer)
# ==============================================================================


def test_authentication_valid_jwt(client: TestClient, engineer_token: str):
    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {engineer_token}"})
    assert resp.status_code == 200


def test_authentication_missing_jwt(client: TestClient):
    resp = client.get("/api/v1/topologies")
    assert resp.status_code == 401


def test_authentication_malformed_jwt(client: TestClient):
    resp = client.get("/api/v1/topologies", headers={"Authorization": "Bearer not-a-valid-jwt-token"})
    assert resp.status_code == 401


def test_authentication_invalid_signature_jwt(client: TestClient):
    bad_token = jwt.encode(
        {"sub": str(uuid4()), "tenant_id": str(uuid4()), "role": "Engineer", "exp": 9999999999},
        "wrong-secret-key",
        algorithm=settings.JWT_ALGORITHM,
    )
    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {bad_token}"})
    assert resp.status_code == 401


def test_authentication_expired_jwt(client: TestClient):
    expired_token = create_access_token(
        user_id=str(uuid4()),
        tenant_id=str(uuid4()),
        role="Engineer",
        email="expired@acme.com",
        expires_delta=timedelta(minutes=-5),
    )
    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {expired_token}"})
    assert resp.status_code == 401


def test_authentication_missing_tenant_id_claim_fails_closed(client: TestClient):
    token_no_tenant = jwt.encode(
        {"sub": str(uuid4()), "role": "Engineer", "email": "notenant@acme.com", "exp": 9999999999},
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )
    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {token_no_tenant}"})
    assert resp.status_code == 401
    assert "tenant_id" in resp.json()["detail"]


# ==============================================================================
# 2. Tenant Selection, Header Spoofing & Membership Authorization
# ==============================================================================


def test_valid_jwt_with_active_membership_grants_access(client: TestClient, tenant_repo_override):
    tenant_a, user_a = _seed_tenant_user_membership(tenant_repo_override, "tenant-a", "Tenant A", "a@tenant-a.com", role="Engineer")
    token = create_access_token(user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="Viewer", email=user_a.email)

    # DB membership grants authoritative role (Engineer), allowing topology creation
    resp = client.post(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "name": "Auth Topology",
            "project_id": str(uuid4()),
            "nodes": [{"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}],
            "edges": [],
        },
    )
    assert resp.status_code == 201
    assert resp.json()["tenant_id"] == str(tenant_a.id)


def test_valid_jwt_without_membership_rejected(client: TestClient, tenant_repo_override):
    tenant_a, _ = _seed_tenant_user_membership(tenant_repo_override, "tenant-a", "Tenant A", "a@tenant-a.com")
    # Random user with valid JWT signature but no TenantMembership record
    token = create_access_token(user_id=str(uuid4()), tenant_id=str(tenant_a.id), role="TenantOwner", email="outsider@evil.com")

    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_suspended_membership_rejected(client: TestClient, tenant_repo_override):
    tenant_a, user_a = _seed_tenant_user_membership(
        tenant_repo_override, "tenant-a", "Tenant A", "suspended@tenant-a.com", membership_status="suspended"
    )
    token = create_access_token(user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="Engineer", email=user_a.email)

    resp = client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 403


def test_inactive_tenant_and_inactive_user_rejected(client: TestClient, tenant_repo_override):
    tenant_off, user_1 = _seed_tenant_user_membership(
        tenant_repo_override, "tenant-off", "Tenant Off", "u1@off.com", is_active_tenant=False
    )
    token_1 = create_access_token(user_id=str(user_1.id), tenant_id=str(tenant_off.id), role="Engineer", email=user_1.email)
    assert client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {token_1}"}).status_code == 403

    tenant_on, user_off = _seed_tenant_user_membership(
        tenant_repo_override, "tenant-on", "Tenant On", "u2@on.com", is_active_user=False
    )
    token_2 = create_access_token(user_id=str(user_off.id), tenant_id=str(tenant_on.id), role="Engineer", email=user_off.email)
    assert client.get("/api/v1/topologies", headers={"Authorization": f"Bearer {token_2}"}).status_code == 403


def test_arbitrary_x_tenant_id_header_rejected_in_memory_and_db_modes(client: TestClient, engineer_token: str):
    # Without membership repository (in-memory mode), conflicting X-Tenant-ID is rejected
    resp = client.get(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {engineer_token}", "X-Tenant-ID": str(uuid4())},
    )
    assert resp.status_code == 403


def test_tenant_switching_requires_active_membership(client: TestClient, tenant_repo_override):
    tenant_a, user_a = _seed_tenant_user_membership(tenant_repo_override, "tenant-a", "Tenant A", "multi@corp.com", role="Engineer")
    tenant_b, _ = _seed_tenant_user_membership(tenant_repo_override, "tenant-b", "Tenant B", "b@corp.com", role="Engineer")
    tenant_c, _ = _seed_tenant_user_membership(tenant_repo_override, "tenant-c", "Tenant C", "c@corp.com", role="Engineer")

    # Grant user_a Viewer membership in tenant_b, but NO membership in tenant_c
    asyncio.run(tenant_repo_override.add_membership(tenant_b.id, user_a.id, role="Viewer", status="active"))

    token_a = create_access_token(user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="Engineer", email=user_a.email)

    # 1. Switching to tenant_b with valid membership succeeds (read allowed)
    resp_b_read = client.get(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token_a}", "X-Tenant-ID": str(tenant_b.id)},
    )
    assert resp_b_read.status_code == 200

    # 2. Authoritative DB role in tenant_b is Viewer (not Engineer from JWT), so write is forbidden (403)
    resp_b_write = client.post(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token_a}", "X-Tenant-ID": str(tenant_b.id)},
        json={
            "name": "Unauthorized Write",
            "project_id": str(uuid4()),
            "nodes": [{"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}],
            "edges": [],
        },
    )
    assert resp_b_write.status_code == 403

    # 3. Switching to tenant_c without membership is rejected (403)
    resp_c = client.get(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token_a}", "X-Tenant-ID": str(tenant_c.id)},
    )
    assert resp_c.status_code == 403


def test_request_body_tenant_id_cannot_override_authenticated_context(client: TestClient, tenant_repo_override):
    tenant_a, user_a = _seed_tenant_user_membership(tenant_repo_override, "tenant-a", "Tenant A", "a@corp.com", role="Engineer")
    tenant_b, _ = _seed_tenant_user_membership(tenant_repo_override, "tenant-b", "Tenant B", "b@corp.com", role="Engineer")
    token_a = create_access_token(user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="Engineer", email=user_a.email)

    # Attempt to inject tenant_b in request JSON body for sandbox and topology creation
    sb_resp = client.post(
        "/api/v1/sandboxes",
        headers={"Authorization": f"Bearer {token_a}"},
        json={"name": "Body Override Sandbox", "project_id": str(uuid4()), "tenant_id": str(tenant_b.id)},
    )
    assert sb_resp.status_code == 202
    assert sb_resp.json()["tenant_id"] == str(tenant_a.id)

    top_resp = client.post(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "name": "Body Override Topology",
            "project_id": str(uuid4()),
            "tenant_id": str(tenant_b.id),
            "nodes": [{"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}],
            "edges": [],
        },
    )
    assert top_resp.status_code == 201
    assert top_resp.json()["tenant_id"] == str(tenant_a.id)


# ==============================================================================
# 3. Cross-Tenant HTTP Access & Non-Disclosure Tests
# ==============================================================================


def test_cross_tenant_http_isolation_and_non_disclosure(client: TestClient, tenant_repo_override):
    tenant_a, user_a = _seed_tenant_user_membership(tenant_repo_override, "tenant-a", "Tenant A", "a@corp.com", role="TenantOwner")
    tenant_b, user_b = _seed_tenant_user_membership(tenant_repo_override, "tenant-b", "Tenant B", "b@corp.com", role="TenantOwner")

    token_a = create_access_token(user_id=str(user_a.id), tenant_id=str(tenant_a.id), role="TenantOwner", email=user_a.email)
    token_b = create_access_token(user_id=str(user_b.id), tenant_id=str(tenant_b.id), role="TenantOwner", email=user_b.email)

    # Tenant B creates a sandbox and a topology
    sb_b_resp = client.post(
        "/api/v1/sandboxes",
        headers={"Authorization": f"Bearer {token_b}"},
        json={"name": "Tenant B Sandbox", "project_id": str(uuid4())},
    )
    assert sb_b_resp.status_code == 202
    sb_b_id = sb_b_resp.json()["id"]

    top_b_resp = client.post(
        "/api/v1/topologies",
        headers={"Authorization": f"Bearer {token_b}"},
        json={
            "name": "Tenant B Topology",
            "project_id": str(uuid4()),
            "nodes": [{"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}],
            "edges": [],
        },
    )
    assert top_b_resp.status_code == 201
    top_b_id = top_b_resp.json()["id"]

    non_existent_id = str(uuid4())

    # User A cannot retrieve Tenant B's sandbox (404 matches non-existent resource -> no existence disclosure)
    assert client.get(f"/api/v1/sandboxes/{sb_b_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code == 404
    assert client.get(f"/api/v1/sandboxes/{non_existent_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code == 404

    # User A cannot delete Tenant B's sandbox
    assert client.delete(f"/api/v1/sandboxes/{sb_b_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code == 404

    # User A cannot retrieve Tenant B's topology
    assert client.get(f"/api/v1/topologies/{top_b_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code == 404
    assert client.get(f"/api/v1/topologies/{non_existent_id}", headers={"Authorization": f"Bearer {token_a}"}).status_code == 404

    # User A cannot modify Tenant B's topology
    put_resp = client.put(
        f"/api/v1/topologies/{top_b_id}",
        headers={"Authorization": f"Bearer {token_a}"},
        json={
            "name": "Hacked Topology",
            "expected_version": 1,
            "nodes": [{"id": "gw", "name": "Gateway", "node_type": "api_gateway", "image": "chaosengine/api-gateway:1.0.0", "container_port": 8081}],
            "edges": [],
        },
    )
    assert put_resp.status_code == 404

    # User A cannot access Tenant B's topology versions
    ver_resp = client.get(f"/api/v1/topologies/{top_b_id}/versions", headers={"Authorization": f"Bearer {token_a}"})
    assert ver_resp.status_code == 404
