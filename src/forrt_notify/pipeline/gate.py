import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.config import GatingSettings
from forrt_notify.gating import GateStatus
from forrt_notify.gating.citation_check import gate_reference
from forrt_notify.http import TransientHTTPError
from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.repositories import (
    DocumentRepo,
    ErrorRepo,
    FindingRepo,
    PipelineRunRepo,
)
from forrt_notify.parsing import CitationSource
from forrt_notify.pipeline.activity import ActivityReporter
from forrt_notify.pipeline.problems import failure_message, record_problem

STAGE = "gate"


@dataclass(frozen=True)
class GateResult:
    run_id: str
    gated: int
    outcomes: dict[str, int]
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def _pending_detail(session_factory: sessionmaker[Session], document_id: int) -> str | None:
    # Report-only read: a failure here must never count as a gate error.
    try:
        with session_factory() as session:
            return f"{len(FindingRepo(session).ungated_for_document(document_id))} findings"
    except Exception:
        return None


def run_gate(
    session_factory: sessionmaker[Session],
    *,
    settings: GatingSettings,
    citations: CitationSource,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    clock: Callable[[], float] = time.monotonic,
    document_ids: Collection[int] | None = None,
) -> GateResult:
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE):
        return _run_gate(
            session_factory,
            settings=settings,
            citations=citations,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            now=now,
            clock=clock,
            document_ids=document_ids,
        )


def _run_gate(
    session_factory: sessionmaker[Session],
    *,
    settings: GatingSettings,
    citations: CitationSource,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    now: Callable[[], datetime],
    clock: Callable[[], float],
    document_ids: Collection[int] | None,
) -> GateResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)
    reporter = ActivityReporter(session_factory, run_pk)

    gated = errors = 0
    outcomes: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    stop_detail: str | None = None
    in_flight = False

    def result() -> GateResult:
        return GateResult(
            run_id=run_id,
            gated=gated,
            outcomes=dict(outcomes),
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    try:
        with session_factory() as session:
            queue = DocumentRepo(session).pending_for_gate(limit, document_ids=document_ids)
        started = clock()
        for index, (document_id, _doc) in enumerate(queue):
            # index > 0 ensures progress; budget is checked between documents only.
            if index and max_seconds is not None and clock() - started >= max_seconds:
                stopped_early = True
                stop_reason = "time_budget"
                log.warning("gate_budget_exhausted", unprocessed=len(queue) - index)
                break
            with structlog.contextvars.bound_contextvars(document_id=document_id):
                doc_outcomes: Counter[str] = Counter()
                try:
                    reporter.report(
                        "gating",
                        document_id=document_id,
                        detail=_pending_detail(session_factory, document_id),
                        position=index + 1,
                        total=len(queue),
                    )
                    with session_factory() as session:
                        items = FindingRepo(session).ungated_for_document(document_id)
                    decisions = [
                        (
                            item,
                            gate_reference(
                                item.raw_citation,
                                item.doi,
                                item.match_distance,
                                citations=citations,
                                settings=settings,
                            ),
                        )
                        for item in items
                    ]
                    with session_factory.begin() as session:
                        gated_at = now()
                        repo = FindingRepo(session)
                        for item, decision in decisions:
                            repo.apply_gate(item.finding_id, decision, now=gated_at)
                            doc_outcomes[decision.status.value] += 1
                            if decision.status is GateStatus.REJECTED:
                                log.info(
                                    "finding_auto_rejected",
                                    finding_id=item.finding_id,
                                    reason=decision.reason,
                                )
                        passed = doc_outcomes[GateStatus.AUTO_PASS.value] > 0
                        DocumentRepo(session).set_status(
                            document_id, "gated" if passed else "nothing_to_send"
                        )
                        ErrorRepo(session).clear(document_id)
                except TransientHTTPError as exc:
                    stopped_early = True
                    stop_reason = "lookup_unavailable"
                    stop_detail = failure_message(exc)
                    log.warning("gate_transient_error", error=repr(exc))
                    break
                except Exception as exc:
                    errors += 1
                    log_failure(log, "gate_failed", exc)
                    record_problem(
                        session_factory,
                        document_id,
                        STAGE,
                        type(exc).__name__[:64],
                        now(),
                        failure_message(exc),
                    )
                    continue
            gated += 1
            outcomes.update(doc_outcomes)
    except BaseException as exc:
        errors += 1
        in_flight = True
        log_failure(log, "gate_failed", exc)
        raise
    finally:
        final_result = result()
        try:
            with session_factory.begin() as session:
                PipelineRunRepo(session).finish(
                    run_pk,
                    items_processed=gated,
                    errors_count=errors,
                    meta={
                        "run_id": run_id,
                        "outcomes": dict(outcomes),
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                        "stop_detail": stop_detail,
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.exception("finish_failed", error_type=type(finish_exc).__name__)

    log.info("gate_done", **asdict(final_result))
    return final_result
