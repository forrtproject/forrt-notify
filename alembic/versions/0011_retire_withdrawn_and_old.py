"""take stored withdrawn preprints and old versions out of the queue

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-15 18:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FINAL = ("delivering", "notified", "nothing_to_send")

_documents = sa.table(
    "documents",
    sa.column("id", sa.Integer),
    sa.column("source", sa.String),
    sa.column("work_family_id", sa.String),
    sa.column("version", sa.Integer),
    sa.column("status", sa.String),
    sa.column("metadata_json", sa.JSON),
)
_errors = sa.table("document_errors", sa.column("document_id", sa.Integer))


def upgrade() -> None:
    conn = op.get_bind()
    rows = conn.execute(sa.select(_documents)).all()
    newest: dict[tuple[str, str], int] = {}
    for row in rows:
        if row.version is not None and not row.metadata_json.get("date_withdrawn"):
            family = (row.source, row.work_family_id)
            newest[family] = max(newest.get(family, 0), row.version)

    retired: dict[str, list[int]] = {"withdrawn": [], "old_version": []}
    for row in rows:
        if row.status in _FINAL:
            continue
        superseded = row.version is not None and row.version < newest.get(
            (row.source, row.work_family_id), 0
        )
        if row.metadata_json.get("date_withdrawn"):
            retired["withdrawn"].append(row.id)
        elif row.metadata_json.get("is_latest_version") is False or superseded:
            retired["old_version"].append(row.id)

    for status, ids in retired.items():
        conn.execute(sa.update(_documents).where(_documents.c.id.in_(ids)).values(status=status))
        conn.execute(sa.delete(_errors).where(_errors.c.document_id.in_(ids)))


def downgrade() -> None:
    op.execute(
        "UPDATE documents SET status = 'ingested' WHERE status IN ('withdrawn', 'old_version')"
    )
