"""cache formatted citations

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-25 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "citation_cache",
        sa.Column("doi", sa.String(255), nullable=False),
        sa.Column("style", sa.String(32), nullable=False),
        sa.Column("citation", sa.Text(), nullable=True),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("doi", "style"),
    )


def downgrade() -> None:
    op.drop_table("citation_cache")
