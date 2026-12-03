"""SQLAlchemy model for database-backed transactional idempotency records."""

import uuid
from typing import Any, Dict, Optional
from sqlalchemy import ForeignKey, JSON, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column

from backend.app.db.base import Base, TimestampMixin

JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


class IdempotencyRecordModel(Base, TimestampMixin):
    """Stores request fingerprints to guarantee safe at-most-once execution across replicas."""
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("tenant_id", "idempotency_key", name="uq_tenant_idempotency_key"),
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
    idempotency_key: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 hash of payload
    resource_id: Mapped[Optional[uuid.UUID]] = mapped_column(PG_UUID(as_uuid=True), nullable=True)
    execution_status: Mapped[str] = mapped_column(String(32), default="STARTED", nullable=False)  # STARTED, COMPLETED, FAILED
    response_payload: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSON_TYPE, nullable=True)
