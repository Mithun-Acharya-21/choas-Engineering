"""SQLAlchemy models for tenant-scoped chaos experiments and experiment runs."""

import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from sqlalchemy import DateTime, ForeignKey, Index, Integer, JSON, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin

JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


class ExperimentModel(Base, TimestampMixin):
    """Reusable tenant-scoped chaos experiment specification."""

    __tablename__ = "experiments"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    project_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        index=True,
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    fault_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    configuration: Mapped[Dict[str, Any]] = mapped_column(JSON_TYPE, default=dict, nullable=False)
    duration_seconds: Mapped[int] = mapped_column(Integer, default=60, nullable=False)

    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="experiments")
    runs: Mapped[List["ExperimentRunModel"]] = relationship(
        "ExperimentRunModel",
        back_populates="experiment",
        cascade="all, delete-orphan",
    )


class ExperimentRunModel(Base, TimestampMixin):
    """Execution record for a chaos experiment against a tenant-owned Toxiproxy proxy."""

    __tablename__ = "experiment_runs"
    __table_args__ = (
        Index(
            "uq_experiment_runs_active_proxy",
            "tenant_id",
            "proxy_id",
            unique=True,
            postgresql_where=text("status = 'RUNNING' AND proxy_id IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    experiment_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("experiments.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    sandbox_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sandboxes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    proxy_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("toxiproxy_proxies.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    triggered_by_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    status: Mapped[str] = mapped_column(String(32), index=True, default="PENDING", nullable=False)
    active_toxic_name: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    failure_reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    telemetry_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=True)

    # Relationships
    experiment: Mapped["ExperimentModel"] = relationship("ExperimentModel", back_populates="runs")
