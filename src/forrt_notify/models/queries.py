from dataclasses import dataclass
from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Document,
    DocumentError,
    FindingRow,
    PipelineRun,
    Reference,
    RunActivity,
)
from forrt_notify.pipeline.lease import LEASE_STAGE
from forrt_notify.pipeline.problems import (
    DEFAULT_MAX_FILE_MB,
    explain,
    explain_stop,
    problem_kind,
)
from forrt_notify.pipeline.retry import retry_stage
from forrt_notify.redact import redact

PATH_STATUSES: tuple[str, ...] = ("ingested", "parsed", "enriched", "checked", "gated", "notified")
RUN_STAGES: tuple[str, ...] = ("ingest", "parse", "enrich", "check", "gate", "deliver")
OFF_PATH_STATUSES: tuple[str, ...] = (
    "nothing_to_send",
    "skipped",
    "unsupported",
    "withdrawn",
    "old_version",
    "delivering",
    "delivery_failed",
)


@dataclass(frozen=True)
class LeaseInfo:
    holder: str
    started_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class ActivityPaper:
    source_id: str
    title: str
    doi: str | None


@dataclass(frozen=True)
class Activity:
    stage: str | None
    started_at: datetime
    step: str | None
    detail: str | None
    position: int | None
    total: int | None
    updated_at: datetime | None
    paper: ActivityPaper | None


@dataclass(frozen=True)
class LastRun:
    stage: str
    finished_at: datetime
    items_processed: int
    errors_count: int
    stopped_early: bool
    stop_reason: str | None
    title: str | None
    hint: str | None
    detail: str | None


@dataclass(frozen=True)
class PaperError:
    stage: str
    reason: str
    attempts: int
    last_at: datetime
    kind: str
    message: str | None
    title: str
    hint: str | None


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
    "nothing_to_send",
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


def progress_counts(session: Session) -> Progress:
    counts = document_counts(session)
    return Progress(
        enriched=sum(counts[status] for status in ENRICHED_OR_LATER),
        notified=counts["notified"],
        nothing_to_send=counts["nothing_to_send"],
    )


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


def current_activity(session: Session, now: datetime) -> Activity | None:
    lease = active_lease(session, now)
    if lease is None:
        return None
    stmt = (
        sa.select(PipelineRun, RunActivity, Document)
        .outerjoin(RunActivity, RunActivity.run_pk == PipelineRun.id)
        .outerjoin(Document, Document.id == RunActivity.document_id)
        .where(
            PipelineRun.stage != LEASE_STAGE,
            PipelineRun.finished_at.is_(None),
            PipelineRun.started_at >= lease.started_at,
        )
        .order_by(PipelineRun.started_at.desc(), PipelineRun.id.desc())
        .limit(1)
    )
    row = session.execute(stmt).first()
    if row is None:
        return Activity(None, lease.started_at, None, None, None, None, None, None)
    run, activity, document = row
    return Activity(
        stage=run.stage,
        started_at=run.started_at,
        step=activity.step if activity else None,
        detail=activity.detail if activity else None,
        position=activity.position if activity else None,
        total=activity.total if activity else None,
        updated_at=activity.updated_at if activity else None,
        paper=(
            ActivityPaper(document.source_id, document.title, document.doi) if document else None
        ),
    )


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


def _paper_error(err: DocumentError, max_file_mb: int) -> PaperError:
    message = None if err.message is None else redact(err.message)
    explanation = explain(err.stage, err.reason, message, max_file_mb=max_file_mb)
    return PaperError(
        stage=err.stage,
        reason=err.reason,
        attempts=err.attempts,
        last_at=err.last_at,
        kind=problem_kind(err.stage, err.reason),
        message=message,
        title=explanation.title,
        hint=explanation.hint,
    )


def _paper_page(
    session: Session,
    where: sa.ColumnElement[bool],
    order_by: tuple[Any, ...],
    *,
    limit: int,
    offset: int,
    max_file_mb: int,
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
            error=None if err is None else _paper_error(err, max_file_mb),
        )
        for doc, err, refs, found in session.execute(stmt)
    ]
    return PaperPage(total or 0, rows)


def papers_page(
    session: Session,
    *,
    status: str,
    limit: int,
    offset: int,
    max_file_mb: int = DEFAULT_MAX_FILE_MB,
) -> PaperPage:
    return _paper_page(
        session,
        Document.status == status,
        (Document.id,),
        limit=limit,
        offset=offset,
        max_file_mb=max_file_mb,
    )


def problems_page(
    session: Session,
    *,
    stage: str | None,
    limit: int,
    offset: int,
    max_file_mb: int = DEFAULT_MAX_FILE_MB,
) -> PaperPage:
    where: sa.ColumnElement[bool] = DocumentError.document_id.is_not(None)
    if stage is not None:
        where = sa.and_(where, DocumentError.stage == stage)
    return _paper_page(
        session,
        where,
        (DocumentError.last_at.desc(), Document.id),
        limit=limit,
        offset=offset,
        max_file_mb=max_file_mb,
    )


def last_runs(session: Session) -> list[LastRun]:
    latest = (
        sa.select(sa.func.max(PipelineRun.id))
        .where(PipelineRun.stage.in_(RUN_STAGES), PipelineRun.finished_at.is_not(None))
        .group_by(PipelineRun.stage)
    )
    by_stage = {
        run.stage: run
        for run in session.scalars(sa.select(PipelineRun).where(PipelineRun.id.in_(latest)))
    }
    if "ingest" in by_stage:
        by_stage["ingest"] = _failed_sibling(session, by_stage["ingest"]) or by_stage["ingest"]
    return [_last_run(by_stage[stage]) for stage in RUN_STAGES if stage in by_stage]


def _failed_sibling(session: Session, run: PipelineRun) -> PipelineRun | None:
    """Another source's failed ingest from the same run, which the latest one would hide."""
    recent = session.scalars(
        sa.select(PipelineRun)
        .where(
            PipelineRun.stage == run.stage,
            PipelineRun.id < run.id,
            PipelineRun.errors_count > 0,
            PipelineRun.finished_at.is_not(None),
        )
        .order_by(PipelineRun.id.desc())
        .limit(10)
    )
    run_id = run.meta_json.get("run_id")
    return next((r for r in recent if run_id and r.meta_json.get("run_id") == run_id), None)


def _last_run(run: PipelineRun) -> LastRun:
    meta = run.meta_json
    stop_reason = meta.get("stop_reason")
    stopped_early = bool(meta.get("stopped_early"))
    detail = meta.get("stop_detail")
    detail = redact(detail) if isinstance(detail, str) else None
    explanation = explain_stop(stop_reason, detail) if stopped_early and stop_reason else None
    assert run.finished_at is not None
    return LastRun(
        stage=run.stage,
        finished_at=run.finished_at,
        items_processed=run.items_processed,
        errors_count=run.errors_count,
        stopped_early=stopped_early,
        stop_reason=stop_reason,
        title=None if explanation is None else explanation.title,
        hint=None if explanation is None else explanation.hint,
        detail=detail,
    )
