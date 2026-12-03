"""Add partial unique index for active experiment runs per proxy

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-03 09:25:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_experiment_runs_active_proxy",
        "experiment_runs",
        ["tenant_id", "proxy_id"],
        unique=True,
        postgresql_where=sa.text("status = 'RUNNING' AND proxy_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_experiment_runs_active_proxy", table_name="experiment_runs")
