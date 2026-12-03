"""SQLAlchemy model for tenant-scoped Toxiproxy proxy ownership and lifecycle."""

import uuid
from datetime import datetime
from typing import Any, Dict, Optional
from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB, UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin

JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


class ToxiproxyProxyModel(Base, TimestampMixin):
    """Persistent ownership and lifecycle record for a tenant-scoped Toxiproxy proxy."""

    __tablename__ = "toxiproxy_proxies"
    __table_args__ = (
        UniqueConstraint("toxiproxy_name", name="uq_toxiproxy_proxies_toxiproxy_name"),
        Index(
            "uq_toxiproxy_proxies_tenant_active_name",
            "tenant_id",
            "name",
            unique=True,
            postgresql_where=text("status != 'DELETED'"),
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
    sandbox_id: Mapped[Optional[uuid.UUID]] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("sandboxes.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    toxiproxy_name: Mapped[str] = mapped_column(
        String(128),
        unique=True,
        index=True,
        nullable=False,
    )
    listen_host: Mapped[str] = mapped_column(String(128), default="0.0.0.0", nullable=False)
    listen_port: Mapped[int] = mapped_column(Integer, nullable=False)
    upstream_host: Mapped[str] = mapped_column(String(255), nullable=False)
    upstream_port: Mapped[int] = mapped_column(Integer, nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    status: Mapped[str] = mapped_column(String(32), index=True, default="CREATING", nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), index=True, nullable=True)
    config_metadata: Mapped[Dict[str, Any]] = mapped_column(JSON_TYPE, default=dict, nullable=False)
    error_summary: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    deleted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="proxies")
