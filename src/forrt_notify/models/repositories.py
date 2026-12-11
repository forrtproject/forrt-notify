from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, true
from sqlalchemy.orm import Session

from forrt_notify.doi import normalize_doi
from forrt_notify.gating.validator import GateDecision, GateStatus
from forrt_notify.models.db import (
    Document,
    DocumentArtifact,
    DocumentError,
    DocumentRelatedDoi,
    FindingRow,
    Notification,
    NotificationFinding,
    PipelineRun,
    Reference,
    RunActivity,
    SentFamily,
    SyncState,
)
from forrt_notify.models.schemas import (
    DeliveryResult,
    DeliveryStatus,
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)
from forrt_notify.redact import redact


def _id_filter(document_ids: Collection[int] | None) -> ColumnElement[bool]:
    return true() if document_ids is None else Document.id.in_(document_ids)


class DocumentRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def upsert(self, doc: SourceDocument) -> tuple[int, bool]:
        row = self._session.scalar(select(Document).where(Document.source_id == doc.source_id))
        created = row is None
        if row is None:
            row = Document(
                source=doc.source,
                source_id=doc.source_id,
                work_family_id=doc.work_family_id,
                version=doc.version,
                work_type=doc.work_type.value,
                provider=doc.provider,
                landing_url=doc.landing_url,
                published_at=doc.published_at,
            )
            self._session.add(row)
        row.title = doc.title
        row.doi = doc.doi
        row.file_url = doc.file_url
        row.file_mime = doc.file_mime
        row.metadata_json = dict(doc.metadata)
        self._session.flush()
        self._replace_related_dois(row.id, set(doc.related_dois))
        return row.id, created

    def _replace_related_dois(self, document_id: int, dois: set[str]) -> None:
        existing = set(
            self._session.scalars(
                select(DocumentRelatedDoi.doi).where(DocumentRelatedDoi.document_id == document_id)
            )
        )
        stale = existing - dois
        if stale:
            self._session.execute(
                delete(DocumentRelatedDoi).where(
                    DocumentRelatedDoi.document_id == document_id,
                    DocumentRelatedDoi.doi.in_(stale),
                )
            )
        self._session.add_all(
            DocumentRelatedDoi(document_id=document_id, doi=d) for d in dois - existing
        )
        self._session.flush()

    def get(self, document_id: int) -> SourceDocument:
        row = self._session.get(Document, document_id)
        if row is None:
            raise LookupError(f"document {document_id} not found")
        return self._to_source_document(row)

    def get_by_source_id(self, source_id: str) -> SourceDocument | None:
        row = self._session.scalar(select(Document).where(Document.source_id == source_id))
        return None if row is None else self._to_source_document(row)

    def pending_for_parse(
        self,
        limit: int,
        exclude_mime_types: Collection[str] = (),
        *,
        include_unsupported: bool = False,
        document_ids: Collection[int] | None = None,
    ) -> list[tuple[int, SourceDocument]]:
        condition: ColumnElement[bool] = and_(
            Document.file_url.is_not(None), _id_filter(document_ids)
        )
        if exclude_mime_types:
            condition = and_(condition, self._mime_not_in(exclude_mime_types))
        statuses = ("ingested", "unsupported") if include_unsupported else ("ingested",)
        return self._with_status(statuses, condition, limit)

    def count_pending_with_mime(self, mime_types: Collection[str]) -> int:
        return (
            self._session.scalar(
                select(func.count())
                .select_from(Document)
                .where(
                    Document.status == "ingested",
                    Document.file_url.is_not(None),
                    Document.file_mime.in_(mime_types),
                )
            )
            or 0
        )

    @staticmethod
    def _mime_not_in(mime_types: Collection[str]) -> Any:
        return or_(Document.file_mime.is_(None), Document.file_mime.not_in(mime_types))

    def pending_for_enrich(
        self, limit: int, *, document_ids: Collection[int] | None = None
    ) -> list[tuple[int, SourceDocument]]:
        return self._with_status(("parsed",), _id_filter(document_ids), limit)

    def pending_for_check(
        self, limit: int, *, document_ids: Collection[int] | None = None
    ) -> list[tuple[int, SourceDocument]]:
        return self._with_status(("enriched",), _id_filter(document_ids), limit)

    def pending_for_gate(
        self, limit: int, *, document_ids: Collection[int] | None = None
    ) -> list[tuple[int, SourceDocument]]:
        return self._with_status(("checked",), _id_filter(document_ids), limit)

    def without_file(
        self, limit: int, *, document_ids: Collection[int] | None = None
    ) -> list[tuple[int, SourceDocument]]:
        condition = and_(Document.file_url.is_(None), _id_filter(document_ids))
        return self._ingested(condition, limit)

    def status(self, document_id: int) -> str | None:
        return self._session.scalar(select(Document.status).where(Document.id == document_id))

    def id_by_source_id(self, source_id: str) -> int | None:
        return self._session.scalar(select(Document.id).where(Document.source_id == source_id))

    def set_status(self, document_id: int, status: str) -> None:
        row = self._session.get(Document, document_id)
        if row is None:
            raise LookupError(f"document {document_id} not found")
        row.status = status
        self._session.flush()

    def _ingested(self, condition: Any, limit: int) -> list[tuple[int, SourceDocument]]:
        return self._with_status(("ingested",), condition, limit)

    def _with_status(
        self, statuses: Collection[str], condition: Any, limit: int
    ) -> list[tuple[int, SourceDocument]]:
        rows = self._session.scalars(
            select(Document)
            .where(Document.status.in_(statuses), condition)
            .order_by(Document.id)
            .limit(limit)
        ).all()
        return [(row.id, self._to_source_document(row)) for row in rows]

    def _to_source_document(self, row: Document) -> SourceDocument:
        related = self._session.scalars(
            select(DocumentRelatedDoi.doi)
            .where(DocumentRelatedDoi.document_id == row.id)
            .order_by(DocumentRelatedDoi.doi)
        ).all()
        return SourceDocument(
            source=row.source,
            source_id=row.source_id,
            work_family_id=row.work_family_id,
            version=row.version,
            work_type=WorkType(row.work_type),
            provider=row.provider,
            title=row.title,
            doi=row.doi,
            related_dois=list(related),
            landing_url=row.landing_url,
            file_url=row.file_url,
            file_mime=row.file_mime,
            published_at=row.published_at,
            metadata=dict(row.metadata_json),
        )


class ErrorRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record(
        self,
        document_id: int,
        stage: str,
        reason: str,
        now: datetime,
        message: str | None = None,
    ) -> None:
        message = None if message is None else redact(message)
        row = self._session.get(DocumentError, document_id)
        if row is None:
            self._session.add(
                DocumentError(
                    document_id=document_id,
                    stage=stage,
                    reason=reason[:64],
                    attempts=1,
                    last_at=now,
                    message=message,
                )
            )
        else:
            row.attempts = row.attempts + 1 if row.stage == stage else 1
            row.stage = stage
            row.reason = reason[:64]
            row.last_at = now
            row.message = message
        self._session.flush()

    def clear(self, document_id: int) -> None:
        self._session.execute(delete(DocumentError).where(DocumentError.document_id == document_id))

    def get(self, document_id: int) -> DocumentError | None:
        return self._session.get(DocumentError, document_id)


class ArtifactRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def record(self, document_id: int, file_sha256: str, tei_ref: str, parsed_at: datetime) -> None:
        row = self._session.scalar(
            select(DocumentArtifact).where(
                DocumentArtifact.document_id == document_id,
                DocumentArtifact.file_sha256 == file_sha256,
            )
        )
        if row is None:
            row = DocumentArtifact(document_id=document_id, file_sha256=file_sha256)
            self._session.add(row)
        row.tei_ref = tei_ref
        row.parsed_at = parsed_at
        self._session.flush()

    def latest_for_document(self, document_id: int) -> tuple[str, str] | None:
        row = self._session.execute(
            select(DocumentArtifact.file_sha256, DocumentArtifact.tei_ref)
            .where(DocumentArtifact.document_id == document_id)
            .order_by(DocumentArtifact.parsed_at.desc(), DocumentArtifact.id.desc())
            .limit(1)
        ).first()
        return None if row is None or row[0] is None or row[1] is None else (row[0], row[1])


class ReferenceRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def replace(self, document_id: int, refs: list[ExtractedReference]) -> None:
        self._session.execute(delete(Reference).where(Reference.document_id == document_id))
        self._session.add_all(
            Reference(
                document_id=document_id,
                ref_index=r.ref_index,
                raw_citation=r.raw_citation,
                doi=r.doi,
                doi_source=r.doi_source,
                match_distance=r.match_distance,
            )
            for r in refs
        )
        self._session.flush()

    def update_enrichment(self, document_id: int, refs: list[ExtractedReference]) -> None:
        by_index = {r.ref_index: r for r in refs}
        rows = self._session.scalars(
            select(Reference).where(
                Reference.document_id == document_id, Reference.ref_index.in_(by_index)
            )
        ).all()
        for row in rows:
            ref = by_index[row.ref_index]
            row.doi = ref.doi
            row.doi_source = ref.doi_source
            row.match_distance = ref.match_distance
        self._session.flush()

    def list_for_document(self, document_id: int) -> list[ExtractedReference]:
        rows = self._session.scalars(
            select(Reference)
            .where(Reference.document_id == document_id)
            .order_by(Reference.ref_index)
        ).all()
        return [
            ExtractedReference(
                ref_index=r.ref_index,
                raw_citation=r.raw_citation,
                doi=r.doi,
                doi_source=r.doi_source,
                match_distance=r.match_distance,
            )
            for r in rows
        ]

    def reference_ids_by_doi(self, document_id: int) -> dict[str, int]:
        rows = self._session.execute(
            select(Reference.doi, Reference.id)
            .where(Reference.document_id == document_id, Reference.doi.is_not(None))
            .order_by(Reference.ref_index.desc())
        ).all()
        ids: dict[str, int] = {}
        for doi, reference_id in rows:
            normalised = normalize_doi(doi)
            if normalised:
                ids[normalised] = reference_id
        return ids


# Reserved payload key holding Finding fields that have no column of their own.
STORED_KEY = "_stored"


def finding_match_distance(row: FindingRow, ref: Reference | None) -> float | None:
    if ref is not None:
        return ref.match_distance
    return row.payload_json.get(STORED_KEY, {}).get("match_distance")  # type: ignore[no-any-return]


@dataclass(frozen=True)
class GateInput:
    finding_id: int
    doi_source: str | None
    match_distance: float | None


class FindingRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def add(
        self,
        document_id: int,
        check_module: str,
        findings: list[Finding],
        reference_ids: dict[str, int],
    ) -> int:
        raw_citations = dict(
            self._session.execute(
                select(Reference.id, Reference.raw_citation).where(
                    Reference.id.in_(set(reference_ids.values()))
                )
            ).all()
        )
        linked = select(Reference.id).where(Reference.document_id == document_id)
        self._session.execute(
            delete(FindingRow).where(
                FindingRow.check_module == check_module,
                FindingRow.gate_status == "ungated",
                or_(FindingRow.document_id == document_id, FindingRow.reference_id.in_(linked)),
            )
        )
        for f in findings:
            reference_id = reference_ids.get(f.original_doi)
            stored: dict[str, Any] = {"evidence_url": f.evidence_url, "summary": f.summary}
            row = FindingRow(
                check_module=f.check_module,
                category=f.category.value,
                evidence_doi=f.evidence_doi,
                confidence=f.confidence,
                gate_status="ungated",
                payload_json={**f.payload, STORED_KEY: stored},
            )
            reference_raw = raw_citations.get(reference_id) if reference_id is not None else None
            if f.original_citation != reference_raw:
                stored["original_citation"] = f.original_citation
            if reference_id is not None:
                row.reference_id = reference_id
            else:
                row.document_id = document_id
                row.original_doi = f.original_doi
                stored["match_distance"] = f.match_distance
            self._session.add(row)
        self._session.flush()
        return len(findings)

    def list_for_document(self, document_id: int) -> list[Finding]:
        direct = select(FindingRow, Reference).outerjoin(
            Reference, FindingRow.reference_id == Reference.id
        )
        rows = self._session.execute(
            direct.where(
                or_(FindingRow.document_id == document_id, Reference.document_id == document_id)
            ).order_by(FindingRow.id)
        ).all()
        return [self._to_finding(row, ref) for row, ref in rows]

    def get_many(self, finding_ids: Sequence[int]) -> list[Finding]:
        rows = self._session.execute(
            select(FindingRow, Reference)
            .outerjoin(Reference, FindingRow.reference_id == Reference.id)
            .where(FindingRow.id.in_(finding_ids))
            .order_by(FindingRow.id)
        ).all()
        missing = set(finding_ids) - {row.id for row, _ in rows}
        if missing:
            raise LookupError(f"findings not found: {sorted(missing)}")
        return [self._to_finding(row, ref) for row, ref in rows]

    @staticmethod
    def _to_finding(row: FindingRow, ref: Reference | None) -> Finding:
        payload = dict(row.payload_json)
        stored = payload.pop(STORED_KEY, {})
        if ref is not None and ref.doi_source is not None:
            payload["doi_source"] = ref.doi_source
        original_doi = ref.doi if ref is not None else row.original_doi
        citation = stored.get("original_citation")
        if citation is None and ref is not None:
            citation = ref.raw_citation
        return Finding(
            check_module=row.check_module,
            category=FindingCategory(row.category),
            original_doi=original_doi or "",
            original_citation=citation or "",
            evidence_doi=row.evidence_doi,
            evidence_url=stored.get("evidence_url"),
            summary=stored.get("summary") or "",
            confidence=row.confidence,
            match_distance=finding_match_distance(row, ref),
            payload=payload,
        )

    def ungated_for_document(self, document_id: int) -> list[GateInput]:
        rows = self._session.execute(
            select(FindingRow, Reference)
            .outerjoin(Reference, FindingRow.reference_id == Reference.id)
            .where(
                FindingRow.gate_status == GateStatus.UNGATED,
                or_(FindingRow.document_id == document_id, Reference.document_id == document_id),
            )
            .order_by(FindingRow.id)
        ).all()
        return [
            GateInput(
                row.id,
                ref.doi_source if ref is not None else None,
                finding_match_distance(row, ref),
            )
            for row, ref in rows
        ]

    def apply_gate(
        self, finding_id: int, decision: GateDecision, *, now: datetime, review_ttl: timedelta
    ) -> None:
        row = self._session.get(FindingRow, finding_id)
        if row is None:
            raise LookupError(f"finding {finding_id} not found")
        if row.gate_status != GateStatus.UNGATED:
            raise ValueError(f"finding {finding_id} is {row.gate_status}, not ungated")
        row.gate_status = decision.status.value
        row.confidence = decision.confidence
        row.gated_at = now
        row.expires_at = now + review_ttl if decision.status is GateStatus.PENDING_REVIEW else None
        self._session.flush()


class NotificationRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def family_sent(self, work_family_id: str) -> bool:
        return self._session.get(SentFamily, work_family_id) is not None

    def failed_count(self, document_id: int) -> int:
        return (
            self._session.scalar(
                select(func.count())
                .select_from(Notification)
                .where(
                    Notification.document_id == document_id,
                    Notification.status == DeliveryStatus.FAILED.value,
                )
            )
            or 0
        )

    def record(
        self,
        document_id: int,
        finding_ids: Sequence[int],
        result: DeliveryResult,
        *,
        recipient_policy: str,
        now: datetime,
    ) -> int:
        doc = self._session.get(Document, document_id)
        if doc is None:
            raise LookupError(f"document {document_id} not found")
        sent = result.status is DeliveryStatus.SENT
        row = Notification(
            document_id=document_id,
            recipient_policy=recipient_policy,
            status=result.status.value,
            provider_msg_id=result.provider_msg_id,
            sent_at=now if sent else None,
        )
        self._session.add(row)
        self._session.flush()
        self._session.add_all(
            NotificationFinding(notification_id=row.id, finding_id=fid) for fid in finding_ids
        )
        if sent:
            self._session.add(SentFamily(work_family_id=doc.work_family_id, notification_id=row.id))
        self._session.flush()
        return row.id


class SyncStateRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def get(self, source: str) -> dict[str, Any] | None:
        row = self._session.get(SyncState, source)
        return None if row is None else dict(row.cursor_json)

    def set(self, source: str, cursor: dict[str, Any]) -> None:
        row = self._session.get(SyncState, source)
        if row is None:
            self._session.add(SyncState(source=source, cursor_json=cursor))
        else:
            row.cursor_json = cursor
        self._session.flush()


class PipelineRunRepo:
    def __init__(self, session: Session) -> None:
        self._session = session

    def start(self, *, stage: str, source: str | None, run_id: str) -> int:
        row = PipelineRun(stage=stage, source=source, meta_json={"run_id": run_id})
        self._session.add(row)
        self._session.flush()
        return row.id

    def finish(
        self, run_pk: int, *, items_processed: int, errors_count: int, meta: dict[str, Any]
    ) -> None:
        row = self._session.get(PipelineRun, run_pk)
        if row is None:
            raise LookupError(f"pipeline run {run_pk} not found")
        row.finished_at = datetime.now(UTC)
        row.items_processed = items_processed
        row.errors_count = errors_count
        row.meta_json = {**row.meta_json, **meta}
        self._session.execute(delete(RunActivity).where(RunActivity.run_pk == run_pk))
        self._session.flush()
