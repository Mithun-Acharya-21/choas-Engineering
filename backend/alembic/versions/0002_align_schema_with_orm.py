"""Align PostgreSQL schema with SQLAlchemy ORM models

Revision ID: 0002
Revises: 0001
Create Date: 2026-11-28 23:05:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Tenants: add tier and widen name to String(255)
    op.add_column(
        "tenants",
        sa.Column(
            "tier",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'standard'"),
        ),
    )
    op.alter_column(
        "tenants",
        "name",
        existing_type=sa.String(length=128),
        type_=sa.String(length=255),
        existing_nullable=False,
    )

    # 2. Users: rename name -> full_name (widening to 255, nullable=True) and add nullable hashed_password
    op.alter_column(
        "users",
        "name",
        new_column_name="full_name",
        existing_type=sa.String(length=128),
        type_=sa.String(length=255),
        existing_nullable=False,
        nullable=True,
    )
    op.add_column(
        "users",
        sa.Column("hashed_password", sa.String(length=255), nullable=True),
    )

    # 3. Tenant Memberships: add status and align index names with ORM metadata
    op.add_column(
        "tenant_memberships",
        sa.Column(
            "status",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'active'"),
        ),
    )
    op.drop_index("ix_memberships_tenant_id", table_name="tenant_memberships")
    op.drop_index("ix_memberships_user_id", table_name="tenant_memberships")
    op.create_index("ix_tenant_memberships_tenant_id", "tenant_memberships", ["tenant_id"])
    op.create_index("ix_tenant_memberships_user_id", "tenant_memberships", ["user_id"])

    # 4. Sandboxes: widen k8s_namespace, align JSONB types and indexes
    op.alter_column(
        "sandboxes",
        "k8s_namespace",
        existing_type=sa.String(length=63),
        type_=sa.String(length=64),
        existing_nullable=False,
    )
    op.alter_column(
        "sandboxes",
        "resource_profile",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="resource_profile::jsonb",
        existing_nullable=False,
    )
    op.alter_column(
        "sandboxes",
        "workloads",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="workloads::jsonb",
        existing_nullable=False,
    )
    op.drop_index("ix_sandboxes_tenant_project", table_name="sandboxes")
    op.drop_index("ix_sandboxes_tenant_status", table_name="sandboxes")
    op.create_index("ix_sandboxes_idempotency_key", "sandboxes", ["idempotency_key"])

    # 5. Topologies: widen name, align JSONB types and indexes
    op.alter_column(
        "topologies",
        "name",
        existing_type=sa.String(length=64),
        type_=sa.String(length=128),
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "nodes",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="nodes::jsonb",
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "edges",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="edges::jsonb",
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "groups",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="groups::jsonb",
        existing_nullable=False,
    )
    op.drop_index("ix_topologies_tenant_project", table_name="topologies")

    # 6. Topology Versions: align JSONB types
    op.alter_column(
        "topology_versions",
        "nodes",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="nodes::jsonb",
        existing_nullable=False,
    )
    op.alter_column(
        "topology_versions",
        "edges",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="edges::jsonb",
        existing_nullable=False,
    )
    op.alter_column(
        "topology_versions",
        "groups",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="groups::jsonb",
        existing_nullable=False,
    )

    # 7. Idempotency Records: align JSONB type
    op.alter_column(
        "idempotency_records",
        "response_payload",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="response_payload::jsonb",
        existing_nullable=True,
    )

    # 8. Audit Logs: align JSONB type and indexes
    op.alter_column(
        "audit_logs",
        "details",
        existing_type=sa.JSON(),
        type_=postgresql.JSONB(astext_type=sa.Text()),
        postgresql_using="details::jsonb",
        existing_nullable=False,
    )
    op.drop_index("ix_audit_logs_user_id", table_name="audit_logs")


def downgrade() -> None:
    # NOTE: Downgrading drops newly added columns (tenants.tier, tenant_memberships.status,
    # users.hashed_password) and reverts JSONB -> JSON. Only execute on non-production/disposable DBs.
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.alter_column(
        "audit_logs",
        "details",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="details::json",
        existing_nullable=False,
    )

    op.alter_column(
        "idempotency_records",
        "response_payload",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="response_payload::json",
        existing_nullable=True,
    )

    op.alter_column(
        "topology_versions",
        "groups",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="groups::json",
        existing_nullable=False,
    )
    op.alter_column(
        "topology_versions",
        "edges",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="edges::json",
        existing_nullable=False,
    )
    op.alter_column(
        "topology_versions",
        "nodes",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="nodes::json",
        existing_nullable=False,
    )

    op.create_index("ix_topologies_tenant_project", "topologies", ["tenant_id", "project_id"])
    op.alter_column(
        "topologies",
        "groups",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="groups::json",
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "edges",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="edges::json",
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "nodes",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="nodes::json",
        existing_nullable=False,
    )
    op.alter_column(
        "topologies",
        "name",
        existing_type=sa.String(length=128),
        type_=sa.String(length=64),
        existing_nullable=False,
    )

    op.drop_index("ix_sandboxes_idempotency_key", table_name="sandboxes")
    op.create_index("ix_sandboxes_tenant_status", "sandboxes", ["tenant_id", "status"])
    op.create_index("ix_sandboxes_tenant_project", "sandboxes", ["tenant_id", "project_id"])
    op.alter_column(
        "sandboxes",
        "workloads",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="workloads::json",
        existing_nullable=False,
    )
    op.alter_column(
        "sandboxes",
        "resource_profile",
        existing_type=postgresql.JSONB(astext_type=sa.Text()),
        type_=sa.JSON(),
        postgresql_using="resource_profile::json",
        existing_nullable=False,
    )
    op.alter_column(
        "sandboxes",
        "k8s_namespace",
        existing_type=sa.String(length=64),
        type_=sa.String(length=63),
        existing_nullable=False,
    )

    op.drop_index("ix_tenant_memberships_user_id", table_name="tenant_memberships")
    op.drop_index("ix_tenant_memberships_tenant_id", table_name="tenant_memberships")
    op.create_index("ix_memberships_user_id", "tenant_memberships", ["user_id"])
    op.create_index("ix_memberships_tenant_id", "tenant_memberships", ["tenant_id"])
    op.drop_column("tenant_memberships", "status")

    op.drop_column("users", "hashed_password")
    op.alter_column(
        "users",
        "full_name",
        new_column_name="name",
        existing_type=sa.String(length=255),
        type_=sa.String(length=128),
        existing_nullable=True,
        nullable=False,
    )

    op.alter_column(
        "tenants",
        "name",
        existing_type=sa.String(length=255),
        type_=sa.String(length=128),
        existing_nullable=False,
    )
    op.drop_column("tenants", "tier")
