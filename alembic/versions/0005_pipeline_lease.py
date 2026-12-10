"""partial unique index for the pipeline lease

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-10 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_INDEX = "uq_pipeline_runs_active_lease"
_WHERE = "stage = 'lease' AND finished_at IS NULL"


def upgrade() -> None:
    op.create_index(
        _INDEX,
        "pipeline_runs",
        ["stage"],
        unique=True,
        sqlite_where=sa.text(_WHERE),
        postgresql_where=sa.text(_WHERE),
    )


def downgrade() -> None:
    op.drop_index(_INDEX, table_name="pipeline_runs")
