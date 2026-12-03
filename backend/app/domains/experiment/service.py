"""Tenant-scoped chaos experiment service executing real baseline, latency, and connection-failure runs."""

import hashlib
import json
import logging
import math
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse
from uuid import UUID, uuid4
import httpx

from backend.app.core.config import settings
from backend.app.core.observability import reliability_metrics
from backend.app.domains.experiment.models import (
    ConnectionFailureMode,
    ExperimentConfiguration,
    ExperimentCreateRequest,
    ExperimentFaultType,
    ExperimentRecord,
    ExperimentRunRecord,
    ExperimentRunRequest,
    ExperimentRunStatus,
    ExperimentStopResponse,
    ExperimentTelemetrySnapshot,
)
from backend.app.domains.proxy.models import ProxyLifecycleState
from backend.app.domains.proxy.service import ProxyLifecycleService
from backend.app.domains.sandbox.models import AuditLogRecord
from backend.app.integrations.toxiproxy import (
    StreamDirection,
    ToxicCreateRequest,
    ToxicType,
)
from backend.app.repositories.audit_repository import IAuditLogRepository
from backend.app.repositories.base import DuplicateEntityException, EntityNotFoundException
from backend.app.repositories.experiment_repository import IExperimentRepository

logger = logging.getLogger("chaosengine.experiment_service")


class ExperimentConflictError(Exception):
    """Raised when an experiment run conflicts with an active run on the same proxy."""


class ExperimentStateError(Exception):
    """Raised when an experiment or proxy is in an invalid state for the requested action."""


def _percentile(sorted_values: List[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    if len(sorted_values) == 1:
        return round(sorted_values[0], 3)
    k = (len(sorted_values) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_values[int(k)], 3)
    d0 = sorted_values[f] * (c - k)
    d1 = sorted_values[c] * (k - f)
    return round(d0 + d1, 3)


def _resolve_data_plane_host(explicit_host: Optional[str] = None) -> str:
    if explicit_host:
        return explicit_host
    parsed = urlparse(settings.TOXIPROXY_BASE_URL)
    return parsed.hostname or "127.0.0.1"


class ExperimentService:
    """Orchestrates real Toxiproxy-backed baseline, latency, and connection-failure experiments."""

    def __init__(
        self,
        experiment_repo: IExperimentRepository,
        proxy_service: ProxyLifecycleService,
        audit_repo: IAuditLogRepository,
        probe_transport: Optional[httpx.AsyncBaseTransport] = None,
        data_plane_host: Optional[str] = None,
    ):
        self.repo = experiment_repo
        self.proxy_service = proxy_service
        self.audit_repo = audit_repo
        self._probe_transport = probe_transport
        self._data_plane_host = _resolve_data_plane_host(data_plane_host)

    async def _audit(
        self,
        tenant_id: UUID,
        user_id: Optional[UUID],
        action: str,
        resource_id: UUID,
        details: Dict[str, Any],
    ) -> None:
        log = AuditLogRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            action=action,
            resource_type="chaos_experiment",
            resource_id=resource_id,
            details=details,
        )
        await self.audit_repo.append(tenant_id, log)

    async def create_experiment(
        self,
        request: ExperimentCreateRequest,
        tenant_id: UUID,
        user_id: UUID,
        idempotency_key: Optional[str] = None,
    ) -> ExperimentRecord:
        # Verify target proxy exists and belongs to the authenticated tenant
        await self.proxy_service.get_proxy(tenant_id=tenant_id, proxy_id=request.configuration.proxy_id)

        now = datetime.now(timezone.utc)
        record = ExperimentRecord(
            id=uuid4(),
            tenant_id=tenant_id,
            project_id=request.project_id,
            name=request.name,
            description=request.description,
            fault_type=request.fault_type,
            duration_seconds=request.duration_seconds,
            configuration=request.configuration.model_dump(mode="json"),
            created_at=now,
            updated_at=now,
        )
        if idempotency_key:
            req_payload = {
                "tenant_id": str(tenant_id),
                "project_id": str(request.project_id),
                "name": request.name,
                "description": request.description,
                "fault_type": request.fault_type.value,
                "duration_seconds": request.duration_seconds,
                "configuration": record.configuration,
            }
            req_hash = hashlib.sha256(
                json.dumps(req_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
            ).hexdigest()
            created, is_existing = await self.repo.check_and_create_experiment_idempotent(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                record=record,
            )
            if is_existing:
                return created
        else:
            created = await self.repo.create_experiment(tenant_id=tenant_id, record=record)

        await self._audit(
            tenant_id,
            user_id,
            "EXPERIMENT_CREATED",
            created.id,
            {
                "name": created.name,
                "fault_type": created.fault_type.value,
                "proxy_id": str(request.configuration.proxy_id),
            },
        )
        return created

    async def get_experiment(self, tenant_id: UUID, experiment_id: UUID) -> ExperimentRecord:
        exp = await self.repo.get_experiment(tenant_id=tenant_id, experiment_id=experiment_id)
        if not exp:
            raise EntityNotFoundException(
                f"Experiment '{experiment_id}' was not found in active tenant."
            )
        return exp

    async def list_experiments(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[ExperimentRecord]:
        return await self.repo.list_experiments(tenant_id=tenant_id, project_id=project_id)

    async def list_runs(
        self,
        tenant_id: UUID,
        experiment_id: Optional[UUID] = None,
        sandbox_id: Optional[UUID] = None,
    ) -> List[ExperimentRunRecord]:
        return await self.repo.list_runs(
            tenant_id=tenant_id,
            experiment_id=experiment_id,
            sandbox_id=sandbox_id,
        )

    @staticmethod
    def _build_toxic_request(
        fault_type: ExperimentFaultType,
        config: ExperimentConfiguration,
        toxic_name: str,
    ) -> Optional[ToxicCreateRequest]:
        if fault_type == ExperimentFaultType.BASELINE:
            return None

        if fault_type == ExperimentFaultType.LATENCY:
            return ToxicCreateRequest(
                name=toxic_name,
                type=ToxicType.LATENCY,
                stream=StreamDirection(config.stream),
                toxicity=config.toxicity,
                attributes={
                    "latency": config.latency_ms if config.latency_ms is not None else 0,
                    "jitter": config.jitter_ms,
                },
            )

        if fault_type == ExperimentFaultType.CONNECTION_FAILURE:
            if config.failure_mode == ConnectionFailureMode.TIMEOUT:
                return ToxicCreateRequest(
                    name=toxic_name,
                    type=ToxicType.TIMEOUT,
                    stream=StreamDirection(config.stream),
                    toxicity=config.toxicity,
                    attributes={"timeout": config.timeout_ms},
                )
            return ToxicCreateRequest(
                name=toxic_name,
                type=ToxicType.RESET_PEER,
                stream=StreamDirection(config.stream),
                toxicity=config.toxicity,
                attributes={"timeout": config.timeout_ms},
            )

        raise ExperimentStateError(f"Unsupported fault type '{fault_type}'.")

    async def _run_data_plane_probes(
        self,
        fault_type: ExperimentFaultType,
        proxy_id: UUID,
        toxiproxy_name: str,
        listen_port: int,
        config: ExperimentConfiguration,
    ) -> ExperimentTelemetrySnapshot:
        target_url = f"http://{self._data_plane_host}:{listen_port}{config.probe_path}"
        latencies_ms: List[float] = []
        success_count = 0
        failure_count = 0
        sample_errors: List[str] = []

        client_kwargs: Dict[str, Any] = {
            "timeout": httpx.Timeout(config.probe_timeout_seconds),
        }
        if self._probe_transport is not None:
            client_kwargs["transport"] = self._probe_transport

        async with httpx.AsyncClient(**client_kwargs) as client:
            for idx in range(config.probe_count):
                start = time.perf_counter()
                try:
                    resp = await client.get(
                        target_url,
                        headers={"X-Request-ID": f"chaos-probe-{idx}"},
                    )
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    latencies_ms.append(elapsed_ms)
                    if 200 <= resp.status_code < 400:
                        success_count += 1
                    else:
                        failure_count += 1
                        if len(sample_errors) < 5:
                            sample_errors.append(f"HTTP {resp.status_code}")
                except Exception as exc:
                    elapsed_ms = (time.perf_counter() - start) * 1000.0
                    latencies_ms.append(elapsed_ms)
                    failure_count += 1
                    if len(sample_errors) < 5:
                        sample_errors.append(f"{type(exc).__name__}: {str(exc)[:120]}")

        sorted_lat = sorted(latencies_ms)
        total = config.probe_count
        mean_ms = round(sum(sorted_lat) / len(sorted_lat), 3) if sorted_lat else 0.0

        return ExperimentTelemetrySnapshot(
            fault_type=fault_type,
            proxy_id=proxy_id,
            toxiproxy_name=toxiproxy_name,
            target_url=target_url,
            requests_total=total,
            success_count=success_count,
            failure_count=failure_count,
            error_rate=round(failure_count / total, 4) if total else 0.0,
            min_ms=round(sorted_lat[0], 3) if sorted_lat else 0.0,
            mean_ms=mean_ms,
            p50_ms=_percentile(sorted_lat, 50.0),
            p95_ms=_percentile(sorted_lat, 95.0),
            p99_ms=_percentile(sorted_lat, 99.0),
            max_ms=round(sorted_lat[-1], 3) if sorted_lat else 0.0,
            sample_errors=sample_errors,
        )

    async def run_experiment(
        self,
        experiment_id: UUID,
        request: ExperimentRunRequest,
        tenant_id: UUID,
        user_id: UUID,
    ) -> ExperimentRunRecord:
        experiment = await self.get_experiment(tenant_id=tenant_id, experiment_id=experiment_id)
        config = ExperimentConfiguration.model_validate(experiment.configuration)
        target_proxy_id = request.proxy_id or config.proxy_id

        proxy = await self.proxy_service.get_proxy(tenant_id=tenant_id, proxy_id=target_proxy_id)
        if proxy.status != ProxyLifecycleState.ACTIVE:
            raise ExperimentStateError(
                f"Target proxy '{proxy.name}' is in state '{proxy.status.value}' and not ACTIVE."
            )

        active_run = await self.repo.get_active_run_for_proxy(
            tenant_id=tenant_id, proxy_id=proxy.id
        )
        if active_run:
            raise ExperimentConflictError(
                f"Another experiment run '{active_run.id}' is already RUNNING on proxy '{proxy.name}'."
            )

        run_id = uuid4()
        toxic_name = (
            f"exp-{experiment.fault_type.value}-{run_id.hex[:8]}"
            if experiment.fault_type != ExperimentFaultType.BASELINE
            else None
        )
        now = datetime.now(timezone.utc)
        run = ExperimentRunRecord(
            id=run_id,
            tenant_id=tenant_id,
            experiment_id=experiment.id,
            sandbox_id=request.sandbox_id or proxy.sandbox_id,
            proxy_id=proxy.id,
            triggered_by_user_id=user_id,
            status=ExperimentRunStatus.RUNNING,
            active_toxic_name=toxic_name,
            started_at=now,
            created_at=now,
            updated_at=now,
        )
        try:
            run = await self.repo.create_run(tenant_id=tenant_id, run=run)
        except DuplicateEntityException as exc:
            raise ExperimentConflictError(str(exc)) from exc
        reliability_metrics.inc("experiments_started")

        toxic_req = (
            self._build_toxic_request(experiment.fault_type, config, toxic_name)
            if toxic_name
            else None
        )

        if toxic_req is not None:
            try:
                await self.proxy_service.add_toxic(
                    tenant_id=tenant_id,
                    user_id=user_id,
                    proxy_id=proxy.id,
                    request=toxic_req,
                )
                reliability_metrics.inc("toxics_injected")
            except Exception as exc:
                run.status = ExperimentRunStatus.FAILED
                run.active_toxic_name = None
                run.completed_at = datetime.now(timezone.utc)
                run.updated_at = run.completed_at
                run.failure_reason = str(exc)[:500]
                await self.repo.update_run(tenant_id, run)
                reliability_metrics.inc("experiments_failed")
                await self._audit(
                    tenant_id,
                    user_id,
                    "EXPERIMENT_RUN_FAILED",
                    run.id,
                    {"experiment_id": str(experiment.id), "error": run.failure_reason},
                )
                raise

        probe_error: Optional[Exception] = None
        try:
            if request.execute_probes:
                snapshot = await self._run_data_plane_probes(
                    fault_type=experiment.fault_type,
                    proxy_id=proxy.id,
                    toxiproxy_name=proxy.toxiproxy_name,
                    listen_port=proxy.listen_port,
                    config=config,
                )
                run.telemetry_snapshot = snapshot.model_dump(mode="json")
        except Exception as exc:
            probe_error = exc
        finally:
            if (request.auto_cleanup_toxic or probe_error is not None) and toxic_name is not None:
                try:
                    await self.proxy_service.delete_toxic(
                        tenant_id=tenant_id,
                        user_id=user_id,
                        proxy_id=proxy.id,
                        toxic_name=toxic_name,
                    )
                    run.active_toxic_name = None
                    reliability_metrics.inc("toxics_revoked")
                except Exception as cleanup_exc:
                    reliability_metrics.inc("cleanup_failures")
                    logger.warning(
                        "Failed to cleanup toxic %s on run %s: %s",
                        toxic_name,
                        run.id,
                        cleanup_exc,
                    )

        if probe_error is not None:
            run.status = ExperimentRunStatus.FAILED
            run.completed_at = datetime.now(timezone.utc)
            run.updated_at = run.completed_at
            run.failure_reason = str(probe_error)[:500]
            await self.repo.update_run(tenant_id, run)
            reliability_metrics.inc("experiments_failed")
            await self._audit(
                tenant_id,
                user_id,
                "EXPERIMENT_RUN_FAILED",
                run.id,
                {"experiment_id": str(experiment.id), "error": run.failure_reason},
            )
            raise probe_error

        if request.auto_cleanup_toxic:
            run.status = ExperimentRunStatus.COMPLETED
            run.completed_at = datetime.now(timezone.utc)
            reliability_metrics.inc("experiments_completed")
        run.updated_at = datetime.now(timezone.utc)
        run = await self.repo.update_run(tenant_id, run)

        await self._audit(
            tenant_id,
            user_id,
            "EXPERIMENT_RUN_COMPLETED" if run.status == ExperimentRunStatus.COMPLETED else "EXPERIMENT_RUN_STARTED",
            run.id,
            {
                "experiment_id": str(experiment.id),
                "fault_type": experiment.fault_type.value,
                "proxy_id": str(proxy.id),
                "status": run.status.value,
            },
        )
        return run

    async def stop_experiment(
        self,
        experiment_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
        run_id: Optional[UUID] = None,
    ) -> ExperimentStopResponse:
        await self.get_experiment(tenant_id=tenant_id, experiment_id=experiment_id)
        runs = await self.repo.list_runs(tenant_id=tenant_id, experiment_id=experiment_id)

        target_run: Optional[ExperimentRunRecord] = None
        if run_id is not None:
            target_run = next((r for r in runs if r.id == run_id), None)
        else:
            target_run = next((r for r in runs if r.status == ExperimentRunStatus.RUNNING), None)

        if not target_run:
            raise EntityNotFoundException(
                f"No active RUNNING run found for experiment '{experiment_id}'."
            )

        revoked_name = target_run.active_toxic_name
        if revoked_name and target_run.proxy_id is not None:
            await self.proxy_service.delete_toxic(
                tenant_id=tenant_id,
                user_id=user_id,
                proxy_id=target_run.proxy_id,
                toxic_name=revoked_name,
            )
            reliability_metrics.inc("toxics_revoked")

        now = datetime.now(timezone.utc)
        target_run.status = ExperimentRunStatus.ABORTED
        target_run.active_toxic_name = None
        target_run.completed_at = now
        target_run.updated_at = now
        await self.repo.update_run(tenant_id, target_run)
        reliability_metrics.inc("experiments_aborted")

        await self._audit(
            tenant_id,
            user_id,
            "EXPERIMENT_RUN_ABORTED",
            target_run.id,
            {
                "experiment_id": str(experiment_id),
                "revoked_toxic_name": revoked_name,
            },
        )

        return ExperimentStopResponse(
            run_id=target_run.id,
            experiment_id=experiment_id,
            status=ExperimentRunStatus.ABORTED,
            revoked_toxic_name=revoked_name,
            message="All injected faults revoked. Proxy restored to steady state.",
            completed_at=now,
        )

    async def recover_stale_runs(self, max_age_seconds: int = 300) -> Dict[str, int]:
        """Idempotently recovers stale RUNNING experiment runs after crash/restart or timeout."""
        stale_runs = await self.repo.list_stale_running_runs(max_age_seconds=max_age_seconds)
        recovered = 0
        failed_cleanup = 0

        for run in stale_runs:
            if run.active_toxic_name and run.proxy_id is not None:
                try:
                    await self.proxy_service.delete_toxic(
                        tenant_id=run.tenant_id,
                        user_id=run.triggered_by_user_id or run.tenant_id,
                        proxy_id=run.proxy_id,
                        toxic_name=run.active_toxic_name,
                    )
                    reliability_metrics.inc("toxics_revoked")
                except EntityNotFoundException:
                    pass
                except Exception as exc:
                    failed_cleanup += 1
                    reliability_metrics.inc("cleanup_failures")
                    logger.warning("Stale run %s toxic cleanup failed: %s", run.id, exc)

            now = datetime.now(timezone.utc)
            run.status = ExperimentRunStatus.FAILED
            run.active_toxic_name = None
            run.completed_at = now
            run.updated_at = now
            run.failure_reason = f"Recovered stale RUNNING run exceeding {max_age_seconds}s."
            await self.repo.update_run(run.tenant_id, run)
            await self._audit(
                run.tenant_id,
                run.triggered_by_user_id,
                "EXPERIMENT_RUN_RECOVERED",
                run.id,
                {"experiment_id": str(run.experiment_id), "max_age_seconds": max_age_seconds},
            )
            recovered += 1
            reliability_metrics.inc("experiments_recovered")
            reliability_metrics.inc("stale_runs_recovered")

        return {"recovered_runs": recovered, "cleanup_failures": failed_cleanup}

    async def generate_run_postmortem(
        self,
        experiment_id: UUID,
        run_id: UUID,
        tenant_id: UUID,
        user_id: UUID,
    ) -> Dict[str, Any]:
        """Generates an evidence-grounded AI postmortem explanation from real experiment run telemetry."""
        from backend.app.domains.postmortem.llm_client import llm_synthesis_service
        from backend.app.domains.rca.models import (
            ConfidenceClassification,
            RCAAnalysis,
            RCAAnalysisStatus,
            RCACandidate,
            RCAEvidence,
            RCAEvidenceType,
            RCAFactor,
            RCAFactorType,
        )

        experiment = await self.get_experiment(tenant_id=tenant_id, experiment_id=experiment_id)
        run = await self.repo.get_run(tenant_id=tenant_id, run_id=run_id)
        if not run or run.experiment_id != experiment.id:
            raise EntityNotFoundException(
                f"Experiment run '{run_id}' not found for experiment '{experiment_id}'."
            )

        snap = run.telemetry_snapshot or {}
        target_name = snap.get("toxiproxy_name") or experiment.name
        error_rate = float(snap.get("error_rate", 0.0))
        p95_ms = float(snap.get("p95_ms", 0.0))
        requests_total = int(snap.get("requests_total", 0))
        failure_count = int(snap.get("failure_count", 0))

        ev_id = f"ev-{run.id.hex[:8]}"
        evidence_obj = RCAEvidence(
            evidence_id=ev_id,
            evidence_type=RCAEvidenceType.CHAOS_FAULT_INJECTION,
            service_id=target_name,
            timestamp=run.completed_at or run.started_at or datetime.now(timezone.utc),
            source_reference=f"toxiproxy:{target_name}",
            details={
                "fault_type": experiment.fault_type.value,
                "error_rate": error_rate,
                "p95_ms": p95_ms,
                "requests_total": requests_total,
                "failure_count": failure_count,
            },
        )

        score = 92.0 if (failure_count > 0 or p95_ms >= 100.0) else 75.0
        factor = RCAFactor(
            factor_type=RCAFactorType.EXPERIMENT_ALIGNMENT,
            raw_value=p95_ms if experiment.fault_type == ExperimentFaultType.LATENCY else error_rate,
            normalized_score=score / 100.0,
            weight=1.0,
            weighted_score=score,
            explanation=(
                f"Measured {requests_total} probes under '{experiment.fault_type.value}': "
                f"failure_count={failure_count}, error_rate={error_rate}, p95_ms={p95_ms}."
            ),
            evidence_ids=[ev_id],
        )
        candidate = RCACandidate(
            service_id=target_name,
            service_name=target_name,
            score=score,
            confidence=ConfidenceClassification.HIGH if score >= 85.0 else ConfidenceClassification.MEDIUM,
            is_primary_cause=True,
            factors=[factor],
            supporting_evidence=[ev_id],
            recommended_actions=[
                "Verify client timeout and retry budgets against injected fault profile.",
            ],
        )
        analysis = RCAAnalysis(
            incident_id=run.id,
            tenant_id=tenant_id,
            project_id=experiment.project_id,
            sandbox_id=run.sandbox_id or experiment.id,
            status=RCAAnalysisStatus.COMPLETED,
            candidates=[candidate],
            primary_root_cause=candidate,
            evidence_items=[evidence_obj],
            timeline_summary=[factor.explanation],
        )
        incident_metadata = {
            "title": f"Chaos Experiment Postmortem: {experiment.name}",
            "severity": "HIGH" if error_rate > 0 else "MEDIUM",
            "affected_services": [target_name],
            "experiment_id": str(experiment.id),
            "run_id": str(run.id),
        }

        explanation = llm_synthesis_service.generate_explanation(analysis, incident_metadata)
        await self._audit(
            tenant_id,
            user_id,
            "EXPERIMENT_POSTMORTEM_GENERATED",
            run.id,
            {
                "experiment_id": str(experiment.id),
                "provider": explanation.provider,
                "is_deterministic_fallback": explanation.is_deterministic_fallback,
            },
        )
        return {
            "experiment_id": str(experiment.id),
            "run_id": str(run.id),
            "fault_type": experiment.fault_type.value,
            "telemetry_snapshot": snap,
            "explanation": explanation.model_dump(mode="json"),
        }
