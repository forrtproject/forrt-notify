"""third normal form

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-09 15:00:00
"""

import json
from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


_FINDING_CHECK = "ck_findings_reference_xor_document"
_FINDING_CHECK_SQL = (
    "(reference_id IS NOT NULL AND document_id IS NULL AND original_doi IS NULL) OR "
    "(reference_id IS NULL AND document_id IS NOT NULL AND original_doi IS NOT NULL)"
)


def _as_list(value: object) -> list:
    if isinstance(value, str):
        value = json.loads(value)
    return list(value) if value else []  # type: ignore[call-overload]


def upgrade() -> None:
    conn = op.get_bind()

    op.create_table(
        "document_related_dois",
        sa.Column("document_id", sa.Integer(), nullable=False),
        sa.Column("doi", sa.String(length=255), nullable=False),
        sa.ForeignKeyConstraint(["document_id"], ["documents.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("document_id", "doi"),
    )
    with op.batch_alter_table("document_related_dois", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_document_related_dois_doi"), ["doi"], unique=False)

    op.create_table(
        "notification_findings",
        sa.Column("notification_id", sa.Integer(), nullable=False),
        sa.Column("finding_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["finding_id"], ["findings.id"]),
        sa.PrimaryKeyConstraint("notification_id", "finding_id"),
    )
    with op.batch_alter_table("notification_findings", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_notification_findings_finding_id"), ["finding_id"], unique=False
        )
    op.create_table(
        "sent_families",
        sa.Column("work_family_id", sa.String(length=255), nullable=False),
        sa.Column("notification_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["notification_id"], ["notifications.id"]),
        sa.PrimaryKeyConstraint("work_family_id"),
        sa.UniqueConstraint("notification_id", name="uq_sent_families_notification_id"),
    )

    related = sa.table("document_related_dois", sa.column("document_id"), sa.column("doi"))
    for doc_id, dois in conn.execute(sa.text("SELECT id, related_dois FROM documents")).all():
        rows = [{"document_id": doc_id, "doi": d} for d in dict.fromkeys(_as_list(dois))]
        if rows:
            conn.execute(sa.insert(related), rows)

    junction = sa.table(
        "notification_findings", sa.column("notification_id"), sa.column("finding_id")
    )
    finding_ids = set(conn.execute(sa.text("SELECT id FROM findings")).scalars())
    for note_id, ids in conn.execute(
        sa.text("SELECT id, finding_ids_json FROM notifications")
    ).all():
        rows = [
            {"notification_id": note_id, "finding_id": f}
            for f in dict.fromkeys(_as_list(ids))
            if f in finding_ids
        ]
        if rows:
            conn.execute(sa.insert(junction), rows)

    conn.execute(
        sa.text(
            "INSERT INTO sent_families (work_family_id, notification_id) "
            "SELECT work_family_id, id FROM notifications WHERE status = 'sent'"
        )
    )

    with op.batch_alter_table("documents", schema=None) as batch_op:
        batch_op.drop_column("related_dois")
    with op.batch_alter_table("notifications", schema=None) as batch_op:
        batch_op.drop_index(
            "uq_notifications_sent_family",
            sqlite_where=sa.text("status = 'sent'"),
            postgresql_where=sa.text("status = 'sent'"),
        )
        batch_op.drop_column("finding_ids_json")
        batch_op.drop_column("work_family_id")
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.add_column(sa.Column("reference_id", sa.Integer(), nullable=True))
        batch_op.create_index(
            batch_op.f("ix_findings_reference_id"), ["reference_id"], unique=False
        )
        batch_op.create_foreign_key(
            "fk_findings_reference_id", "references", ["reference_id"], ["id"]
        )
        batch_op.drop_column("match_distance")
        batch_op.alter_column("document_id", existing_type=sa.Integer(), nullable=True)
        batch_op.alter_column("original_doi", existing_type=sa.String(length=255), nullable=True)
        batch_op.create_check_constraint(_FINDING_CHECK, _FINDING_CHECK_SQL)


def downgrade() -> None:
    conn = op.get_bind()

    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.drop_constraint(_FINDING_CHECK, type_="check")
    conn.execute(
        sa.text(
            "UPDATE findings SET "
            'document_id = (SELECT document_id FROM "references" '
            'WHERE "references".id = findings.reference_id), '
            'original_doi = COALESCE((SELECT doi FROM "references" '
            "WHERE \"references\".id = findings.reference_id), '') "
            "WHERE reference_id IS NOT NULL"
        )
    )
    with op.batch_alter_table("findings", schema=None) as batch_op:
        batch_op.alter_column("document_id", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("original_doi", existing_type=sa.String(length=255), nullable=False)
        batch_op.add_column(sa.Column("match_distance", sa.Double(), nullable=True))
        batch_op.drop_constraint("fk_findings_reference_id", type_="foreignkey")
        batch_op.drop_index(batch_op.f("ix_findings_reference_id"))
        batch_op.drop_column("reference_id")

    with op.batch_alter_table("notifications", schema=None) as batch_op:
        batch_op.add_column(sa.Column("work_family_id", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("finding_ids_json", _JSON, nullable=True))
    conn.execute(
        sa.text(
            "UPDATE notifications SET work_family_id = "
            "(SELECT work_family_id FROM documents WHERE documents.id = notifications.document_id)"
        )
    )
    note_ids: dict[int, list[int]] = {}
    for note_id, finding_id in conn.execute(
        sa.text("SELECT notification_id, finding_id FROM notification_findings ORDER BY finding_id")
    ).all():
        note_ids.setdefault(note_id, []).append(finding_id)
    notifications = sa.table("notifications", sa.column("id"), sa.column("finding_ids_json", _JSON))
    for (note_id,) in conn.execute(sa.text("SELECT id FROM notifications")).all():
        conn.execute(
            sa.update(notifications)
            .where(notifications.c.id == note_id)
            .values(finding_ids_json=note_ids.get(note_id, []))
        )
    with op.batch_alter_table("notifications", schema=None) as batch_op:
        batch_op.alter_column("work_family_id", existing_type=sa.String(length=255), nullable=False)
        batch_op.alter_column("finding_ids_json", existing_type=_JSON, nullable=False)
        batch_op.create_index(
            "uq_notifications_sent_family",
            ["work_family_id"],
            unique=True,
            sqlite_where=sa.text("status = 'sent'"),
            postgresql_where=sa.text("status = 'sent'"),
        )

    with op.batch_alter_table("documents", schema=None) as batch_op:
        batch_op.add_column(sa.Column("related_dois", _JSON, nullable=True))
    docs = sa.table("documents", sa.column("id"), sa.column("related_dois", _JSON))
    by_doc: dict[int, list[str]] = {}
    for doc_id, doi in conn.execute(
        sa.text("SELECT document_id, doi FROM document_related_dois ORDER BY doi")
    ).all():
        by_doc.setdefault(doc_id, []).append(doi)
    for (doc_id,) in conn.execute(sa.text("SELECT id FROM documents")).all():
        conn.execute(
            sa.update(docs).where(docs.c.id == doc_id).values(related_dois=by_doc.get(doc_id, []))
        )
    with op.batch_alter_table("documents", schema=None) as batch_op:
        batch_op.alter_column("related_dois", existing_type=_JSON, nullable=False)

    op.drop_table("sent_families")
    with op.batch_alter_table("notification_findings", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_notification_findings_finding_id"))
    op.drop_table("notification_findings")
    with op.batch_alter_table("document_related_dois", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_document_related_dois_doi"))
    op.drop_table("document_related_dois")
