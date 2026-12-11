"""cache DOI lookup results

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-11 15:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "doi_lookup_cache",
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("query_key", sa.CHAR(64), nullable=False),
        sa.Column("doi", sa.String(255), nullable=True),
        sa.Column("looked_up_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("source", "query_key"),
    )


def downgrade() -> None:
    op.drop_table("doi_lookup_cache")
