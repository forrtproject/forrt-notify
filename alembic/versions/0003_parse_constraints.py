"""unique constraints for the parse stage

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-10 10:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_ARTIFACTS = "uq_document_artifacts_document_sha"
_REFERENCES = "uq_references_document_ref_index"


def upgrade() -> None:
    with op.batch_alter_table("document_artifacts", schema=None) as batch_op:
        batch_op.create_unique_constraint(_ARTIFACTS, ["document_id", "file_sha256"])
    with op.batch_alter_table("references", schema=None) as batch_op:
        batch_op.create_unique_constraint(_REFERENCES, ["document_id", "ref_index"])


def downgrade() -> None:
    with op.batch_alter_table("references", schema=None) as batch_op:
        batch_op.drop_constraint(_REFERENCES, type_="unique")
    with op.batch_alter_table("document_artifacts", schema=None) as batch_op:
        batch_op.drop_constraint(_ARTIFACTS, type_="unique")
