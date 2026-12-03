"""Unit and API tests for tenant-scoped Toxiproxy proxy lifecycle, isolation, and failure handling."""

import asyncio
import json
from typing import Any, Dict, List
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.api.v1.proxies import get_toxiproxy_client
from backend.app.core.security import create_access_token
from backend.app.domains.proxy.models import (
    ProxyCreateRequest,
    ProxyLifecycleState,
    ProxyUpdateRequest,
)
from backend.app.domains.proxy.service import (
    ProxyLifecycleService,
    ProxyStateConflictError,
    ProxyUpstreamUnavailableError,
)
from backend.app.domains.sandbox.models import SandboxCreateRequest, SandboxLifecycleState
from backend.app.domains.sandbox.service import SandboxService
from backend.app.integrations.toxiproxy import (
    AsyncToxiproxyClient,
    StreamDirection,
    ToxicCreateRequest,
    ToxicType,
    ToxicUpdateRequest,
    ToxiproxyConfig,
)
from backend.app.main import app
from backend.app.repositories.audit_repository import InMemoryAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException, IdempotencyConflictException
from backend.app.repositories.proxy_repository import InMemoryProxyRepository
from backend.app.repositories.sandbox_repository import InMemorySandboxRepository
from backend.tests.conftest import (
    ENGINEER_USER_ID,
    MockK8sClient,
    OTHER_TENANT_ID,
    OWNER_USER_ID,
    TEST_PROJECT_ID,
    TEST_TENANT_ID,
)


def _make_mock_toxiproxy_client(
    handler,
    auth_token: str = "super-secret-toxiproxy-token",
    max_retries: int = 1,
) -> AsyncToxiproxyClient:
    cfg = ToxiproxyConfig(
        base_url="http://127.0.0.1:8474",
        connect_timeout_seconds=1.0,
        read_timeout_seconds=1.0,
        max_retries=max_retries,
        auth_token=auth_token,
    )
    return AsyncToxiproxyClient(config=cfg, transport=httpx.MockTransport(handler))


class _StatefulMockToxiproxy:
    """In-memory Toxiproxy HTTP handler for deterministic lifecycle tests."""

    def __init__(self):
        self.proxies: Dict[str, Dict[str, Any]] = {}
        self.fail_next_create_status: int | None = None
        self.fail_next_delete_status: int | None = None
        self.on_create_hook = None

    def handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        method = request.method

        if method == "POST" and path == "/proxies":
            if self.fail_next_create_status is not None:
                code = self.fail_next_create_status
                self.fail_next_create_status = None
                return httpx.Response(code, json={"error": "simulated toxiproxy failure"})
            body = json.loads(request.content.decode("utf-8"))
            name = body["name"]
            if name in self.proxies:
                return httpx.Response(409, json={"error": "proxy already exists"})
            proxy_obj = {
                "name": name,
                "listen": body["listen"],
                "upstream": body["upstream"],
                "enabled": body.get("enabled", True),
                "toxics": [],
            }
            self.proxies[name] = proxy_obj
            if self.on_create_hook is not None:
                self.on_create_hook(name)
            return httpx.Response(201, json=proxy_obj)

        if path.startswith("/proxies/"):
            parts = path.strip("/").split("/")
            proxy_name = parts[1]
            if len(parts) == 2:
                if method == "GET":
                    if proxy_name not in self.proxies:
                        return httpx.Response(404, json={"error": "not found"})
                    return httpx.Response(200, json=self.proxies[proxy_name])
                if method == "POST":
                    if proxy_name not in self.proxies:
                        return httpx.Response(404, json={"error": "not found"})
                    body = json.loads(request.content.decode("utf-8"))
                    self.proxies[proxy_name].update(body)
                    return httpx.Response(200, json=self.proxies[proxy_name])
                if method == "DELETE":
                    if self.fail_next_delete_status is not None:
                        code = self.fail_next_delete_status
                        self.fail_next_delete_status = None
                        return httpx.Response(code, json={"error": "simulated delete failure"})
                    if proxy_name not in self.proxies:
                        return httpx.Response(404, json={"error": "not found"})
                    del self.proxies[proxy_name]
                    return httpx.Response(204)

            if len(parts) >= 3 and parts[2] == "toxics":
                if proxy_name not in self.proxies:
                    return httpx.Response(404, json={"error": "proxy not found"})
                toxics = self.proxies[proxy_name]["toxics"]
                if len(parts) == 3:
                    if method == "GET":
                        return httpx.Response(200, json=toxics)
                    if method == "POST":
                        body = json.loads(request.content.decode("utf-8"))
                        if any(t["name"] == body["name"] for t in toxics):
                            return httpx.Response(409, json={"error": "toxic exists"})
                        toxics.append(body)
                        return httpx.Response(200, json=body)
                if len(parts) == 4:
                    toxic_name = parts[3]
                    match = next((t for t in toxics if t["name"] == toxic_name), None)
                    if not match:
                        return httpx.Response(404, json={"error": "toxic not found"})
                    if method == "PATCH":
                        body = json.loads(request.content.decode("utf-8"))
                        if "toxicity" in body:
                            match["toxicity"] = body["toxicity"]
                        if "attributes" in body:
                            match["attributes"] = body["attributes"]
                        return httpx.Response(200, json=match)
                    if method == "DELETE":
                        self.proxies[proxy_name]["toxics"] = [
                            t for t in toxics if t["name"] != toxic_name
                        ]
                        return httpx.Response(204)

        return httpx.Response(404, json={"error": "unknown endpoint"})


def test_proxy_lifecycle_create_update_toxics_delete_and_idempotency():
    asyncio.run(_run_proxy_lifecycle_create_update_toxics_delete_and_idempotency())


async def _run_proxy_lifecycle_create_update_toxics_delete_and_idempotency():
    mock_tp = _StatefulMockToxiproxy()
    client = _make_mock_toxiproxy_client(mock_tp.handler)
    proxy_repo = InMemoryProxyRepository()
    audit_repo = InMemoryAuditLogRepository()
    svc = ProxyLifecycleService(proxy_repo=proxy_repo, toxiproxy_client=client, audit_repo=audit_repo)

    try:
        req = ProxyCreateRequest(
            name="orders-proxy",
            listen_port=20005,
            upstream_host="sample-target",
            upstream_port=8081,
        )
        created = await svc.create_proxy(
            request=req,
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
            idempotency_key="idem-proxy-1",
        )
        assert created.status == ProxyLifecycleState.ACTIVE
        assert created.toxiproxy_name in mock_tp.proxies

        # Idempotent replay returns same record
        replayed = await svc.create_proxy(
            request=req,
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
            idempotency_key="idem-proxy-1",
        )
        assert replayed.id == created.id

        # Different payload with same idempotency key raises conflict
        with pytest.raises(IdempotencyConflictException):
            await svc.create_proxy(
                request=ProxyCreateRequest(
                    name="orders-proxy-other",
                    listen_port=20006,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
                idempotency_key="idem-proxy-1",
            )

        # Duplicate active name without idempotency key raises DuplicateEntityException
        with pytest.raises(DuplicateEntityException):
            await svc.create_proxy(
                request=req,
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )

        # Update proxy
        updated = await svc.update_proxy(
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
            proxy_id=created.id,
            request=ProxyUpdateRequest(enabled=False, metadata={"env": "staging"}),
        )
        assert updated.enabled is False
        assert mock_tp.proxies[created.toxiproxy_name]["enabled"] is False

        # Toxic management
        toxic = await svc.add_toxic(
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
            proxy_id=created.id,
            request=ToxicCreateRequest(
                name="lat-1",
                type=ToxicType.LATENCY,
                stream=StreamDirection.DOWNSTREAM,
                attributes={"latency": 150, "jitter": 10},
            ),
        )
        assert toxic.name == "lat-1"
        toxics = await svc.list_toxics(TEST_TENANT_ID, created.id)
        assert len(toxics) == 1

        updated_toxic = await svc.update_toxic(
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
            proxy_id=created.id,
            toxic_name="lat-1",
            request=ToxicUpdateRequest(toxicity=0.5),
        )
        assert updated_toxic.toxicity == 0.5

        await svc.delete_toxic(TEST_TENANT_ID, OWNER_USER_ID, created.id, "lat-1")
        assert await svc.list_toxics(TEST_TENANT_ID, created.id) == []

        # Delete proxy + repeated idempotent delete
        deleted = await svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, created.id)
        assert deleted.status == ProxyLifecycleState.DELETED
        assert created.toxiproxy_name not in mock_tp.proxies

        deleted_again = await svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, created.id)
        assert deleted_again.status == ProxyLifecycleState.DELETED

        audits = await audit_repo.list_by_tenant(TEST_TENANT_ID)
        actions = {a.action for a in audits}
        assert {"PROXY_CREATED", "PROXY_UPDATED", "PROXY_TOXIC_ADDED", "PROXY_DELETED"}.issubset(actions)
    finally:
        await client.close()


def test_failure_injection_toxiproxy_unavailable_and_db_compensation():
    asyncio.run(_run_failure_injection_toxiproxy_unavailable_and_db_compensation())


async def _run_failure_injection_toxiproxy_unavailable_and_db_compensation():
    mock_tp = _StatefulMockToxiproxy()
    secret = "tok-never-leak-me"
    client = _make_mock_toxiproxy_client(mock_tp.handler, auth_token=secret, max_retries=0)
    proxy_repo = InMemoryProxyRepository()
    audit_repo = InMemoryAuditLogRepository()
    svc = ProxyLifecycleService(proxy_repo=proxy_repo, toxiproxy_client=client, audit_repo=audit_repo)

    try:
        # 1. Toxiproxy unavailable (503) marks DB record FAILED without leaking secret
        mock_tp.fail_next_create_status = 503
        with pytest.raises(ProxyUpstreamUnavailableError) as exc_info:
            await svc.create_proxy(
                request=ProxyCreateRequest(
                    name="fail-create",
                    listen_port=20007,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )
        assert secret not in str(exc_info.value)
        failed_rec = await proxy_repo.get_by_name(TEST_TENANT_ID, "fail-create")
        assert failed_rec is not None
        assert failed_rec.status == ProxyLifecycleState.FAILED

        # 2. Toxiproxy create succeeds, DB update fails -> compensation deletes proxy in Toxiproxy
        orig_update = proxy_repo.update

        async def failing_update(tenant_id, record):
            if record.status == ProxyLifecycleState.ACTIVE:
                raise RuntimeError("Simulated PostgreSQL write failure")
            return await orig_update(tenant_id, record)

        proxy_repo.update = failing_update  # type: ignore[method-assign]
        with pytest.raises(RuntimeError, match="Simulated PostgreSQL write failure"):
            await svc.create_proxy(
                request=ProxyCreateRequest(
                    name="comp-proxy",
                    listen_port=20008,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )
        assert mock_tp.proxies == {}
        proxy_repo.update = orig_update  # type: ignore[method-assign]

        # 3. Delete failure -> FAILED -> retry succeeds -> DELETED; missing in Toxiproxy -> DELETED
        ok_proxy = await svc.create_proxy(
            request=ProxyCreateRequest(
                name="retry-delete",
                listen_port=20009,
                upstream_host="sample-target",
                upstream_port=8081,
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        mock_tp.fail_next_delete_status = 503
        with pytest.raises(ProxyUpstreamUnavailableError):
            await svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, ok_proxy.id)
        after_fail = await proxy_repo.get_by_id(TEST_TENANT_ID, ok_proxy.id)
        assert after_fail is not None and after_fail.status == ProxyLifecycleState.FAILED

        # Simulate proxy already missing in Toxiproxy on retry
        mock_tp.proxies.pop(ok_proxy.toxiproxy_name, None)
        retried = await svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, ok_proxy.id)
        assert retried.status == ProxyLifecycleState.DELETED
    finally:
        await client.close()


def test_sandbox_termination_cleanup_and_concurrent_creation_compensation():
    asyncio.run(_run_sandbox_termination_cleanup_and_concurrent_creation_compensation())


async def _run_sandbox_termination_cleanup_and_concurrent_creation_compensation():
    mock_tp = _StatefulMockToxiproxy()
    client = _make_mock_toxiproxy_client(mock_tp.handler)
    proxy_repo = InMemoryProxyRepository()
    audit_repo = InMemoryAuditLogRepository()
    sandbox_repo = InMemorySandboxRepository()
    mock_k8s = MockK8sClient()

    proxy_svc = ProxyLifecycleService(
        proxy_repo=proxy_repo,
        toxiproxy_client=client,
        audit_repo=audit_repo,
        sandbox_repo=sandbox_repo,
    )
    sandbox_svc = SandboxService(
        k8s_client=mock_k8s,
        repository=sandbox_repo,
        audit_repository=audit_repo,
        proxy_service=proxy_svc,
    )

    try:
        sb = await sandbox_svc.create_sandbox(
            request=SandboxCreateRequest(name="sb-proxy-test", project_id=TEST_PROJECT_ID),
            tenant_id=TEST_TENANT_ID,
            tenant_slug="acme",
            user_id=OWNER_USER_ID,
        )

        # Create proxy linked to active sandbox
        linked = await proxy_svc.create_proxy(
            request=ProxyCreateRequest(
                name="sb-linked-proxy",
                listen_port=20010,
                upstream_host="sample-target",
                upstream_port=8081,
                sandbox_id=sb.id,
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert linked.toxiproxy_name in mock_tp.proxies

        # Terminate sandbox -> triggers proxy cleanup
        await sandbox_svc.terminate_sandbox(sb.id, TEST_TENANT_ID, OWNER_USER_ID)
        cleaned = await proxy_repo.get_by_id(TEST_TENANT_ID, linked.id)
        assert cleaned is not None
        assert cleaned.status == ProxyLifecycleState.DELETED
        assert linked.toxiproxy_name not in mock_tp.proxies

        # Creating proxy for terminated sandbox is rejected
        with pytest.raises(ProxyStateConflictError):
            await proxy_svc.create_proxy(
                request=ProxyCreateRequest(
                    name="sb-terminated-proxy",
                    listen_port=20011,
                    upstream_host="sample-target",
                    upstream_port=8081,
                    sandbox_id=sb.id,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )

        # Concurrent sandbox termination during Toxiproxy create triggers compensation
        sb2 = await sandbox_svc.create_sandbox(
            request=SandboxCreateRequest(name="sb-race-test", project_id=TEST_PROJECT_ID),
            tenant_id=TEST_TENANT_ID,
            tenant_slug="acme",
            user_id=OWNER_USER_ID,
        )

        def flip_sandbox_terminating(_name: str):
            sandbox_repo._sandboxes[sb2.id].status = SandboxLifecycleState.TERMINATING

        mock_tp.on_create_hook = flip_sandbox_terminating
        with pytest.raises(ProxyStateConflictError):
            await proxy_svc.create_proxy(
                request=ProxyCreateRequest(
                    name="race-proxy",
                    listen_port=20012,
                    upstream_host="sample-target",
                    upstream_port=8081,
                    sandbox_id=sb2.id,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )
        assert mock_tp.proxies == {}
    finally:
        await client.close()


def test_proxy_api_auth_tenant_isolation_and_validation(
    owner_token: str,
    viewer_token: str,
    other_tenant_token: str,
):
    mock_tp = _StatefulMockToxiproxy()

    async def override_toxiproxy_client():
        client = _make_mock_toxiproxy_client(mock_tp.handler)
        try:
            yield client
        finally:
            await client.close()

    app.dependency_overrides[get_toxiproxy_client] = override_toxiproxy_client
    try:
        with TestClient(app) as client:
            # 1. Unauthenticated -> 401
            assert client.get("/api/v1/proxies").status_code == 401

            # 2. Viewer cannot create -> 403
            resp_viewer = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {viewer_token}"},
                json={
                    "name": "viewer-nope",
                    "listen_port": 20013,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert resp_viewer.status_code == 403

            # 3. Tenant switching via X-Tenant-ID without membership -> 403
            resp_spoof = client.get(
                "/api/v1/proxies",
                headers={
                    "Authorization": f"Bearer {owner_token}",
                    "X-Tenant-ID": str(OTHER_TENANT_ID),
                },
            )
            assert resp_spoof.status_code == 403

            # 4. Validation: invalid proxy name, invalid port, secret in metadata -> 422
            bad_name = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "name": "../bad",
                    "listen_port": 20013,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert bad_name.status_code == 422

            bad_port = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "name": "bad-port",
                    "listen_port": 80,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert bad_port.status_code == 422

            secret_meta = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "name": "secret-meta",
                    "listen_port": 20013,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                    "metadata": {"api_key": "should-not-pass"},
                },
            )
            assert secret_meta.status_code == 422

            # 5. Request body tenant_id cannot override authenticated tenant
            created_resp = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "tenant_id": str(OTHER_TENANT_ID),
                    "name": "tenant-a-proxy",
                    "listen_port": 20014,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert created_resp.status_code == 201
            created = created_resp.json()
            assert created["tenant_id"] == str(TEST_TENANT_ID)
            proxy_id = created["id"]

            # 6. Tenant B cannot access, update, or delete Tenant A's proxy
            assert (
                client.get(
                    f"/api/v1/proxies/{proxy_id}",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                ).status_code
                == 404
            )
            assert (
                client.patch(
                    f"/api/v1/proxies/{proxy_id}",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                    json={"enabled": False},
                ).status_code
                == 404
            )
            assert (
                client.delete(
                    f"/api/v1/proxies/{proxy_id}",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                ).status_code
                == 404
            )

            # Tenant B list does not include Tenant A's proxy
            list_b = client.get(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {other_tenant_token}"},
            )
            assert list_b.status_code == 200
            assert list_b.json()["total"] == 0

            # Tenant A deletes its own proxy
            del_a = client.delete(
                f"/api/v1/proxies/{proxy_id}",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            assert del_a.status_code == 200
            assert del_a.json()["status"] == "DELETED"
    finally:
        app.dependency_overrides.pop(get_toxiproxy_client, None)
