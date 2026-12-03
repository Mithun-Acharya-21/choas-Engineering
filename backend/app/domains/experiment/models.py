"""Domain models and validation schemas for real baseline, latency, and connection-failure experiments."""

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4
from pydantic import BaseModel, Field, field_validator, model_validator

from backend.app.integrations.toxiproxy.models import StreamDirection


class ExperimentFaultType(str, Enum):
    """Supported real Toxiproxy experiment fault modes for M1B-D."""

    BASELINE = "baseline"
    LATENCY = "latency"
    CONNECTION_FAILURE = "connection_failure"


class ConnectionFailureMode(str, Enum):
    """Sub-modes for connection-failure experiments."""

    RESET_PEER = "reset_peer"
    TIMEOUT = "timeout"


class ExperimentRunStatus(str, Enum):
    """Lifecycle states for an experiment run."""

    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    ABORTED = "ABORTED"
    FAILED = "FAILED"


class ExperimentConfiguration(BaseModel):
    """Validated fault and data-plane probe configuration."""

    proxy_id: UUID
    stream: StreamDirection = StreamDirection.DOWNSTREAM
    toxicity: float = Field(default=1.0, ge=0.0, le=1.0)
    latency_ms: Optional[int] = Field(default=None, ge=0, le=60000)
    jitter_ms: int = Field(default=0, ge=0, le=30000)
    failure_mode: ConnectionFailureMode = ConnectionFailureMode.RESET_PEER
    timeout_ms: int = Field(default=0, ge=0, le=60000)
    probe_path: str = Field(default="/api/ping", min_length=1, max_length=256)
    probe_count: int = Field(default=5, ge=1, le=50)
    probe_timeout_seconds: float = Field(default=2.0, gt=0.0, le=30.0)

    @field_validator("probe_path")
    @classmethod
    def _validate_probe_path(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned.startswith("/"):
            raise ValueError("probe_path must start with '/'.")
        return cleaned


class ExperimentCreateRequest(BaseModel):
    """Request payload for creating a tenant-scoped chaos experiment specification."""

    project_id: UUID
    name: str = Field(..., min_length=1, max_length=255)
    description: Optional[str] = Field(default=None, max_length=2000)
    fault_type: ExperimentFaultType
    duration_seconds: int = Field(default=60, ge=1, le=600)
    configuration: ExperimentConfiguration

    @model_validator(mode="after")
    def _validate_fault_configuration(self) -> "ExperimentCreateRequest":
        if self.fault_type == ExperimentFaultType.LATENCY:
            if self.configuration.latency_ms is None:
                raise ValueError("latency experiment requires configuration.latency_ms >= 0.")
        return self


class ExperimentRecord(BaseModel):
    """Domain representation of a chaos experiment specification."""

    id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    project_id: UUID
    name: str
    description: Optional[str] = None
    fault_type: ExperimentFaultType
    duration_seconds: int = 60
    configuration: Dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ExperimentListResponse(BaseModel):
    """Response wrapper for listing tenant-owned experiments."""

    items: List[ExperimentRecord]
    total: int


class ExperimentRunRequest(BaseModel):
    """Request payload for executing an experiment against a tenant-owned proxy."""

    sandbox_id: Optional[UUID] = None
    proxy_id: Optional[UUID] = None
    execute_probes: bool = True
    auto_cleanup_toxic: bool = True


class ExperimentTelemetrySnapshot(BaseModel):
    """Real measured data-plane telemetry captured during an experiment run."""

    fault_type: ExperimentFaultType
    proxy_id: UUID
    toxiproxy_name: str
    target_url: str
    requests_total: int
    success_count: int
    failure_count: int
    error_rate: float
    min_ms: float
    mean_ms: float
    p50_ms: float
    p95_ms: float
    p99_ms: float
    max_ms: float
    sample_errors: List[str] = Field(default_factory=list)


class ExperimentRunRecord(BaseModel):
    """Domain representation of a chaos experiment execution run."""

    id: UUID = Field(default_factory=uuid4)
    tenant_id: UUID
    experiment_id: UUID
    sandbox_id: Optional[UUID] = None
    proxy_id: Optional[UUID] = None
    triggered_by_user_id: Optional[UUID] = None
    status: ExperimentRunStatus = ExperimentRunStatus.PENDING
    active_toxic_name: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    failure_reason: Optional[str] = None
    telemetry_snapshot: Optional[Dict[str, Any]] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ExperimentRunListResponse(BaseModel):
    """Response wrapper for listing runs of an experiment."""

    items: List[ExperimentRunRecord]
    total: int


class ExperimentStopResponse(BaseModel):
    """Response payload for stopping (kill-switching) an active experiment run."""

    run_id: UUID
    experiment_id: UUID
    status: ExperimentRunStatus
    revoked_toxic_name: Optional[str] = None
    message: str
    completed_at: datetime
