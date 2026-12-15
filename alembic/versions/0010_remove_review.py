"""remove the review step and give papers with nothing to send their own status

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-15 12:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CHECK = "ck_findings_gate_status"
_OLD = "gate_status IN ('ungated','auto_pass','pending_review','approved','rejected','expired')"
_NEW = "gate_status IN ('ungated','auto_pass','rejected')"


def upgrade() -> None:
    op.execute("UPDATE findings SET gate_status = 'auto_pass' WHERE gate_status = 'approved'")
    op.execute(
        "UPDATE findings SET gate_status = 'rejected', confidence = 'low' "
        "WHERE gate_status IN ('pending_review', 'expired')"
    )
    op.execute(
        "UPDATE documents SET status = 'nothing_to_send' WHERE status = 'gated' AND NOT EXISTS ("
        'SELECT 1 FROM findings f LEFT JOIN "references" r ON r.id = f.reference_id '
        "WHERE f.gate_status = 'auto_pass' "
        "AND COALESCE(f.document_id, r.document_id) = documents.id)"
    )
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.drop_constraint(_CHECK, type_="check")
        batch_op.create_check_constraint(_CHECK, _NEW)
        batch_op.drop_column("review_note")
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("expires_at")


def downgrade() -> None:
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("review_note", sa.Text(), nullable=True))
        batch_op.drop_constraint(_CHECK, type_="check")
        batch_op.create_check_constraint(_CHECK, _OLD)
    op.execute("UPDATE documents SET status = 'gated' WHERE status = 'nothing_to_send'")
