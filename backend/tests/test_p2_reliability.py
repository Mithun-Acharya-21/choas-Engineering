"""P2 Production Reliability Hardening tests: lifecycle, concurrency, recovery, idempotency, observability."""

import asyncio
import json
import logging
from datetime import datetime, timedelta, timezone
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app.core.database import DatabaseManager
from backend.app.core.observability import (
    StructuredJsonFormatter,
    clear_request_context,
    reliability_metrics,
    set_request_context,
)
from backend.app.domains.experiment.models import (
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
from backend.app.domains.proxy.models import ProxyCreateRequest, ProxyLifecycleState
from backend.app.domains.proxy.service import ProxyLifecycleService
from backend.app.domains.sandbox.models import SandboxCreateRequest
from backend.app.domains.sandbox.service import (
    _BACKGROUND_TASKS,
    SandboxService,
    cancel_pending_background_tasks,
)
from backend.app.integrations.toxiproxy import AsyncToxiproxyClient, ToxiproxyConfig
from backend.app.main import app
from backend.app.repositories.audit_repository import InMemoryAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException, IdempotencyConflictException
from backend.app.repositories.experiment_repository import InMemoryExperimentRepository
from backend.app.repositories.proxy_repository import InMemoryProxyRepository
from backend.app.repositories.sandbox_repository import InMemorySandboxRepository
from backend.tests.conftest import (
    OTHER_TENANT_ID,
    OWNER_USER_ID,
    TEST_PROJECT_ID,
    TEST_TENANT_ID,
)
from backend.tests.test_proxy_lifecycle import _StatefulMockToxiproxy


def _make_mock_tp(handler) -> AsyncToxiproxyClient:
    cfg = ToxiproxyConfig(
        base_url="http://127.0.0.1:8474",
        connect_timeout_seconds=1.0,
        read_timeout_seconds=1.0,
        max_retries=0,
    )
    return AsyncToxiproxyClient(config=cfg, transport=httpx.MockTransport(handler))


def test_phase2_probe_failure_cleans_up_toxic_and_marks_run_failed():
    async def _run():
        mock_tp = _StatefulMockToxiproxy()
        tp_client = _make_mock_tp(mock_tp.handler)
        proxy_repo = InMemoryProxyRepository()
        exp_repo = InMemoryExperimentRepository()
        audit_repo = InMemoryAuditLogRepository()

        proxy_svc = ProxyLifecycleService(proxy_repo, tp_client, audit_repo)

        async def failing_probes(*_args, **_kwargs):
            raise RuntimeError("Simulated probe transport crash")

        exp_svc = ExperimentService(
            experiment_repo=exp_repo,
            proxy_service=proxy_svc,
            audit_repo=audit_repo,
        )
        exp_svc._run_data_plane_probes = failing_probes  # type: ignore[method-assign]
        try:
            proxy = await proxy_svc.create_proxy(
                ProxyCreateRequest(
                    name="probe-fail-proxy",
                    listen_port=20017,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )
            exp = await exp_svc.create_experiment(
                ExperimentCreateRequest(
                    project_id=TEST_PROJECT_ID,
                    name="Probe Crash Latency",
                    fault_type=ExperimentFaultType.LATENCY,
                    configuration=ExperimentConfiguration(proxy_id=proxy.id, latency_ms=100, probe_count=1),
                ),
                tenant_id=TEST_TENANT_ID,
                user_id=OWNER_USER_ID,
            )
            with pytest.raises(RuntimeError, match="Simulated probe transport crash"):
                await exp_svc.run_experiment(
                    exp.id,
                    ExperimentRunRequest(auto_cleanup_toxic=False),
                    tenant_id=TEST_TENANT_ID,
                    user_id=OWNER_USER_ID,
                )

            # Toxic must be revoked and run must be FAILED (never stuck RUNNING)
            assert mock_tp.proxies[proxy.toxiproxy_name]["toxics"] == []
            runs = await exp_repo.list_runs(TEST_TENANT_ID, experiment_id=exp.id)
            assert len(runs) == 1
            assert runs[0].status == ExperimentRunStatus.FAILED
            assert runs[0].active_toxic_name is None
            assert "Simulated probe transport crash" in (runs[0].failure_reason or "")
        finally:
            await tp_client.close()

    asyncio.run(_run())


def test_phase2_background_task_cancellation_and_db_pool_metrics(mock_k8s):
    async def _run():
        mgr = DatabaseManager()
        assert mgr.get_pool_metrics()["connected"] is False

        sb_repo = InMemorySandboxRepository()
        audit_repo = InMemoryAuditLogRepository()
        sb_svc = SandboxService(k8s_client=mock_k8s, repository=sb_repo, audit_repository=audit_repo)
        await sb_svc.create_sandbox(
            SandboxCreateRequest(name="cancel-sb", project_id=TEST_PROJECT_ID),
            tenant_id=TEST_TENANT_ID,
            tenant_slug="acme",
            user_id=OWNER_USER_ID,
        )
        cancelled = await cancel_pending_background_tasks()
        assert cancelled >= 0
        assert len(_BACKGROUND_TASKS) == 0

    asyncio.run(_run())


def test_phase3_concurrent_runs_proxies_and_cross_tenant_isolation():
    async def _run():
        mock_tp = _StatefulMockToxiproxy()
        tp_client = _make_mock_tp(mock_tp.handler)
        proxy_repo = InMemoryProxyRepository()
        exp_repo = InMemoryExperimentRepository()
        audit_repo = InMemoryAuditLogRepository()
        proxy_svc = ProxyLifecycleService(proxy_repo, tp_client, audit_repo)
        exp_svc = ExperimentService(
            experiment_repo=exp_repo,
            proxy_service=proxy_svc,
            audit_repo=audit_repo,
        )

        try:
            # 1. Concurrent proxy creation with identical name in same tenant -> 1 succeeds, 1 DuplicateEntityException
            req = ProxyCreateRequest(
                name="concurrent-proxy",
                listen_port=20018,
                upstream_host="sample-target",
                upstream_port=8081,
            )
            p_results = await asyncio.gather(
                proxy_svc.create_proxy(req, TEST_TENANT_ID, OWNER_USER_ID),
                proxy_svc.create_proxy(req, TEST_TENANT_ID, OWNER_USER_ID),
                return_exceptions=True,
            )
            successes = [r for r in p_results if not isinstance(r, Exception)]
            errors = [r for r in p_results if isinstance(r, DuplicateEntityException)]
            assert len(successes) == 1
            assert len(errors) == 1
            proxy_a = successes[0]

            # 2. Two tenants creating same-named proxy simultaneously -> both succeed in isolation
            proxy_b = await proxy_svc.create_proxy(
                ProxyCreateRequest(
                    name="concurrent-proxy",
                    listen_port=20019,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                OTHER_TENANT_ID,
                uuid4(),
            )
            assert proxy_a.id != proxy_b.id
            assert proxy_a.toxiproxy_name != proxy_b.toxiproxy_name

            # 3. Concurrent experiment runs on same proxy -> 1 RUNNING, 1 ExperimentConflictError
            exp_a = await exp_svc.create_experiment(
                ExperimentCreateRequest(
                    project_id=TEST_PROJECT_ID,
                    name="Concurrent Latency",
                    fault_type=ExperimentFaultType.LATENCY,
                    configuration=ExperimentConfiguration(proxy_id=proxy_a.id, latency_ms=50),
                ),
                TEST_TENANT_ID,
                OWNER_USER_ID,
            )
            r_results = await asyncio.gather(
                exp_svc.run_experiment(
                    exp_a.id,
                    ExperimentRunRequest(execute_probes=False, auto_cleanup_toxic=False),
                    TEST_TENANT_ID,
                    OWNER_USER_ID,
                ),
                exp_svc.run_experiment(
                    exp_a.id,
                    ExperimentRunRequest(execute_probes=False, auto_cleanup_toxic=False),
                    TEST_TENANT_ID,
                    OWNER_USER_ID,
                ),
                return_exceptions=True,
            )
            run_ok = [r for r in r_results if not isinstance(r, Exception)]
            run_err = [r for r in r_results if isinstance(r, ExperimentConflictError)]
            assert len(run_ok) == 1
            assert len(run_err) == 1

            # 4. Concurrent delete of same proxy -> idempotent, terminal DELETED
            del_results = await asyncio.gather(
                proxy_svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, proxy_a.id),
                proxy_svc.delete_proxy(TEST_TENANT_ID, OWNER_USER_ID, proxy_a.id),
            )
            assert all(d.status == ProxyLifecycleState.DELETED for d in del_results)
        finally:
            await tp_client.close()

    asyncio.run(_run())


def test_phase4_and_phase5_stale_run_recovery_and_experiment_idempotency():
    async def _run():
        mock_tp = _StatefulMockToxiproxy()
        tp_client = _make_mock_tp(mock_tp.handler)
        proxy_repo = InMemoryProxyRepository()
        exp_repo = InMemoryExperimentRepository()
        audit_repo = InMemoryAuditLogRepository()
        proxy_svc = ProxyLifecycleService(proxy_repo, tp_client, audit_repo)
        exp_svc = ExperimentService(
            experiment_repo=exp_repo,
            proxy_service=proxy_svc,
            audit_repo=audit_repo,
        )

        try:
            proxy = await proxy_svc.create_proxy(
                ProxyCreateRequest(
                    name="recovery-proxy",
                    listen_port=20020,
                    upstream_host="sample-target",
                    upstream_port=8081,
                ),
                TEST_TENANT_ID,
                OWNER_USER_ID,
            )

            # Phase 5: Idempotent experiment creation + conflict on different payload
            exp_req = ExperimentCreateRequest(
                project_id=TEST_PROJECT_ID,
                name="Idempotent Exp",
                fault_type=ExperimentFaultType.BASELINE,
                configuration=ExperimentConfiguration(proxy_id=proxy.id),
            )
            e1 = await exp_svc.create_experiment(exp_req, TEST_TENANT_ID, OWNER_USER_ID, idempotency_key="exp-key-1")
            e2 = await exp_svc.create_experiment(exp_req, TEST_TENANT_ID, OWNER_USER_ID, idempotency_key="exp-key-1")
            assert e1.id == e2.id

            with pytest.raises(IdempotencyConflictException):
                await exp_svc.create_experiment(
                    ExperimentCreateRequest(
                        project_id=TEST_PROJECT_ID,
                        name="Different Name",
                        fault_type=ExperimentFaultType.BASELINE,
                        configuration=ExperimentConfiguration(proxy_id=proxy.id),
                    ),
                    TEST_TENANT_ID,
                    OWNER_USER_ID,
                    idempotency_key="exp-key-1",
                )

            # Phase 4: Start run, simulate backend crash/Toxiproxy restart, then recover idempotently
            lat_exp = await exp_svc.create_experiment(
                ExperimentCreateRequest(
                    project_id=TEST_PROJECT_ID,
                    name="Stale Run Test",
                    fault_type=ExperimentFaultType.LATENCY,
                    configuration=ExperimentConfiguration(proxy_id=proxy.id, latency_ms=100),
                ),
                TEST_TENANT_ID,
                OWNER_USER_ID,
            )
            run = await exp_svc.run_experiment(
                lat_exp.id,
                ExperimentRunRequest(execute_probes=False, auto_cleanup_toxic=False),
                TEST_TENANT_ID,
                OWNER_USER_ID,
            )
            # Age started_at past threshold and simulate Toxiproxy restart (toxics wiped)
            run.started_at = datetime.now(timezone.utc) - timedelta(minutes=10)
            await exp_repo.update_run(TEST_TENANT_ID, run)
            mock_tp.proxies[proxy.toxiproxy_name]["toxics"] = []

            rec1 = await exp_svc.recover_stale_runs(max_age_seconds=300)
            assert rec1["recovered_runs"] == 1
            rec2 = await exp_svc.recover_stale_runs(max_age_seconds=300)
            assert rec2["recovered_runs"] == 0

            recovered_run = await exp_repo.get_run(TEST_TENANT_ID, run.id)
            assert recovered_run is not None
            assert recovered_run.status == ExperimentRunStatus.FAILED
            assert recovered_run.active_toxic_name is None
        finally:
            await tp_client.close()

    asyncio.run(_run())


def test_phase6_observability_structured_logs_correlation_and_metrics(client: TestClient):
    reliability_metrics.reset()
    set_request_context(request_id="req-corr-123", tenant_id=str(TEST_TENANT_ID))
    try:
        formatter = StructuredJsonFormatter()
        record = logging.LogRecord(
            name="chaosengine.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="experiment_started",
            args=(),
            exc_info=None,
        )
        parsed = json.loads(formatter.format(record))
        assert parsed["request_id"] == "req-corr-123"
        assert parsed["tenant_id"] == str(TEST_TENANT_ID)
        assert parsed["message"] == "experiment_started"
    finally:
        clear_request_context()

    resp = client.get("/health/metrics", headers={"X-Request-ID": "trace-abc-999"})
    assert resp.status_code == 200
    assert resp.headers.get("X-Request-ID") == "trace-abc-999"
    body = resp.json()
    assert "database_pool" in body
    assert "reliability" in body
    assert "experiments_started" in body["reliability"]
