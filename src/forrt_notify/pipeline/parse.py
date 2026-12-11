import tempfile
import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx
import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.config import ParsingSettings
from forrt_notify.http import TransientHTTPError
from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.repositories import (
    ArtifactRepo,
    DocumentRepo,
    ErrorRepo,
    PipelineRunRepo,
    ReferenceRepo,
)
from forrt_notify.models.schemas import SourceDocument
from forrt_notify.parsing import (
    CONVERTIBLE_MIME_TYPES,
    DownloadSkipped,
    GrobidClient,
    Skip,
    TeiCache,
    prepare_file,
)
from forrt_notify.parsing.document import extract_references
from forrt_notify.pipeline.activity import ActivityReporter, Reporter
from forrt_notify.pipeline.problems import failure_message, record_problem

STAGE = "parse"
_EXPECTED_ERRORS = (httpx.HTTPError, TransientHTTPError, DownloadSkipped)
KEEP_INGESTED = {"conversion_unavailable"}
UNSUPPORTED = "unsupported_format"
_EXTRACTORS = {"pdf": "GROBID", "jats": "JATS", "tei": "TEI"}

Progress = Callable[[str, str | None], None]


def _report_step(
    reporter: Reporter,
    document_id: int,
    step: str,
    detail: str | None,
    *,
    position: int,
    total: int,
) -> None:
    reporter.report(step, document_id=document_id, detail=detail, position=position, total=total)


@dataclass(frozen=True)
class ParseResult:
    run_id: str
    parsed: int
    skipped: dict[str, int]
    references: int
    cache_hits: int
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def run_parse(
    session_factory: sessionmaker[Session],
    *,
    download_client: httpx.Client,
    grobid: GrobidClient,
    cache: TeiCache,
    settings: ParsingSettings,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    soffice_bin: str | None,
    refetch: Callable[[str, str], SourceDocument | None] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    retry_unsupported: bool = False,
    document_ids: Collection[int] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> ParseResult:
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE):
        return _run_parse(
            session_factory,
            download_client=download_client,
            grobid=grobid,
            cache=cache,
            settings=settings,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            soffice_bin=soffice_bin,
            refetch=refetch,
            sleep=sleep,
            clock=clock,
            retry_unsupported=retry_unsupported,
            document_ids=document_ids,
            now=now,
        )


def _run_parse(
    session_factory: sessionmaker[Session],
    *,
    download_client: httpx.Client,
    grobid: GrobidClient,
    cache: TeiCache,
    settings: ParsingSettings,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    soffice_bin: str | None,
    refetch: Callable[[str, str], SourceDocument | None] | None,
    sleep: Callable[[float], None],
    clock: Callable[[], float],
    retry_unsupported: bool,
    document_ids: Collection[int] | None,
    now: Callable[[], datetime],
) -> ParseResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)
    reporter = ActivityReporter(session_factory, run_pk)

    parsed = references = cache_hits = errors = 0
    skipped: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    stop_detail: str | None = None
    in_flight = False

    def result() -> ParseResult:
        return ParseResult(
            run_id=run_id,
            parsed=parsed,
            skipped=dict(skipped),
            references=references,
            cache_hits=cache_hits,
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    def skip(document_id: int, reason: str, *, status: str | None) -> None:
        skipped[reason] += 1
        if status:
            with session_factory.begin() as session:
                DocumentRepo(session).set_status(document_id, status)
            record_problem(session_factory, document_id, STAGE, reason, now())
        log.info("document_skipped", reason=reason)

    try:
        with session_factory() as session:
            repo = DocumentRepo(session)
            exclude: frozenset[str] = frozenset()
            if soffice_bin is None:
                exclude = CONVERTIBLE_MIME_TYPES
                left_out = repo.count_pending_with_mime(exclude)
                if left_out:
                    log.warning("soffice_missing", left_out=left_out)
            missing = [(i, d, True) for i, d in repo.without_file(limit, document_ids=document_ids)]
            ready = [
                (i, d, False)
                for i, d in repo.pending_for_parse(
                    limit - len(missing),
                    exclude,
                    include_unsupported=retry_unsupported,
                    document_ids=document_ids,
                )
            ]
        queue = (missing + ready)[:limit]
        started = clock()
        for index, (document_id, doc, needs_refetch) in enumerate(queue):
            # index > 0 guarantees progress even when the budget is already spent.
            if index and max_seconds is not None and clock() - started >= max_seconds:
                stopped_early = True
                stop_reason = "time_budget"
                log.warning("parse_budget_exhausted", unprocessed=len(queue) - index)
                break
            if index:
                sleep(settings.request_delay_seconds)
            with structlog.contextvars.bound_contextvars(document_id=document_id):
                try:
                    if needs_refetch:
                        try:
                            fresh = refetch(doc.source, doc.source_id) if refetch else None
                        except httpx.HTTPStatusError as exc:
                            if not _is_permanent_4xx(exc):
                                raise
                            fresh = None
                        if fresh is None or not fresh.file_url:
                            skip(document_id, "no_file", status="skipped")
                            continue
                        with session_factory.begin() as session:
                            DocumentRepo(session).upsert(fresh)
                        doc = fresh
                    outcome = _parse_one(
                        session_factory,
                        document_id,
                        doc,
                        download_client=download_client,
                        grobid=grobid,
                        cache=cache,
                        settings=settings,
                        soffice_bin=soffice_bin,
                        sleep=sleep,
                        progress=partial(
                            _report_step,
                            reporter,
                            document_id,
                            position=index + 1,
                            total=len(queue),
                        ),
                    )
                except Exception as exc:
                    errors += 1
                    stopped_early = True
                    stop_reason = "parse_failed"
                    stop_detail = failure_message(exc)
                    log_failure(log, "parse_failed", exc, expected=_EXPECTED_ERRORS)
                    record_problem(
                        session_factory,
                        document_id,
                        STAGE,
                        type(exc).__name__[:64],
                        now(),
                        failure_message(exc),
                    )
                    break
                if isinstance(outcome, str):
                    skip(document_id, outcome, status=_skip_status(outcome, doc.file_mime))
                else:
                    parsed += 1
                    references += outcome[0]
                    cache_hits += outcome[1]
    except BaseException as exc:
        errors += 1
        in_flight = True
        log_failure(log, "parse_failed", exc)
        raise
    finally:
        final_result = result()
        try:
            with session_factory.begin() as session:
                PipelineRunRepo(session).finish(
                    run_pk,
                    items_processed=parsed + sum(skipped.values()),
                    errors_count=errors,
                    meta={
                        "run_id": run_id,
                        "skipped": dict(skipped),
                        "cache_hits": cache_hits,
                        "references": references,
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                        "stop_detail": stop_detail,
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.exception("finish_failed", error_type=type(finish_exc).__name__)

    log.info("parse_done", **asdict(final_result))
    return final_result


def _skip_status(reason: str, file_mime: str | None) -> str | None:
    if reason == UNSUPPORTED:
        return "unsupported"
    if reason in KEEP_INGESTED:
        # Wrong or missing MIME is not excluded from the queue, so park it for --retry-unsupported.
        return None if file_mime in CONVERTIBLE_MIME_TYPES else "unsupported"
    return "skipped"


def _is_permanent_4xx(exc: httpx.HTTPStatusError) -> bool:
    status = exc.response.status_code
    return 400 <= status < 500 and status != 429


def _parse_one(
    session_factory: sessionmaker[Session],
    document_id: int,
    doc: SourceDocument,
    *,
    download_client: httpx.Client,
    grobid: GrobidClient,
    cache: TeiCache,
    settings: ParsingSettings,
    soffice_bin: str | None,
    sleep: Callable[[float], None],
    progress: Progress,
) -> str | tuple[int, int]:
    """Return a skip reason, or (reference count, cache hits) once persisted."""
    assert doc.file_url is not None
    progress("downloading", doc.file_mime or "file")
    with tempfile.TemporaryDirectory(prefix="forrt_parse_") as workdir:
        prepared = prepare_file(
            download_client,
            doc.file_url,
            Path(workdir),
            settings,
            soffice_bin=soffice_bin,
            sleep=sleep,
            on_convert=lambda: progress("converting", f"{doc.file_mime or 'file'} → PDF"),
        )
        if isinstance(prepared, Skip):
            return prepared.reason
        hit = prepared.kind == "pdf" and cache.get(document_id, prepared.file_sha256) is not None
        progress("extracting", _EXTRACTORS.get(prepared.kind, prepared.kind))
        extracted = extract_references(prepared, grobid, cache, document_id)
        if isinstance(extracted, str):
            return extracted
        refs, doc_text, fmt = extracted

    progress("saving_references", f"{len(refs)} references")
    with session_factory.begin() as session:
        ReferenceRepo(session).replace(document_id, refs)
        # GROBID 204 yields no TEI, so there is nothing to reference.
        if doc_text is not None:
            ArtifactRepo(session).record(
                document_id,
                prepared.file_sha256,
                cache.ref_for(document_id, prepared.file_sha256, fmt),
                datetime.now(UTC),
            )
        DocumentRepo(session).set_status(document_id, "parsed")
        ErrorRepo(session).clear(document_id)
    return len(refs), int(hit)
