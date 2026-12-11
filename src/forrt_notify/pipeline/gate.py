import time
from collections import Counter
from collections.abc import Callable, Collection
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.config import GatingSettings
from forrt_notify.gating import GateStatus, gate
from forrt_notify.gating.review_queue import ReviewQueue
from forrt_notify.logging import get_logger
from forrt_notify.models.repositories import (
    DocumentRepo,
    ErrorRepo,
    FindingRepo,
    PipelineRunRepo,
)
from forrt_notify.pipeline.problems import record_problem

STAGE = "gate"


@dataclass(frozen=True)
class GateResult:
    run_id: str
    gated: int
    outcomes: dict[str, int]
    expired: int
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def run_gate(
    session_factory: sessionmaker[Session],
    *,
    settings: GatingSettings,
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
    limit: int,
    max_seconds: float | None,
    run_id: str,
    now: Callable[[], datetime],
    clock: Callable[[], float],
    document_ids: Collection[int] | None,
) -> GateResult:
    log = get_logger()
    review_ttl = timedelta(days=settings.review_ttl_days)

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)

    gated = errors = expired = 0
    outcomes: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    in_flight = False

    def result() -> GateResult:
        return GateResult(
            run_id=run_id,
            gated=gated,
            outcomes=dict(outcomes),
            expired=expired,
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    try:
        with session_factory.begin() as session:
            expired = ReviewQueue(session).expire(now=now())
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
                    with session_factory.begin() as session:
                        gated_at = now()
                        repo = FindingRepo(session)
                        for item in repo.ungated_for_document(document_id):
                            decision = gate(
                                item.doi_source,
                                item.match_distance,
                                auto_pass_max=settings.auto_pass_max,
                                review_max=settings.review_max,
                            )
                            repo.apply_gate(
                                item.finding_id, decision, now=gated_at, review_ttl=review_ttl
                            )
                            doc_outcomes[decision.status.value] += 1
                            if decision.status is GateStatus.REJECTED:
                                log.info(
                                    "finding_auto_rejected",
                                    finding_id=item.finding_id,
                                    reason=decision.reason,
                                )
                        DocumentRepo(session).set_status(document_id, "gated")
                        ErrorRepo(session).clear(document_id)
                except Exception as exc:
                    errors += 1
                    log.error("gate_failed", error=repr(exc))
                    record_problem(
                        session_factory, document_id, STAGE, type(exc).__name__[:64], now()
                    )
                    continue
            gated += 1
            outcomes.update(doc_outcomes)
    except BaseException as exc:
        errors += 1
        in_flight = True
        log.error("gate_failed", error=repr(exc))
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
                        "expired": expired,
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.error("finish_failed", error=repr(finish_exc))

    log.info("gate_done", **asdict(final_result))
    return final_result
