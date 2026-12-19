from sqlalchemy import ColumnElement, delete, select, update
from sqlalchemy.orm import Session

from forrt_notify.models.db import Document, DocumentError
from forrt_notify.models.schemas import RetiredStatus, SourceDocument

_FINAL_STATUSES = ("delivering", "notified", "nothing_to_send", *RetiredStatus)


def retire(session: Session, doc: SourceDocument, status: RetiredStatus) -> None:
    """Take a stored, unfinished paper out of the pipeline for good."""
    _retire_where(session, status, Document.source_id == doc.source_id)


def retire_older_versions(session: Session, doc: SourceDocument) -> None:
    if doc.version is None:
        return
    _retire_where(
        session,
        RetiredStatus.OLD_VERSION,
        Document.source == doc.source,
        Document.work_family_id == doc.work_family_id,
        Document.version < doc.version,
    )


def is_superseded(session: Session, doc: SourceDocument) -> bool:
    """Whether a newer version that is still public is already stored."""
    if doc.version is None:
        return False
    newer = select(Document.id).where(
        Document.source == doc.source,
        Document.work_family_id == doc.work_family_id,
        Document.version > doc.version,
        Document.status != RetiredStatus.WITHDRAWN,
    )
    return session.scalar(newer.limit(1)) is not None


def _retire_where(
    session: Session, status: RetiredStatus, *conditions: ColumnElement[bool]
) -> None:
    ids = session.scalars(
        select(Document.id).where(Document.status.not_in(_FINAL_STATUSES), *conditions)
    ).all()
    if not ids:
        return
    session.execute(update(Document).where(Document.id.in_(ids)).values(status=status.value))
    session.execute(delete(DocumentError).where(DocumentError.document_id.in_(ids)))
