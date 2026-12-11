import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from forrt_notify.gating.validator import GateStatus
from forrt_notify.models.db import Document, FindingRow, Reference
from forrt_notify.models.repositories import STORED_KEY, finding_match_distance


class ReviewError(Exception):
    pass


@dataclass(frozen=True)
class ReviewItem:
    finding_id: int
    document_id: int
    source_id: str
    check_module: str
    category: str
    gate_status: str
    original_doi: str | None
    evidence_doi: str | None
    doi_source: str | None
    match_distance: float | None
    expires_at: datetime | None


@dataclass(frozen=True)
class ReviewDetail:
    item: ReviewItem
    raw_citation: str | None
    summary: str
    evidence_url: str | None
    document_title: str
    landing_url: str
    reviewed_at: datetime | None
    review_note: str | None


class ReviewQueue:
    def __init__(self, session: Session) -> None:
        self._session = session

    def _query(self) -> Any:
        return (
            select(FindingRow, Reference, Document)
            .outerjoin(Reference, FindingRow.reference_id == Reference.id)
            .join(
                Document,
                Document.id == func.coalesce(FindingRow.document_id, Reference.document_id),
            )
        )

    def _pending(self, status: GateStatus, limit: int, now: datetime | None) -> Sequence[Any]:
        query = self._query().where(FindingRow.gate_status == status.value)
        if now is not None and status is GateStatus.PENDING_REVIEW:
            query = query.where(or_(FindingRow.expires_at.is_(None), FindingRow.expires_at > now))
        return self._session.execute(
            query.order_by(FindingRow.expires_at, FindingRow.id).limit(limit)
        ).all()

    def list(
        self,
        status: GateStatus = GateStatus.PENDING_REVIEW,
        *,
        limit: int = 100,
        now: datetime | None = None,
    ) -> list[ReviewItem]:
        return [_item(row, ref, doc) for row, ref, doc in self._pending(status, limit, now)]

    def list_details(
        self,
        status: GateStatus = GateStatus.PENDING_REVIEW,
        *,
        limit: int = 100,
        now: datetime | None = None,
    ) -> Sequence[ReviewDetail]:
        return [_detail(row, ref, doc, now) for row, ref, doc in self._pending(status, limit, now)]

    def show(self, finding_id: int, *, now: datetime | None = None) -> ReviewDetail:
        found = self._session.execute(
            self._query().where(FindingRow.id == finding_id)
        ).one_or_none()
        if found is None:
            raise ReviewError(f"finding {finding_id} not found")
        row, ref, doc = found
        return _detail(row, ref, doc, now)

    def approve(self, finding_id: int, *, now: datetime, note: str | None = None) -> None:
        self._decide(finding_id, GateStatus.APPROVED, "high", now, note)

    def reject(self, finding_id: int, *, now: datetime, note: str | None = None) -> None:
        self._decide(finding_id, GateStatus.REJECTED, "low", now, note)

    def expire(self, *, now: datetime) -> int:
        result = self._session.execute(
            update(FindingRow)
            .where(
                FindingRow.gate_status == GateStatus.PENDING_REVIEW.value,
                FindingRow.expires_at <= now,
            )
            .values(gate_status=GateStatus.EXPIRED.value)
        )
        self._session.flush()
        return int(result.rowcount)  # type: ignore[attr-defined]

    def _decide(
        self, finding_id: int, status: GateStatus, confidence: str, now: datetime, note: str | None
    ) -> None:
        row = self._session.get(FindingRow, finding_id)
        if row is None:
            raise ReviewError(f"finding {finding_id} not found")
        if row.gate_status != GateStatus.PENDING_REVIEW:
            raise ReviewError(f"finding {finding_id} is {row.gate_status}, not pending_review")
        if row.expires_at is not None and row.expires_at <= now:
            row.gate_status = GateStatus.EXPIRED.value
            self._session.flush()
            raise ReviewError(f"finding {finding_id} expired at {row.expires_at.isoformat()}")
        row.gate_status = status.value
        row.confidence = confidence
        row.reviewed_at = now
        row.review_note = note
        self._session.flush()


def _item(row: FindingRow, ref: Reference | None, doc: Document) -> ReviewItem:
    return ReviewItem(
        finding_id=row.id,
        document_id=doc.id,
        source_id=doc.source_id,
        check_module=row.check_module,
        category=row.category,
        gate_status=row.gate_status,
        original_doi=ref.doi if ref is not None else row.original_doi,
        evidence_doi=row.evidence_doi,
        doi_source=ref.doi_source if ref is not None else None,
        match_distance=finding_match_distance(row, ref),
        expires_at=row.expires_at,
    )


def _detail(
    row: FindingRow, ref: Reference | None, doc: Document, now: datetime | None
) -> ReviewDetail:
    stored = row.payload_json.get(STORED_KEY, {})
    raw = stored.get("original_citation")
    if raw is None and ref is not None:
        raw = ref.raw_citation
    item = _item(row, ref, doc)
    if (
        now is not None
        and item.gate_status == GateStatus.PENDING_REVIEW
        and row.expires_at is not None
        and row.expires_at <= now
    ):
        item = dataclasses.replace(item, gate_status=GateStatus.EXPIRED.value)
    return ReviewDetail(
        item=item,
        raw_citation=raw,
        summary=stored.get("summary") or "",
        evidence_url=stored.get("evidence_url"),
        document_title=doc.title,
        landing_url=doc.landing_url,
        reviewed_at=row.reviewed_at,
        review_note=row.review_note,
    )
