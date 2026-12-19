import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime
from typing import Any

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.repositories import DocumentRepo, PipelineRunRepo, SyncStateRepo
from forrt_notify.models.schemas import RetiredStatus, SourceDocument
from forrt_notify.pipeline.activity import ActivityReporter
from forrt_notify.pipeline.retire import is_superseded, retire, retire_older_versions
from forrt_notify.sources.base import SourceAdapter

STAGE = "ingest"


@dataclass(frozen=True)
class IngestResult:
    fetched: int
    created: int
    updated: int
    filtered: int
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
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE, source=adapter.name):
        return _run_ingest(
            adapter,
            session_factory,
            start_date=start_date,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            clock=clock,
        )


def _run_ingest(
    adapter: SourceAdapter,
    session_factory: sessionmaker[Session],
    *,
    start_date: date,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
) -> IngestResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=adapter.name, run_id=run_id)
        cursor = _read_cursor(SyncStateRepo(session).get(adapter.name), start_date)
    reporter = ActivityReporter(session_factory, run_pk)

    def finish(items: int, errors: int, meta: dict[str, Any]) -> None:
        with session_factory.begin() as session:
            PipelineRunRepo(session).finish(
                run_pk, items_processed=items, errors_count=errors, meta=meta
            )

    fetched = created = updated = filtered = errors = 0
    stopped_early = False
    in_flight = False
    last_cursor: datetime | None = None
    try:
        reporter.report("fetching", detail=f"{adapter.name} since {cursor.date().isoformat()}")
        docs = sorted(adapter.fetch_since(cursor, limit=limit), key=_doc_cursor)
        fetched = len(docs)
        failed = False
        started = clock()
        for index, doc in enumerate(docs):
            elapsed = clock() - started
            # index > 0 guarantees progress even when the budget is already spent.
            if index and max_seconds is not None and elapsed >= max_seconds:
                stopped_early = True
                log.warning("ingest_budget_exhausted", unprocessed=len(docs) - index)
                break
            try:
                with session_factory.begin() as session:
                    retired_as = doc.retired_as
                    if retired_as is None and is_superseded(session, doc):
                        retired_as = RetiredStatus.OLD_VERSION
                    if retired_as is not None:
                        retire(session, doc, retired_as)
                    else:
                        document_id, was_created = DocumentRepo(session).upsert(doc)
                        retire_older_versions(session, doc)
                    # Cursor freezes after a failure so the next run re-fetches the failed doc.
                    if not failed:
                        SyncStateRepo(session).set(
                            adapter.name, {"cursor": _doc_cursor(doc).isoformat()}
                        )
            except Exception as exc:
                failed = True
                errors += 1
                log_failure(log, "upsert_failed", exc)
                continue
            if not failed:
                last_cursor = _doc_cursor(doc)
            if retired_as is not None:
                filtered += 1
                continue
            reporter.report(
                "saving",
                document_id=document_id,
                detail=doc.title,
                position=index + 1,
                total=fetched,
            )
            created += was_created
            updated += not was_created
    except BaseException as exc:
        errors += 1
        in_flight = True
        log_failure(log, "ingest_failed", exc)
        raise
    finally:
        result = IngestResult(
            fetched=fetched,
            created=created,
            updated=updated,
            filtered=filtered,
            errors=errors,
            cursor=last_cursor,
            stopped_early=stopped_early,
        )
        try:
            finish(created + updated, errors, asdict(result) | {"cursor": _iso(last_cursor)})
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.exception("finish_failed", error_type=type(finish_exc).__name__)

    log.info("ingest_done", **{k: v for k, v in asdict(result).items() if k != "cursor"})
    return result


def ingest_sources(
    names: Iterable[str],
    ingest_one: Callable[[str, float | None], IngestResult],
    *,
    max_seconds: float | None,
    clock: Callable[[], float] = time.monotonic,
) -> IngestResult:
    """Ingest each source in turn and add up the results; one failing does not stop the others."""
    started = clock()
    results: list[IngestResult] = []
    failures: list[Exception] = []
    for name in names:
        remaining = None if max_seconds is None else max(max_seconds - (clock() - started), 0)
        try:
            results.append(ingest_one(name, remaining))
        except Exception as exc:
            failures.append(exc)
    if not results:
        raise failures[-1]
    return IngestResult(
        fetched=sum(r.fetched for r in results),
        created=sum(r.created for r in results),
        updated=sum(r.updated for r in results),
        filtered=sum(r.filtered for r in results),
        errors=sum(r.errors for r in results) + len(failures),
        # Each source keeps its own cursor, so there is no shared one to report.
        cursor=results[0].cursor if len(results) == 1 and not failures else None,
        stopped_early=any(r.stopped_early for r in results),
    )


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.isoformat()
