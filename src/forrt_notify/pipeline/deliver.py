import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.config import GatingSettings, NotificationSettings
from forrt_notify.delivery.base import DeliveryAborted, NotificationSink
from forrt_notify.gating.send_rule import find_ready
from forrt_notify.logging import get_logger, log_failure
from forrt_notify.models.repositories import (
    DocumentRepo,
    ErrorRepo,
    FindingRepo,
    NotificationRepo,
    PipelineRunRepo,
)
from forrt_notify.models.schemas import DeliveryResult, DeliveryStatus
from forrt_notify.pipeline.activity import ActivityReporter
from forrt_notify.pipeline.problems import record_problem
from forrt_notify.rendering.renderer import render

STAGE = "deliver"


@dataclass(frozen=True)
class DeliverResult:
    run_id: str
    delivered: int
    statuses: dict[str, int]
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def run_deliver(
    session_factory: sessionmaker[Session],
    *,
    sink: NotificationSink,
    gating: GatingSettings,
    notification: NotificationSettings,
    recipient_policy: str,
    max_attempts: int,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    clock: Callable[[], float] = time.monotonic,
) -> DeliverResult:
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE):
        return _run_deliver(
            session_factory,
            sink=sink,
            gating=gating,
            notification=notification,
            recipient_policy=recipient_policy,
            max_attempts=max_attempts,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            now=now,
            clock=clock,
        )


def _run_deliver(
    session_factory: sessionmaker[Session],
    *,
    sink: NotificationSink,
    gating: GatingSettings,
    notification: NotificationSettings,
    recipient_policy: str,
    max_attempts: int,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    now: Callable[[], datetime],
    clock: Callable[[], float],
) -> DeliverResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)
    reporter = ActivityReporter(session_factory, run_pk)

    delivered = errors = 0
    statuses: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    stop_detail: str | None = None
    in_flight = False

    def result() -> DeliverResult:
        return DeliverResult(
            run_id=run_id,
            delivered=delivered,
            statuses=dict(statuses),
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    def record(
        document_id: int,
        finding_ids: tuple[int, ...],
        outcome: DeliveryResult,
        *,
        final_status: str,
    ) -> None:
        with session_factory.begin() as session:
            NotificationRepo(session).record(
                document_id,
                finding_ids,
                outcome,
                recipient_policy=recipient_policy,
                now=now(),
            )
            DocumentRepo(session).set_status(document_id, final_status)
            if final_status == "notified":
                ErrorRepo(session).clear(document_id)
        statuses[outcome.status.value] += 1

    try:
        with session_factory() as session:
            ready = find_ready(
                session,
                now=now(),
                mixed_hold=timedelta(hours=gating.mixed_hold_hours),
                limit=limit,
            )
        started = clock()
        for index, (document_id, decision) in enumerate(ready):
            # index > 0 ensures progress; budget is checked between documents only.
            if index and max_seconds is not None and clock() - started >= max_seconds:
                stopped_early = True
                stop_reason = "time_budget"
                log.warning("deliver_budget_exhausted", unprocessed=len(ready) - index)
                break
            with structlog.contextvars.bound_contextvars(document_id=document_id):
                try:
                    reporter.report(
                        "delivering",
                        document_id=document_id,
                        detail=f"{len(decision.finding_ids)} findings",
                        position=index + 1,
                        total=len(ready),
                    )
                    with session_factory() as session:
                        doc = DocumentRepo(session).get(document_id)
                        attempts = NotificationRepo(session).failed_count(document_id)
                        family_sent = NotificationRepo(session).family_sent(doc.work_family_id)
                        findings = (
                            []
                            if family_sent
                            else FindingRepo(session).get_many(decision.finding_ids)
                        )
                    if attempts >= max_attempts:
                        with session_factory.begin() as session:
                            DocumentRepo(session).set_status(document_id, "delivery_failed")
                        record_problem(session_factory, document_id, STAGE, "parked", now())
                        statuses["parked"] += 1
                        log.warning("delivery_parked", attempts=attempts)
                        continue
                    if family_sent:
                        record(
                            document_id,
                            decision.finding_ids,
                            DeliveryResult(status=DeliveryStatus.SUPPRESSED, detail="family_sent"),
                            final_status="notified",
                        )
                        log.info("notification_suppressed", reason="family_sent")
                        delivered += 1
                        continue
                    payload = render(doc, findings, notification)
                    # Claimed before send: a crash afterwards leaves "delivering", never a re-send.
                    with session_factory.begin() as session:
                        DocumentRepo(session).set_status(document_id, "delivering")
                    outcome = sink.send(payload)
                except DeliveryAborted as exc:
                    errors += 1
                    stopped_early = True
                    stop_reason = "delivery_aborted"
                    stop_detail = type(exc).__name__
                    log.error("delivery_aborted", error_type=type(exc).__name__)
                    record(
                        document_id,
                        decision.finding_ids,
                        DeliveryResult(status=DeliveryStatus.FAILED),
                        final_status="gated",
                    )
                    break
                except Exception as exc:
                    errors += 1
                    log_failure(log, "deliver_failed", exc)
                    outcome = DeliveryResult(status=DeliveryStatus.FAILED)
                    record(document_id, decision.finding_ids, outcome, final_status="gated")
                    record_problem(
                        session_factory,
                        document_id,
                        STAGE,
                        type(exc).__name__[:64],
                        now(),
                    )
                    continue
                failed = outcome.status is DeliveryStatus.FAILED
                if failed:
                    errors += 1
                    log.error("deliver_failed")
                record(
                    document_id,
                    decision.finding_ids,
                    outcome,
                    final_status="gated" if failed else "notified",
                )
                if failed:
                    record_problem(
                        session_factory,
                        document_id,
                        STAGE,
                        "delivery_failed",
                        now(),
                    )
                if not failed:
                    delivered += 1
    except BaseException as exc:
        errors += 1
        in_flight = True
        log_failure(log, "deliver_failed", exc)
        raise
    finally:
        final_result = result()
        try:
            with session_factory.begin() as session:
                PipelineRunRepo(session).finish(
                    run_pk,
                    items_processed=delivered,
                    errors_count=errors,
                    meta={
                        "run_id": run_id,
                        "statuses": dict(statuses),
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                        "stop_detail": stop_detail,
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.exception("finish_failed", error_type=type(finish_exc).__name__)

    log.info("deliver_done", **asdict(final_result))
    return final_result
