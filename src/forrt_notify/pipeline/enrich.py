import time
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.http import TransientHTTPError
from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.repositories import (
    ArtifactRepo,
    DocumentRepo,
    ErrorRepo,
    PipelineRunRepo,
    ReferenceRepo,
)
from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing import (
    CitationSource,
    DoiLookup,
    JatsParseError,
    TeiCache,
    TeiParseError,
    enrich_reference,
    parse_cached_references,
)
from forrt_notify.parsing.lookup_cache import CachedLookup
from forrt_notify.pipeline.activity import ActivityReporter
from forrt_notify.pipeline.problems import failure_message, record_problem

STAGE = "enrich"
LOOKUP_SOURCES = ("crossref", "openalex")


@dataclass(frozen=True)
class EnrichResult:
    run_id: str
    enriched: int
    references: int
    dois_found: dict[str, int]
    distances: int
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def run_enrich(
    session_factory: sessionmaker[Session],
    *,
    lookups: Sequence[DoiLookup],
    citations: CitationSource,
    cache: TeiCache,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
    document_ids: Collection[int] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> EnrichResult:
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE):
        return _run_enrich(
            session_factory,
            lookups=lookups,
            citations=citations,
            cache=cache,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            clock=clock,
            document_ids=document_ids,
            now=now,
        )


def _run_enrich(
    session_factory: sessionmaker[Session],
    *,
    lookups: Sequence[DoiLookup],
    citations: CitationSource,
    cache: TeiCache,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float],
    document_ids: Collection[int] | None,
    now: Callable[[], datetime],
) -> EnrichResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)
    reporter = ActivityReporter(session_factory, run_pk)

    cache_before = _cache_counts(lookups)
    enriched = references = distances = errors = 0
    dois_found: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    stop_detail: str | None = None
    in_flight = False

    def result() -> EnrichResult:
        return EnrichResult(
            run_id=run_id,
            enriched=enriched,
            references=references,
            dois_found=dict(dois_found),
            distances=distances,
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    try:
        with session_factory() as session:
            queue = DocumentRepo(session).pending_for_enrich(limit, document_ids=document_ids)
        started = clock()
        for index, (document_id, _) in enumerate(queue):
            # index > 0 ensures progress; budget is checked between documents only.
            if index and max_seconds is not None and clock() - started >= max_seconds:
                stopped_early = True
                stop_reason = "time_budget"
                log.warning("enrich_budget_exhausted", unprocessed=len(queue) - index)
                break
            with structlog.contextvars.bound_contextvars(document_id=document_id):
                try:
                    stored = _load_references(session_factory, document_id, cache)
                    out: list[ExtractedReference] = []
                    for i, ref in enumerate(stored, 1):
                        reporter.report(
                            "looking_up",
                            document_id=document_id,
                            detail=f"Reference {i} of {len(stored)}: {ref.raw_citation}",
                            position=index + 1,
                            total=len(queue),
                        )
                        out.append(enrich_reference(ref, lookups=lookups, citations=citations))
                    with session_factory.begin() as session:
                        ReferenceRepo(session).update_enrichment(document_id, out)
                        DocumentRepo(session).set_status(document_id, "enriched")
                        ErrorRepo(session).clear(document_id)
                except TransientHTTPError as exc:
                    stopped_early = True
                    stop_reason = "lookup_unavailable"
                    stop_detail = failure_message(exc)
                    log.warning("enrich_transient_error", error=repr(exc))
                    break
                except Exception as exc:
                    errors += 1
                    log_failure(log, "enrich_failed", exc)
                    record_problem(
                        session_factory,
                        document_id,
                        STAGE,
                        type(exc).__name__[:64],
                        now(),
                        failure_message(exc),
                    )
                    continue
            enriched += 1
            references += len(out)
            distances += sum(r.match_distance is not None for r in out)
            for before, after in zip(stored, out, strict=True):
                if after.doi_source in LOOKUP_SOURCES and after.doi_source != before.doi_source:
                    dois_found[after.doi_source] += 1
    except BaseException as exc:
        errors += 1
        in_flight = True
        log_failure(log, "enrich_failed", exc)
        raise
    finally:
        final_result = result()
        try:
            with session_factory.begin() as session:
                PipelineRunRepo(session).finish(
                    run_pk,
                    items_processed=enriched,
                    errors_count=errors,
                    meta={
                        "run_id": run_id,
                        "references": references,
                        "dois_found": dict(dois_found),
                        "distances": distances,
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                        "stop_detail": stop_detail,
                        "lookup_cache": {
                            k: v - cache_before[k] for k, v in _cache_counts(lookups).items()
                        },
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.exception("finish_failed", error_type=type(finish_exc).__name__)

    log.info("enrich_done", **asdict(final_result))
    return final_result


def _cache_counts(lookups: Sequence[DoiLookup]) -> dict[str, int]:
    cached = [lookup for lookup in lookups if isinstance(lookup, CachedLookup)]
    return {
        "hits": sum(lookup.hits for lookup in cached),
        "misses": sum(lookup.misses for lookup in cached),
    }


def _load_references(
    session_factory: sessionmaker[Session], document_id: int, cache: TeiCache
) -> list[ExtractedReference]:
    with session_factory() as session:
        stored = ReferenceRepo(session).list_for_document(document_id)
        latest = ArtifactRepo(session).latest_for_document(document_id)
    cached = _read_cached(document_id, latest, cache) if stored else {}
    return [
        r.model_copy(update={"title": c.title, "authors": c.authors, "year": c.year})
        if (c := cached.get(r.ref_index))
        else r
        for r in stored
    ]


def _read_cached(
    document_id: int, latest: tuple[str, str] | None, cache: TeiCache
) -> dict[int, ExtractedReference]:
    log = get_logger()
    if latest is None:
        log.warning("enrich_no_artifact")
        return {}
    sha, tei_ref = latest
    try:
        fmt = TeiCache.format_of(tei_ref)
        text = cache.get(document_id, sha, fmt)
        if text is None:
            log.warning("enrich_cache_missing", tei_ref=tei_ref)
            return {}
        return {r.ref_index: r for r in parse_cached_references(text, fmt)}
    except (ValueError, TeiParseError, JatsParseError) as exc:
        log.warning("enrich_cache_unreadable", tei_ref=tei_ref, error=repr(exc))
        return {}
