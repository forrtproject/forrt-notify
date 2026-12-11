from sqlalchemy import select
from sqlalchemy.orm import Session

from forrt_notify.models.db import Document, DocumentError
from forrt_notify.models.repositories import DocumentRepo

RETRY_STAGES: tuple[str, ...] = ("parse", "enrich", "check", "gate")

_STAGE_BY_STATUS = {
    "ingested": "parse",
    "skipped": "parse",
    "unsupported": "parse",
    "parsed": "enrich",
    "enriched": "check",
    "checked": "gate",
}


class RetryError(Exception):
    pass


def retry_stage(status: str) -> str | None:
    return _STAGE_BY_STATUS.get(status)


def requeue(session: Session, document_id: int) -> str:
    repo = DocumentRepo(session)
    status = repo.status(document_id)
    stage = None if status is None else retry_stage(status)
    if stage is None:
        raise RetryError(f"document {document_id} cannot be retried from status {status}")
    if status in ("skipped", "unsupported"):
        repo.set_status(document_id, "ingested")
    return stage


def retryable_problem_ids(session: Session, stage: str) -> list[int]:
    statuses = [status for status, at in _STAGE_BY_STATUS.items() if at == stage]
    return list(
        session.scalars(
            select(Document.id)
            .join(DocumentError, DocumentError.document_id == Document.id)
            .where(DocumentError.stage == stage, Document.status.in_(statuses))
            .order_by(Document.id)
        )
    )
