from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from forrt_notify.models.db import Document, FindingRow, Notification, PipelineRun
from forrt_notify.pipeline.lease import LEASE_STAGE

PATH_STATUSES: tuple[str, ...] = ("ingested", "parsed", "enriched", "checked", "gated", "notified")
OFF_PATH_STATUSES: tuple[str, ...] = ("skipped", "unsupported", "delivering", "delivery_failed")


@dataclass(frozen=True)
class FindingCount:
    check_module: str
    gate_status: str
    count: int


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


def recent_runs(session: Session, limit: int) -> list[RunInfo]:
    stmt = (
        sa.select(PipelineRun)
        .where(PipelineRun.stage != LEASE_STAGE)
        .order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .limit(limit)
    )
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
