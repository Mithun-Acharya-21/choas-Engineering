"""SQLAlchemy models for multi-tenant identity and access management."""

import uuid
from typing import List, Optional
from sqlalchemy import Boolean, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.app.db.base import Base, TimestampMixin


class Tenant(Base, TimestampMixin):
    """Tenant organization boundary."""
    __tablename__ = "tenants"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    slug: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    tier: Mapped[str] = mapped_column(String(32), default="standard", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Relationships
    memberships: Mapped[List["TenantMembership"]] = relationship(
        "TenantMembership",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )
    sandboxes: Mapped[List["SandboxModel"]] = relationship(
        "SandboxModel",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )
    topologies: Mapped[List["TopologyModel"]] = relationship(
        "TopologyModel",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )
    proxies: Mapped[List["ToxiproxyProxyModel"]] = relationship(
        "ToxiproxyProxyModel",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )
    experiments: Mapped[List["ExperimentModel"]] = relationship(
        "ExperimentModel",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )
    projects: Mapped[List["ProjectModel"]] = relationship(
        "ProjectModel",
        back_populates="tenant",
        cascade="all, delete-orphan",
    )


class User(Base, TimestampMixin):
    """User account identity."""
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
    )
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True, nullable=False)
    hashed_password: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    full_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    # Relationships
    memberships: Mapped[List["TenantMembership"]] = relationship(
        "TenantMembership",
        back_populates="user",
        cascade="all, delete-orphan",
    )


class TenantMembership(Base, TimestampMixin):
    """Mapping between users, tenants, and roles."""
    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id", name="uq_tenant_user_membership"),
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
    user_id: Mapped[uuid.UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    role: Mapped[str] = mapped_column(String(32), default="Viewer", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="active", nullable=False)

    # Relationships
    tenant: Mapped["Tenant"] = relationship("Tenant", back_populates="memberships")
    user: Mapped["User"] = relationship("User", back_populates="memberships")
