"""Experiment and experiment-run repository interfaces, PostgreSQL and in-memory implementations."""

from abc import abstractmethod
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple
from uuid import UUID
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from backend.app.db.models.experiment import ExperimentModel, ExperimentRunModel
from backend.app.db.models.idempotency import IdempotencyRecordModel
from backend.app.domains.experiment.models import (
    ExperimentFaultType,
    ExperimentRecord,
    ExperimentRunRecord,
    ExperimentRunStatus,
)
from backend.app.repositories.base import (
    DuplicateEntityException,
    EntityNotFoundException,
    IdempotencyConflictException,
    IRepository,
)


class IExperimentRepository(IRepository[ExperimentRecord]):
    """Abstract interface for tenant-scoped chaos experiment persistence."""

    @abstractmethod
    async def create_experiment(
        self, tenant_id: UUID, record: ExperimentRecord
    ) -> ExperimentRecord:
        pass

    @abstractmethod
    async def check_and_create_experiment_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        record: ExperimentRecord,
    ) -> Tuple[ExperimentRecord, bool]:
        pass

    @abstractmethod
    async def get_experiment(
        self, tenant_id: UUID, experiment_id: UUID
    ) -> Optional[ExperimentRecord]:
        pass

    @abstractmethod
    async def list_experiments(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[ExperimentRecord]:
        pass

    @abstractmethod
    async def create_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        pass

    @abstractmethod
    async def get_run(
        self, tenant_id: UUID, run_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        pass

    @abstractmethod
    async def list_runs(
        self,
        tenant_id: UUID,
        experiment_id: Optional[UUID] = None,
        sandbox_id: Optional[UUID] = None,
    ) -> List[ExperimentRunRecord]:
        pass

    @abstractmethod
    async def get_active_run_for_proxy(
        self, tenant_id: UUID, proxy_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        pass

    @abstractmethod
    async def list_stale_running_runs(
        self, max_age_seconds: int = 300
    ) -> List[ExperimentRunRecord]:
        pass

    @abstractmethod
    async def update_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        pass


class PostgresExperimentRepository(IExperimentRepository):
    """SQLAlchemy 2.0 async PostgreSQL implementation for experiments and runs."""

    def __init__(self, session: AsyncSession):
        self.session = session

    @staticmethod
    def _exp_to_domain(m: ExperimentModel) -> ExperimentRecord:
        return ExperimentRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            project_id=m.project_id,
            name=m.name,
            description=m.description,
            fault_type=ExperimentFaultType(m.fault_type),
            duration_seconds=m.duration_seconds,
            configuration=m.configuration or {},
            created_at=m.created_at,
            updated_at=m.updated_at,
        )

    @staticmethod
    def _exp_from_domain(r: ExperimentRecord) -> ExperimentModel:
        return ExperimentModel(
            id=r.id,
            tenant_id=r.tenant_id,
            project_id=r.project_id,
            name=r.name,
            description=r.description,
            fault_type=(
                r.fault_type.value
                if isinstance(r.fault_type, ExperimentFaultType)
                else str(r.fault_type)
            ),
            duration_seconds=r.duration_seconds,
            configuration=r.configuration,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    @staticmethod
    def _run_to_domain(m: ExperimentRunModel) -> ExperimentRunRecord:
        return ExperimentRunRecord(
            id=m.id,
            tenant_id=m.tenant_id,
            experiment_id=m.experiment_id,
            sandbox_id=m.sandbox_id,
            proxy_id=m.proxy_id,
            triggered_by_user_id=m.triggered_by_user_id,
            status=ExperimentRunStatus(m.status),
            active_toxic_name=m.active_toxic_name,
            started_at=m.started_at,
            completed_at=m.completed_at,
            failure_reason=m.failure_reason,
            telemetry_snapshot=m.telemetry_snapshot,
            created_at=m.created_at,
            updated_at=m.updated_at,
        )

    @staticmethod
    def _run_from_domain(r: ExperimentRunRecord) -> ExperimentRunModel:
        return ExperimentRunModel(
            id=r.id,
            tenant_id=r.tenant_id,
            experiment_id=r.experiment_id,
            sandbox_id=r.sandbox_id,
            proxy_id=r.proxy_id,
            triggered_by_user_id=r.triggered_by_user_id,
            status=(
                r.status.value if isinstance(r.status, ExperimentRunStatus) else str(r.status)
            ),
            active_toxic_name=r.active_toxic_name,
            started_at=r.started_at,
            completed_at=r.completed_at,
            failure_reason=r.failure_reason,
            telemetry_snapshot=r.telemetry_snapshot,
            created_at=r.created_at,
            updated_at=r.updated_at,
        )

    async def create_experiment(
        self, tenant_id: UUID, record: ExperimentRecord
    ) -> ExperimentRecord:
        record.tenant_id = tenant_id
        model = self._exp_from_domain(record)
        self.session.add(model)
        await self.session.flush()
        return self._exp_to_domain(model)

    async def check_and_create_experiment_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        record: ExperimentRecord,
    ) -> Tuple[ExperimentRecord, bool]:
        stmt = select(IdempotencyRecordModel).where(
            IdempotencyRecordModel.tenant_id == tenant_id,
            IdempotencyRecordModel.idempotency_key == idempotency_key,
        )
        existing_idemp = (await self.session.execute(stmt)).scalar_one_or_none()
        if existing_idemp:
            if existing_idemp.request_hash != request_hash:
                raise IdempotencyConflictException(
                    f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                )
            if existing_idemp.resource_id:
                existing_exp = await self.get_experiment(tenant_id, existing_idemp.resource_id)
                if existing_exp:
                    return (existing_exp, True)

        try:
            async with self.session.begin_nested():
                self.session.add(
                    IdempotencyRecordModel(
                        tenant_id=tenant_id,
                        idempotency_key=idempotency_key,
                        request_hash=request_hash,
                        resource_id=record.id,
                        execution_status="STARTED",
                        response_payload={"experiment_id": str(record.id)},
                    )
                )
                record.tenant_id = tenant_id
                model = self._exp_from_domain(record)
                self.session.add(model)
                await self.session.flush()
            return (self._exp_to_domain(model), False)
        except IntegrityError:
            existing_idemp = (await self.session.execute(stmt)).scalar_one_or_none()
            if existing_idemp:
                if existing_idemp.request_hash != request_hash:
                    raise IdempotencyConflictException(
                        f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                    )
                if existing_idemp.resource_id:
                    existing_exp = await self.get_experiment(tenant_id, existing_idemp.resource_id)
                    if existing_exp:
                        return (existing_exp, True)
            raise

    async def get_experiment(
        self, tenant_id: UUID, experiment_id: UUID
    ) -> Optional[ExperimentRecord]:
        stmt = select(ExperimentModel).where(
            ExperimentModel.tenant_id == tenant_id,
            ExperimentModel.id == experiment_id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._exp_to_domain(model) if model else None

    async def list_experiments(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[ExperimentRecord]:
        stmt = select(ExperimentModel).where(ExperimentModel.tenant_id == tenant_id)
        if project_id is not None:
            stmt = stmt.where(ExperimentModel.project_id == project_id)
        stmt = stmt.order_by(ExperimentModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._exp_to_domain(m) for m in result.scalars().all()]

    async def create_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        run.tenant_id = tenant_id
        model = self._run_from_domain(run)
        try:
            async with self.session.begin_nested():
                self.session.add(model)
                await self.session.flush()
            return self._run_to_domain(model)
        except IntegrityError as exc:
            raise DuplicateEntityException(
                f"Another experiment run is already RUNNING on proxy '{run.proxy_id}'."
            ) from exc

    async def get_run(
        self, tenant_id: UUID, run_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        stmt = select(ExperimentRunModel).where(
            ExperimentRunModel.tenant_id == tenant_id,
            ExperimentRunModel.id == run_id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        return self._run_to_domain(model) if model else None

    async def list_runs(
        self,
        tenant_id: UUID,
        experiment_id: Optional[UUID] = None,
        sandbox_id: Optional[UUID] = None,
    ) -> List[ExperimentRunRecord]:
        stmt = select(ExperimentRunModel).where(ExperimentRunModel.tenant_id == tenant_id)
        if experiment_id is not None:
            stmt = stmt.where(ExperimentRunModel.experiment_id == experiment_id)
        if sandbox_id is not None:
            stmt = stmt.where(ExperimentRunModel.sandbox_id == sandbox_id)
        stmt = stmt.order_by(ExperimentRunModel.created_at.desc())
        result = await self.session.execute(stmt)
        return [self._run_to_domain(m) for m in result.scalars().all()]

    async def get_active_run_for_proxy(
        self, tenant_id: UUID, proxy_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        stmt = select(ExperimentRunModel).where(
            ExperimentRunModel.tenant_id == tenant_id,
            ExperimentRunModel.proxy_id == proxy_id,
            ExperimentRunModel.status == ExperimentRunStatus.RUNNING.value,
        )
        result = await self.session.execute(stmt)
        model = result.scalars().first()
        return self._run_to_domain(model) if model else None

    async def list_stale_running_runs(
        self, max_age_seconds: int = 300
    ) -> List[ExperimentRunRecord]:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
        stmt = select(ExperimentRunModel).where(
            ExperimentRunModel.status == ExperimentRunStatus.RUNNING.value,
            ExperimentRunModel.started_at < cutoff,
        )
        result = await self.session.execute(stmt)
        return [self._run_to_domain(m) for m in result.scalars().all()]

    async def update_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        stmt = select(ExperimentRunModel).where(
            ExperimentRunModel.tenant_id == tenant_id,
            ExperimentRunModel.id == run.id,
        )
        result = await self.session.execute(stmt)
        model = result.scalar_one_or_none()
        if not model:
            raise EntityNotFoundException(
                f"Experiment run '{run.id}' not found in tenant '{tenant_id}'."
            )
        model.status = (
            run.status.value if isinstance(run.status, ExperimentRunStatus) else str(run.status)
        )
        model.active_toxic_name = run.active_toxic_name
        model.started_at = run.started_at
        model.completed_at = run.completed_at
        model.failure_reason = run.failure_reason
        model.telemetry_snapshot = run.telemetry_snapshot
        model.updated_at = run.updated_at
        await self.session.flush()
        return self._run_to_domain(model)


class InMemoryExperimentRepository(IExperimentRepository):
    """In-memory adapter for unit testing and explicit in-memory mode."""

    def __init__(
        self,
        experiments_store: Optional[Dict[UUID, ExperimentRecord]] = None,
        runs_store: Optional[Dict[UUID, ExperimentRunRecord]] = None,
        idempotency_store: Optional[Dict[Tuple[UUID, str], Tuple[str, UUID]]] = None,
    ):
        self._experiments: Dict[UUID, ExperimentRecord] = (
            experiments_store if experiments_store is not None else {}
        )
        self._runs: Dict[UUID, ExperimentRunRecord] = (
            runs_store if runs_store is not None else {}
        )
        self._idempotency: Dict[Tuple[UUID, str], Tuple[str, UUID]] = (
            idempotency_store if idempotency_store is not None else {}
        )

    async def create_experiment(
        self, tenant_id: UUID, record: ExperimentRecord
    ) -> ExperimentRecord:
        record.tenant_id = tenant_id
        stored = record.model_copy(deep=True)
        self._experiments[stored.id] = stored
        return stored.model_copy(deep=True)

    async def check_and_create_experiment_idempotent(
        self,
        tenant_id: UUID,
        idempotency_key: str,
        request_hash: str,
        record: ExperimentRecord,
    ) -> Tuple[ExperimentRecord, bool]:
        key = (tenant_id, idempotency_key)
        if key in self._idempotency:
            existing_hash, existing_id = self._idempotency[key]
            if existing_hash != request_hash:
                raise IdempotencyConflictException(
                    f"Idempotency key '{idempotency_key}' was previously submitted with a different payload."
                )
            existing = await self.get_experiment(tenant_id, existing_id)
            if existing:
                return (existing, True)
        created = await self.create_experiment(tenant_id, record)
        self._idempotency[key] = (request_hash, created.id)
        return (created, False)

    async def get_experiment(
        self, tenant_id: UUID, experiment_id: UUID
    ) -> Optional[ExperimentRecord]:
        rec = self._experiments.get(experiment_id)
        if rec and rec.tenant_id == tenant_id:
            return rec.model_copy(deep=True)
        return None

    async def list_experiments(
        self, tenant_id: UUID, project_id: Optional[UUID] = None
    ) -> List[ExperimentRecord]:
        items = [
            e.model_copy(deep=True)
            for e in self._experiments.values()
            if e.tenant_id == tenant_id and (project_id is None or e.project_id == project_id)
        ]
        return sorted(items, key=lambda e: e.created_at, reverse=True)

    async def create_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        if run.status == ExperimentRunStatus.RUNNING and run.proxy_id is not None:
            existing = await self.get_active_run_for_proxy(tenant_id, run.proxy_id)
            if existing is not None:
                raise DuplicateEntityException(
                    f"Another experiment run is already RUNNING on proxy '{run.proxy_id}'."
                )
        run.tenant_id = tenant_id
        stored = run.model_copy(deep=True)
        self._runs[stored.id] = stored
        return stored.model_copy(deep=True)

    async def get_run(
        self, tenant_id: UUID, run_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        rec = self._runs.get(run_id)
        if rec and rec.tenant_id == tenant_id:
            return rec.model_copy(deep=True)
        return None

    async def list_runs(
        self,
        tenant_id: UUID,
        experiment_id: Optional[UUID] = None,
        sandbox_id: Optional[UUID] = None,
    ) -> List[ExperimentRunRecord]:
        items = [
            r.model_copy(deep=True)
            for r in self._runs.values()
            if r.tenant_id == tenant_id
            and (experiment_id is None or r.experiment_id == experiment_id)
            and (sandbox_id is None or r.sandbox_id == sandbox_id)
        ]
        return sorted(items, key=lambda r: r.created_at, reverse=True)

    async def get_active_run_for_proxy(
        self, tenant_id: UUID, proxy_id: UUID
    ) -> Optional[ExperimentRunRecord]:
        for r in self._runs.values():
            if (
                r.tenant_id == tenant_id
                and r.proxy_id == proxy_id
                and r.status == ExperimentRunStatus.RUNNING
            ):
                return r.model_copy(deep=True)
        return None

    async def list_stale_running_runs(
        self, max_age_seconds: int = 300
    ) -> List[ExperimentRunRecord]:
        cutoff = datetime.now(timezone.utc) - timedelta(seconds=max_age_seconds)
        stale: List[ExperimentRunRecord] = []
        for r in self._runs.values():
            if r.status == ExperimentRunStatus.RUNNING and r.started_at is not None:
                started = (
                    r.started_at
                    if r.started_at.tzinfo is not None
                    else r.started_at.replace(tzinfo=timezone.utc)
                )
                if started < cutoff:
                    stale.append(r.model_copy(deep=True))
        return stale

    async def update_run(
        self, tenant_id: UUID, run: ExperimentRunRecord
    ) -> ExperimentRunRecord:
        existing = self._runs.get(run.id)
        if not existing or existing.tenant_id != tenant_id:
            raise EntityNotFoundException(
                f"Experiment run '{run.id}' not found in tenant '{tenant_id}'."
            )
        stored = run.model_copy(deep=True)
        self._runs[stored.id] = stored
        return stored.model_copy(deep=True)
