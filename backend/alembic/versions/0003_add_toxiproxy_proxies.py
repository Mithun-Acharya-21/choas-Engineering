"""Add toxiproxy_proxies table for tenant-scoped proxy ownership

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-28 23:40:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "toxiproxy_proxies",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("sandbox_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("name", sa.String(length=64), nullable=False),
        sa.Column("toxiproxy_name", sa.String(length=128), nullable=False),
        sa.Column("listen_host", sa.String(length=128), nullable=False, server_default=sa.text("'0.0.0.0'")),
        sa.Column("listen_port", sa.Integer(), nullable=False),
        sa.Column("upstream_host", sa.String(length=255), nullable=False),
        sa.Column("upstream_port", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("status", sa.String(length=32), nullable=False, server_default=sa.text("'CREATING'")),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column("config_metadata", postgresql.JSONB(astext_type=sa.Text()), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error_summary", sa.Text(), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["sandbox_id"], ["sandboxes.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("toxiproxy_name", name="uq_toxiproxy_proxies_toxiproxy_name"),
    )
    op.create_index("ix_toxiproxy_proxies_tenant_id", "toxiproxy_proxies", ["tenant_id"], unique=False)
    op.create_index("ix_toxiproxy_proxies_sandbox_id", "toxiproxy_proxies", ["sandbox_id"], unique=False)
    op.create_index("ix_toxiproxy_proxies_toxiproxy_name", "toxiproxy_proxies", ["toxiproxy_name"], unique=True)
    op.create_index("ix_toxiproxy_proxies_status", "toxiproxy_proxies", ["status"], unique=False)
    op.create_index("ix_toxiproxy_proxies_idempotency_key", "toxiproxy_proxies", ["idempotency_key"], unique=False)
    op.create_index(
        "uq_toxiproxy_proxies_tenant_active_name",
        "toxiproxy_proxies",
        ["tenant_id", "name"],
        unique=True,
        postgresql_where=sa.text("status != 'DELETED'"),
    )


def downgrade() -> None:
    op.drop_index("uq_toxiproxy_proxies_tenant_active_name", table_name="toxiproxy_proxies")
    op.drop_index("ix_toxiproxy_proxies_idempotency_key", table_name="toxiproxy_proxies")
    op.drop_index("ix_toxiproxy_proxies_status", table_name="toxiproxy_proxies")
    op.drop_index("ix_toxiproxy_proxies_toxiproxy_name", table_name="toxiproxy_proxies")
    op.drop_index("ix_toxiproxy_proxies_sandbox_id", table_name="toxiproxy_proxies")
    op.drop_index("ix_toxiproxy_proxies_tenant_id", table_name="toxiproxy_proxies")
    op.drop_table("toxiproxy_proxies")
