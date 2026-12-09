from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from forrt_notify.models.db import Document, PipelineRun, SyncState
from forrt_notify.models.schemas import SourceDocument, WorkType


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
        row.related_dois = list(doc.related_dois)
        row.file_url = doc.file_url
        row.file_mime = doc.file_mime
        row.metadata_json = dict(doc.metadata)
        self._session.flush()
        return row.id, created

    def get_by_source_id(self, source_id: str) -> SourceDocument | None:
        row = self._session.scalar(select(Document).where(Document.source_id == source_id))
        if row is None:
            return None
        return SourceDocument(
            source=row.source,
            source_id=row.source_id,
            work_family_id=row.work_family_id,
            version=row.version,
            work_type=WorkType(row.work_type),
            provider=row.provider,
            title=row.title,
            doi=row.doi,
            related_dois=list(row.related_dois),
            landing_url=row.landing_url,
            file_url=row.file_url,
            file_mime=row.file_mime,
            published_at=row.published_at,
            metadata=dict(row.metadata_json),
        )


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
