from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from forrt_notify.gating.review_queue import ReviewQueue
from forrt_notify.models.db import (
    Document,
    DocumentError,
    FindingRow,
    PipelineRun,
    Reference,
)
from forrt_notify.pipeline.lease import LEASE_STAGE
from forrt_notify.pipeline.problems import problem_kind
from forrt_notify.pipeline.retry import retry_stage

PATH_STATUSES: tuple[str, ...] = ("ingested", "parsed", "enriched", "checked", "gated", "notified")
OFF_PATH_STATUSES: tuple[str, ...] = ("skipped", "unsupported", "delivering", "delivery_failed")


@dataclass(frozen=True)
class ReviewSummary:
    pending: int
    next_expiry: datetime | None


@dataclass(frozen=True)
class LeaseInfo:
    holder: str
    started_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class PaperError:
    stage: str
    reason: str
    attempts: int
    last_at: datetime
    kind: str


@dataclass(frozen=True)
class PaperRow:
    source_id: str
    title: str
    doi: str | None
    provider: str | None
    published_at: datetime
    status: str
    references: int
    findings: int
    retry_stage: str | None
    error: PaperError | None


@dataclass(frozen=True)
class PaperPage:
    total: int
    rows: list[PaperRow]


@dataclass(frozen=True)
class ReviewCard:
    finding_id: int
    preprint_title: str
    preprint_doi: str | None
    check_module: str
    category: str
    reference_text: str | None
    cited_doi: str | None
    matched_doi: str | None
    distance: float | None
    evidence: str
    created_at: datetime | None
    expires_at: datetime | None


def document_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(Document.status, sa.func.count()).group_by(Document.status)
    ).all()
    counts = dict.fromkeys((*PATH_STATUSES, *OFF_PATH_STATUSES), 0)
    counts.update({status: count for status, count in rows})
    return counts


def problem_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(DocumentError.stage, sa.func.count()).group_by(DocumentError.stage)
    ).all()
    return {stage: count for stage, count in rows}


def problem_counts_by_status(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(Document.status, sa.func.count())
        .join(DocumentError, DocumentError.document_id == Document.id)
        .group_by(Document.status)
    ).all()
    return {status: count for status, count in rows}


ENRICHED_OR_LATER: tuple[str, ...] = (
    "enriched",
    "checked",
    "gated",
    "delivering",
    "notified",
    "delivery_failed",
)


@dataclass(frozen=True)
class Progress:
    enriched: int
    notified: int
    nothing_to_send: int

    @property
    def completed(self) -> int:
        return self.notified + self.nothing_to_send


def progress_counts(session: Session, now: datetime) -> Progress:
    counts = document_counts(session)
    owner = sa.func.coalesce(FindingRow.document_id, Reference.document_id)
    # Mirrors send_decision: a gated paper waits while it has a passed or live pending finding.
    waiting = (
        sa.select(sa.func.count(sa.distinct(owner)))
        .select_from(FindingRow)
        .outerjoin(Reference, FindingRow.reference_id == Reference.id)
        .join(Document, Document.id == owner)
        .where(
            Document.status == "gated",
            sa.or_(
                FindingRow.gate_status.in_(("auto_pass", "approved")),
                sa.and_(
                    FindingRow.gate_status == "pending_review",
                    sa.or_(FindingRow.expires_at.is_(None), FindingRow.expires_at > now),
                ),
            ),
        )
    )
    return Progress(
        enriched=sum(counts.get(status, 0) for status in ENRICHED_OR_LATER),
        notified=counts.get("notified", 0),
        nothing_to_send=counts.get("gated", 0) - (session.scalar(waiting) or 0),
    )


def review_queue(session: Session) -> ReviewSummary:
    stmt = sa.select(sa.func.count(), sa.func.min(FindingRow.expires_at)).where(
        FindingRow.gate_status == "pending_review"
    )
    pending, next_expiry = session.execute(stmt).one()
    return ReviewSummary(pending=pending, next_expiry=next_expiry)


def active_lease(session: Session, now: datetime) -> LeaseInfo | None:
    stmt = (
        sa.select(PipelineRun)
        .where(PipelineRun.stage == LEASE_STAGE, PipelineRun.finished_at.is_(None))
        .order_by(PipelineRun.id.desc())
    )
    for row in session.scalars(stmt):
        try:
            expires_at = datetime.fromisoformat(row.meta_json["expires_at"])
            if expires_at > now:
                return LeaseInfo(row.meta_json["holder"], row.started_at, expires_at)
        except (KeyError, ValueError, TypeError):
            continue
    return None


def _paper_select() -> sa.Select[Any]:
    references = (
        sa.select(sa.func.count()).where(Reference.document_id == Document.id).scalar_subquery()
    )
    direct = (
        sa.select(sa.func.count()).where(FindingRow.document_id == Document.id).scalar_subquery()
    )
    via_reference = (
        sa.select(sa.func.count())
        .select_from(FindingRow)
        .join(Reference, FindingRow.reference_id == Reference.id)
        .where(Reference.document_id == Document.id)
        .scalar_subquery()
    )
    return sa.select(Document, DocumentError, references, direct + via_reference).outerjoin(
        DocumentError, DocumentError.document_id == Document.id
    )


def _paper_page(
    session: Session,
    where: sa.ColumnElement[bool],
    order_by: tuple[Any, ...],
    *,
    limit: int,
    offset: int,
) -> PaperPage:
    count = (
        sa.select(sa.func.count())
        .select_from(Document)
        .outerjoin(DocumentError, DocumentError.document_id == Document.id)
        .where(where)
    )
    total = session.scalar(count)
    stmt = _paper_select().where(where).order_by(*order_by).limit(limit).offset(offset)
    rows = [
        PaperRow(
            source_id=doc.source_id,
            title=doc.title,
            doi=doc.doi,
            provider=doc.provider,
            published_at=doc.published_at,
            status=doc.status,
            references=refs,
            findings=found,
            retry_stage=retry_stage(doc.status),
            error=None
            if err is None
            else PaperError(
                err.stage,
                err.reason,
                err.attempts,
                err.last_at,
                problem_kind(err.stage, err.reason),
            ),
        )
        for doc, err, refs, found in session.execute(stmt)
    ]
    return PaperPage(total or 0, rows)


def papers_page(session: Session, *, status: str, limit: int, offset: int) -> PaperPage:
    return _paper_page(
        session, Document.status == status, (Document.id,), limit=limit, offset=offset
    )


def problems_page(session: Session, *, stage: str | None, limit: int, offset: int) -> PaperPage:
    where: sa.ColumnElement[bool] = DocumentError.document_id.is_not(None)
    if stage is not None:
        where = sa.and_(where, DocumentError.stage == stage)
    return _paper_page(
        session, where, (DocumentError.last_at.desc(), Document.id), limit=limit, offset=offset
    )


def review_cards(session: Session, now: datetime, *, limit: int = 100) -> list[ReviewCard]:
    details = ReviewQueue(session).list_details(now=now, limit=limit)
    ids = [d.item.finding_id for d in details]
    gated_at = dict(
        session.execute(
            sa.select(FindingRow.id, FindingRow.gated_at).where(FindingRow.id.in_(ids))
        ).all()
    )
    dois = dict(
        session.execute(
            sa.select(Document.id, Document.doi).where(
                Document.id.in_([d.item.document_id for d in details])
            )
        ).all()
    )
    return [
        ReviewCard(
            finding_id=d.item.finding_id,
            preprint_title=d.document_title,
            preprint_doi=dois[d.item.document_id],
            check_module=d.item.check_module,
            category=d.item.category,
            reference_text=d.raw_citation,
            cited_doi=d.item.original_doi,
            matched_doi=d.item.evidence_doi,
            distance=d.item.match_distance,
            evidence=d.summary,
            created_at=gated_at[d.item.finding_id],
            expires_at=d.item.expires_at,
        )
        for d in details
    ]
