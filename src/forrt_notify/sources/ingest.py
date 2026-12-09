import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.repositories import DocumentRepo, PipelineRunRepo, SyncStateRepo
from forrt_notify.models.schemas import SourceDocument
from forrt_notify.sources.base import SourceAdapter

STAGE = "ingest"


@dataclass(frozen=True)
class IngestResult:
    fetched: int
    created: int
    updated: int
    errors: int
    cursor: datetime | None
    stopped_early: bool


def _read_cursor(stored: dict[str, Any] | None, start_date: date) -> datetime:
    if stored and stored.get("cursor"):
        parsed = datetime.fromisoformat(stored["cursor"])
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    return datetime(start_date.year, start_date.month, start_date.day, tzinfo=UTC)


def _doc_cursor(doc: SourceDocument) -> datetime:
    raw = doc.metadata.get("sync_cursor")
    if raw is None:
        return doc.published_at
    parsed = datetime.fromisoformat(raw)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def run_ingest(
    adapter: SourceAdapter,
    session_factory: sessionmaker[Session],
    *,
    start_date: date,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
) -> IngestResult:
    log = get_logger(run_id=run_id, stage=STAGE, source=adapter.name)
    started = clock()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=adapter.name, run_id=run_id)
        cursor = _read_cursor(SyncStateRepo(session).get(adapter.name), start_date)

    def finish(items: int, errors: int, meta: dict[str, Any]) -> None:
        with session_factory.begin() as session:
            PipelineRunRepo(session).finish(
                run_pk, items_processed=items, errors_count=errors, meta=meta
            )

    fetched = created = updated = errors = 0
    stopped_early = False
    last_cursor: datetime | None = None
    try:
        docs = sorted(adapter.fetch_since(cursor, limit=limit), key=_doc_cursor)
        fetched = len(docs)
        failed = False
        for doc in docs:
            if max_seconds is not None and clock() - started >= max_seconds:
                stopped_early = True
                break
            try:
                with session_factory.begin() as session:
                    _, was_created = DocumentRepo(session).upsert(doc)
                    # Cursor freezes after a failure so the next run re-fetches the failed doc.
                    if not failed:
                        SyncStateRepo(session).set(
                            adapter.name, {"cursor": _doc_cursor(doc).isoformat()}
                        )
            except Exception as exc:
                failed = True
                errors += 1
                log.error("upsert_failed", document_id=doc.source_id, error=str(exc))
                continue
            created += was_created
            updated += not was_created
            if not failed:
                last_cursor = _doc_cursor(doc)
    except BaseException as exc:
        errors += 1
        log.error("ingest_failed", error=repr(exc))
        raise
    finally:
        result = IngestResult(
            fetched=fetched,
            created=created,
            updated=updated,
            errors=errors,
            cursor=last_cursor,
            stopped_early=stopped_early,
        )
        finish(created + updated, errors, asdict(result) | {"cursor": _iso(last_cursor)})

    log.info("ingest_done", **{k: v for k, v in asdict(result).items() if k != "cursor"})
    return result


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()
