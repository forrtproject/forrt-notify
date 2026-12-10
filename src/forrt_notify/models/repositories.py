from collections.abc import Collection
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, delete, func, or_, select, true
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Document,
    DocumentArtifact,
    DocumentRelatedDoi,
    PipelineRun,
    Reference,
    SyncState,
)
from forrt_notify.models.schemas import ExtractedReference, SourceDocument, WorkType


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

    def get_by_source_id(self, source_id: str) -> SourceDocument | None:
        row = self._session.scalar(select(Document).where(Document.source_id == source_id))
        return None if row is None else self._to_source_document(row)

    def pending_for_parse(
        self,
        limit: int,
        exclude_mime_types: Collection[str] = (),
        *,
        include_unsupported: bool = False,
    ) -> list[tuple[int, SourceDocument]]:
        condition: ColumnElement[bool] = Document.file_url.is_not(None)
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

    def pending_for_enrich(self, limit: int) -> list[tuple[int, SourceDocument]]:
        return self._with_status(("parsed",), true(), limit)

    def without_file(self, limit: int) -> list[tuple[int, SourceDocument]]:
        return self._ingested(Document.file_url.is_(None), limit)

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
        self._session.flush()
