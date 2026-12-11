from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Document,
    DocumentArtifact,
    FindingRow,
    Notification,
    NotificationFinding,
    PipelineRun,
    Reference,
)
from forrt_notify.models.repositories import finding_match_distance
from forrt_notify.pipeline.lease import LEASE_STAGE

PATH_STATUSES: tuple[str, ...] = ("ingested", "parsed", "enriched", "checked", "gated", "notified")
OFF_PATH_STATUSES: tuple[str, ...] = ("skipped", "unsupported", "delivering", "delivery_failed")


@dataclass(frozen=True)
class FindingCount:
    check_module: str
    gate_status: str
    count: int


@dataclass(frozen=True)
class DayCount:
    date: date
    statuses: dict[str, int]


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
class RunInfo:
    id: int
    stage: str
    source: str | None
    started_at: datetime
    finished_at: datetime | None
    duration_seconds: float | None
    items_processed: int
    errors_count: int
    stopped_early: bool | None
    meta: dict[str, Any]


@dataclass(frozen=True)
class DocumentInfo:
    source_id: str
    title: str
    provider: str | None
    status: str
    doi: str | None
    published_at: datetime


def document_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(Document.status, sa.func.count()).group_by(Document.status)
    ).all()
    counts = dict.fromkeys((*PATH_STATUSES, *OFF_PATH_STATUSES), 0)
    counts.update({status: count for status, count in rows})
    return counts


def findings_by_module(session: Session) -> list[FindingCount]:
    stmt = (
        sa.select(FindingRow.check_module, FindingRow.gate_status, sa.func.count())
        .group_by(FindingRow.check_module, FindingRow.gate_status)
        .order_by(FindingRow.check_module, FindingRow.gate_status)
    )
    return [FindingCount(m, g, c) for m, g, c in session.execute(stmt)]


def review_queue(session: Session) -> ReviewSummary:
    stmt = sa.select(sa.func.count(), sa.func.min(FindingRow.expires_at)).where(
        FindingRow.gate_status == "pending_review"
    )
    pending, next_expiry = session.execute(stmt).one()
    return ReviewSummary(pending=pending, next_expiry=next_expiry)


def notification_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(Notification.status, sa.func.count()).group_by(Notification.status)
    ).all()
    return {status: count for status, count in rows}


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


def recent_runs(session: Session, limit: int, stage: str | None = None) -> list[RunInfo]:
    stmt = sa.select(PipelineRun).where(PipelineRun.stage != LEASE_STAGE)
    if stage is not None:
        stmt = stmt.where(PipelineRun.stage == stage)
    stmt = stmt.order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc()).limit(limit)
    return [
        RunInfo(
            id=r.id,
            stage=r.stage,
            source=r.source,
            started_at=r.started_at,
            finished_at=r.finished_at,
            duration_seconds=(
                (r.finished_at - r.started_at).total_seconds() if r.finished_at else None
            ),
            items_processed=r.items_processed,
            errors_count=r.errors_count,
            stopped_early=r.meta_json.get("stopped_early"),
            meta=r.meta_json,
        )
        for r in session.scalars(stmt)
    ]


def documents_by_status(session: Session, status: str, limit: int) -> list[DocumentInfo]:
    stmt = (
        sa.select(Document)
        .where(Document.status == status)
        .order_by(Document.published_at.desc())
        .limit(limit)
    )
    return [
        DocumentInfo(d.source_id, d.title, d.provider, d.status, d.doi, d.published_at)
        for d in session.scalars(stmt)
    ]


def ingest_activity(session: Session, *, days: int, now: datetime) -> list[DayCount]:
    start = now - timedelta(days=days)
    rows = session.execute(
        sa.select(Document.ingested_at, Document.status).where(Document.ingested_at >= start)
    ).all()
    buckets: dict[date, dict[str, int]] = {
        start.date() + timedelta(days=i): {} for i in range(days + 1)
    }
    for ingested_at, status in rows:
        # SQLite returns naive values for tz-aware columns; they are stored as UTC.
        day = ingested_at.astimezone(UTC).date() if ingested_at.tzinfo else ingested_at.date()
        counts = buckets.get(day)
        if counts is not None:
            counts[status] = counts.get(status, 0) + 1
    return [DayCount(day, counts) for day, counts in buckets.items()]


def provider_counts(session: Session) -> dict[str, int]:
    rows = session.execute(
        sa.select(Document.provider, sa.func.count()).group_by(Document.provider)
    ).all()
    counts = {provider or "unknown": count for provider, count in rows}
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


STEPS: tuple[str, ...] = ("ingest", "parse", "enrich", "check", "gate", "deliver")

CITATION_LIMIT = 160

Cell = str | int | float | None


@dataclass(frozen=True)
class StepPage:
    total: int
    columns: list[str]
    rows: list[list[Cell]]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _count(session: Session, stmt: sa.Select[Any]) -> int:
    return (
        session.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0
    )


def _ingest_page(session: Session, limit: int, offset: int) -> StepPage:
    base = sa.select(Document)
    stmt = base.order_by(Document.ingested_at.desc(), Document.id.desc())
    rows: list[list[Cell]] = [
        [d.title, d.provider, _iso(d.published_at), d.status]
        for d in session.scalars(stmt.limit(limit).offset(offset))
    ]
    return StepPage(_count(session, base), ["Title", "Server", "Published", "Status"], rows)


def _parse_page(session: Session, limit: int, offset: int) -> StepPage:
    parsed = (
        sa.select(
            DocumentArtifact.document_id.label("document_id"),
            sa.func.max(DocumentArtifact.parsed_at).label("parsed_at"),
        )
        .where(DocumentArtifact.parsed_at.is_not(None))
        .group_by(DocumentArtifact.document_id)
        .subquery()
    )
    refs = sa.select(sa.func.count()).where(Reference.document_id == Document.id).scalar_subquery()
    base = sa.select(Document.title, refs, parsed.c.parsed_at).join(
        parsed, parsed.c.document_id == Document.id
    )
    stmt = base.order_by(parsed.c.parsed_at.desc(), Document.id.desc())
    rows: list[list[Cell]] = [
        [title, n, _iso(_utc(parsed_at))]
        for title, n, parsed_at in session.execute(stmt.limit(limit).offset(offset))
    ]
    return StepPage(_count(session, base), ["Title", "References", "Parsed"], rows)


def _utc(value: datetime | str) -> datetime:
    # A max() over a tz-aware column comes back raw (a string on SQLite), bypassing the type.
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _enrich_page(session: Session, limit: int, offset: int) -> StepPage:
    base = sa.select(Reference).where(Reference.doi.is_not(None))
    stmt = base.order_by(Reference.id.desc()).limit(limit).offset(offset)
    rows: list[list[Cell]] = []
    for ref in session.scalars(stmt):
        citation = ref.raw_citation
        if len(citation) > CITATION_LIMIT:
            citation = citation[:CITATION_LIMIT] + "…"
        distance = None if ref.match_distance is None else round(ref.match_distance, 3)
        rows.append([citation, ref.doi, ref.doi_source, distance])
    return StepPage(_count(session, base), ["Citation", "DOI", "Found by", "Distance"], rows)


def _check_page(session: Session, limit: int, offset: int) -> StepPage:
    base = sa.select(FindingRow)
    stmt = base.order_by(FindingRow.id.desc()).limit(limit).offset(offset)
    rows: list[list[Cell]] = []
    for f in session.scalars(stmt):
        ref = session.get(Reference, f.reference_id) if f.reference_id is not None else None
        doc_id = ref.document_id if ref is not None else f.document_id
        doc = session.get(Document, doc_id) if doc_id is not None else None
        cited = ref.doi if ref is not None else f.original_doi
        rows.append([f.check_module, f.category, cited, f.evidence_doi, doc.title if doc else None])
    return StepPage(
        _count(session, base),
        ["Check", "Category", "Cited DOI", "Evidence DOI", "Preprint"],
        rows,
    )


def _gate_page(session: Session, limit: int, offset: int) -> StepPage:
    base = sa.select(FindingRow).where(FindingRow.gated_at.is_not(None))
    stmt = base.order_by(FindingRow.gated_at.desc(), FindingRow.id.desc())
    rows: list[list[Cell]] = []
    for f in session.scalars(stmt.limit(limit).offset(offset)):
        ref = session.get(Reference, f.reference_id) if f.reference_id is not None else None
        rows.append(
            [f.check_module, f.gate_status, finding_match_distance(f, ref), _iso(f.gated_at)]
        )
    return StepPage(_count(session, base), ["Check", "Outcome", "Distance", "Gated"], rows)


def _deliver_page(session: Session, limit: int, offset: int) -> StepPage:
    findings = (
        sa.select(sa.func.count())
        .where(NotificationFinding.notification_id == Notification.id)
        .scalar_subquery()
    )
    base = sa.select(Document.title, Notification.status, Notification.sent_at, findings).join(
        Document, Document.id == Notification.document_id
    )
    stmt = base.order_by(Notification.id.desc()).limit(limit).offset(offset)
    rows: list[list[Cell]] = [
        [title, status, _iso(sent_at), n] for title, status, sent_at, n in session.execute(stmt)
    ]
    return StepPage(_count(session, base), ["Preprint", "Status", "Sent", "Findings"], rows)


_PAGES: dict[str, Callable[[Session, int, int], StepPage]] = {
    "ingest": _ingest_page,
    "parse": _parse_page,
    "enrich": _enrich_page,
    "check": _check_page,
    "gate": _gate_page,
    "deliver": _deliver_page,
}


def step_items(session: Session, step: str, *, limit: int, offset: int) -> StepPage:
    return _PAGES[step](session, limit, offset)
