"""Unit and API tests for M1B-D baseline, latency, and connection-failure experiments."""

import asyncio
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.api.v1.proxies import get_toxiproxy_client
from backend.app.domains.experiment.models import (
    ConnectionFailureMode,
    ExperimentConfiguration,
    ExperimentCreateRequest,
    ExperimentFaultType,
    ExperimentRunRequest,
    ExperimentRunStatus,
)
from backend.app.domains.experiment.service import (
    ExperimentConflictError,
    ExperimentService,
)
from backend.app.domains.proxy.models import ProxyCreateRequest
from backend.app.domains.proxy.service import ProxyLifecycleService
from backend.app.integrations.toxiproxy import AsyncToxiproxyClient, ToxiproxyConfig
from backend.app.main import app
from backend.app.repositories.audit_repository import InMemoryAuditLogRepository
from backend.app.repositories.experiment_repository import InMemoryExperimentRepository
from backend.app.repositories.proxy_repository import InMemoryProxyRepository
from backend.tests.conftest import (
    OTHER_TENANT_ID,
    OWNER_USER_ID,
    TEST_PROJECT_ID,
    TEST_TENANT_ID,
)
from backend.tests.test_proxy_lifecycle import _StatefulMockToxiproxy


def _make_mock_tp_client(handler) -> AsyncToxiproxyClient:
    cfg = ToxiproxyConfig(
        base_url="http://127.0.0.1:8474",
        connect_timeout_seconds=1.0,
        read_timeout_seconds=1.0,
        max_retries=0,
    )
    return AsyncToxiproxyClient(config=cfg, transport=httpx.MockTransport(handler))


def test_experiment_model_validation():
    pid = uuid4()
    # Latency requires latency_ms
    with pytest.raises(ValueError, match="latency_ms"):
        ExperimentCreateRequest(
            project_id=TEST_PROJECT_ID,
            name="missing-latency",
            fault_type=ExperimentFaultType.LATENCY,
            configuration=ExperimentConfiguration(proxy_id=pid),
        )

    # Probe path must start with /
    with pytest.raises(ValueError, match="probe_path"):
        ExperimentCreateRequest(
            project_id=TEST_PROJECT_ID,
            name="bad-path",
            fault_type=ExperimentFaultType.BASELINE,
            configuration=ExperimentConfiguration(proxy_id=pid, probe_path="api/ping"),
        )


def test_baseline_latency_and_connection_failure_experiments():
    asyncio.run(_run_baseline_latency_and_connection_failure_experiments())


async def _run_baseline_latency_and_connection_failure_experiments():
    mock_tp = _StatefulMockToxiproxy()
    tp_client = _make_mock_tp_client(mock_tp.handler)
    proxy_repo = InMemoryProxyRepository()
    exp_repo = InMemoryExperimentRepository()
    audit_repo = InMemoryAuditLogRepository()

    proxy_svc = ProxyLifecycleService(
        proxy_repo=proxy_repo,
        toxiproxy_client=tp_client,
        audit_repo=audit_repo,
    )

    def probe_handler(request: httpx.Request) -> httpx.Response:
        # Inspect active toxics on the mock proxy to simulate data-plane effect
        proxy_obj = next(iter(mock_tp.proxies.values()), None)
        if proxy_obj and proxy_obj["toxics"]:
            toxic = proxy_obj["toxics"][0]
            if toxic["type"] in ("reset_peer", "timeout"):
                raise httpx.ConnectError("Simulated TCP reset by Toxiproxy", request=request)
            if toxic["type"] == "latency":
                return httpx.Response(200, json={"status": "ok", "delayed": True})
        return httpx.Response(200, json={"status": "ok", "delayed": False})

    exp_svc = ExperimentService(
        experiment_repo=exp_repo,
        proxy_service=proxy_svc,
        audit_repo=audit_repo,
        probe_transport=httpx.MockTransport(probe_handler),
    )

    try:
        proxy = await proxy_svc.create_proxy(
            request=ProxyCreateRequest(
                name="exp-target-proxy",
                listen_port=20018,
                upstream_host="sample-target",
                upstream_port=8081,
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )

        # 1. Baseline experiment (0 toxics, 100% success)
        baseline_exp = await exp_svc.create_experiment(
            request=ExperimentCreateRequest(
                project_id=TEST_PROJECT_ID,
                name="Baseline Check",
                fault_type=ExperimentFaultType.BASELINE,
                configuration=ExperimentConfiguration(proxy_id=proxy.id, probe_count=3),
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        baseline_run = await exp_svc.run_experiment(
            experiment_id=baseline_exp.id,
            request=ExperimentRunRequest(),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert baseline_run.status == ExperimentRunStatus.COMPLETED
        assert baseline_run.telemetry_snapshot["success_count"] == 3
        assert baseline_run.telemetry_snapshot["failure_count"] == 0
        assert mock_tp.proxies[proxy.toxiproxy_name]["toxics"] == []

        # 2. Latency experiment (injects latency toxic, probes, cleans up toxic)
        latency_exp = await exp_svc.create_experiment(
            request=ExperimentCreateRequest(
                project_id=TEST_PROJECT_ID,
                name="Latency 200ms",
                fault_type=ExperimentFaultType.LATENCY,
                configuration=ExperimentConfiguration(
                    proxy_id=proxy.id,
                    latency_ms=200,
                    jitter_ms=20,
                    probe_count=3,
                ),
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        latency_run = await exp_svc.run_experiment(
            experiment_id=latency_exp.id,
            request=ExperimentRunRequest(),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert latency_run.status == ExperimentRunStatus.COMPLETED
        assert latency_run.telemetry_snapshot["success_count"] == 3
        assert latency_run.active_toxic_name is None
        assert mock_tp.proxies[proxy.toxiproxy_name]["toxics"] == []

        # 3. Connection-failure experiment (reset_peer -> 100% failure_count)
        conn_exp = await exp_svc.create_experiment(
            request=ExperimentCreateRequest(
                project_id=TEST_PROJECT_ID,
                name="Reset Peer Failure",
                fault_type=ExperimentFaultType.CONNECTION_FAILURE,
                configuration=ExperimentConfiguration(
                    proxy_id=proxy.id,
                    failure_mode=ConnectionFailureMode.RESET_PEER,
                    probe_count=3,
                ),
            ),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        conn_run = await exp_svc.run_experiment(
            experiment_id=conn_exp.id,
            request=ExperimentRunRequest(),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert conn_run.status == ExperimentRunStatus.COMPLETED
        assert conn_run.telemetry_snapshot["failure_count"] == 3
        assert conn_run.telemetry_snapshot["error_rate"] == 1.0
        assert mock_tp.proxies[proxy.toxiproxy_name]["toxics"] == []

        # 4. Manual kill switch (auto_cleanup_toxic=False) + concurrent run conflict
        active_run = await exp_svc.run_experiment(
            experiment_id=latency_exp.id,
            request=ExperimentRunRequest(execute_probes=False, auto_cleanup_toxic=False),
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert active_run.status == ExperimentRunStatus.RUNNING
        assert len(mock_tp.proxies[proxy.toxiproxy_name]["toxics"]) == 1

        with pytest.raises(ExperimentConflictError):
            await exp_svc.run_experiment(
                experiment_id=baseline_exp.id,
                request=ExperimentRunRequest(execute_probes=False),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )

        stopped = await exp_svc.stop_experiment(
            experiment_id=latency_exp.id,
            tenant_id=TEST_TENANT_ID,
            user_id=OWNER_USER_ID,
        )
        assert stopped.status == ExperimentRunStatus.ABORTED
        assert mock_tp.proxies[proxy.toxiproxy_name]["toxics"] == []
    finally:
        await tp_client.close()


def test_experiment_api_auth_and_tenant_isolation(
    owner_token: str,
    viewer_token: str,
    other_tenant_token: str,
):
    mock_tp = _StatefulMockToxiproxy()

    async def override_tp_client():
        client = _make_mock_tp_client(mock_tp.handler)
        try:
            yield client
        finally:
            await client.close()

    app.dependency_overrides[get_toxiproxy_client] = override_tp_client
    try:
        with TestClient(app) as client:
            assert client.get("/api/v1/experiments").status_code == 401

            proxy_resp = client.post(
                "/api/v1/proxies",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "name": "api-exp-proxy",
                    "listen_port": 20019,
                    "upstream_host": "sample-target",
                    "upstream_port": 8081,
                },
            )
            assert proxy_resp.status_code == 201
            proxy_id = proxy_resp.json()["id"]

            # Viewer cannot create experiment
            assert (
                client.post(
                    "/api/v1/experiments",
                    headers={"Authorization": f"Bearer {viewer_token}"},
                    json={
                        "project_id": str(TEST_PROJECT_ID),
                        "name": "viewer-blocked",
                        "fault_type": "baseline",
                        "configuration": {"proxy_id": proxy_id},
                    },
                ).status_code
                == 403
            )

            # Tenant A creates experiment
            exp_resp = client.post(
                "/api/v1/experiments",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={
                    "project_id": str(TEST_PROJECT_ID),
                    "name": "Tenant A Latency",
                    "fault_type": "latency",
                    "configuration": {"proxy_id": proxy_id, "latency_ms": 100},
                },
            )
            assert exp_resp.status_code == 201
            exp_id = exp_resp.json()["id"]

            # Tenant B cannot read, run, or stop Tenant A's experiment
            assert (
                client.get(
                    f"/api/v1/experiments/{exp_id}",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                ).status_code
                == 404
            )
            assert (
                client.post(
                    f"/api/v1/experiments/{exp_id}/run",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                    json={"execute_probes": False},
                ).status_code
                == 404
            )
            assert (
                client.post(
                    f"/api/v1/experiments/{exp_id}/stop",
                    headers={"Authorization": f"Bearer {other_tenant_token}"},
                ).status_code
                == 404
            )

            # Tenant A runs without probing (no live data plane in unit test) + stops
            run_resp = client.post(
                f"/api/v1/experiments/{exp_id}/run",
                headers={"Authorization": f"Bearer {owner_token}"},
                json={"execute_probes": False, "auto_cleanup_toxic": False},
            )
            assert run_resp.status_code == 202
            assert run_resp.json()["status"] == "RUNNING"

            stop_resp = client.post(
                f"/api/v1/experiments/{exp_id}/stop",
                headers={"Authorization": f"Bearer {owner_token}"},
            )
            assert stop_resp.status_code == 200
            assert stop_resp.json()["status"] == "ABORTED"
    finally:
        app.dependency_overrides.pop(get_toxiproxy_client, None)
