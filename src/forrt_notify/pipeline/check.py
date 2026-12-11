import time
from collections import Counter
from collections.abc import Callable, Collection, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

import structlog
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.checks.base import CheckModule
from forrt_notify.logging import get_logger
from forrt_notify.models.repositories import (
    DocumentRepo,
    ErrorRepo,
    FindingRepo,
    PipelineRunRepo,
    ReferenceRepo,
)
from forrt_notify.pipeline.problems import record_problem

STAGE = "check"


@dataclass(frozen=True)
class CheckResult:
    run_id: str
    checked: int
    findings: dict[str, int]
    errors: int
    stopped_early: bool
    stop_reason: str | None = None


def run_checks(
    session_factory: sessionmaker[Session],
    *,
    modules: Sequence[CheckModule],
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
    document_ids: Collection[int] | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> CheckResult:
    with structlog.contextvars.bound_contextvars(run_id=run_id, stage=STAGE):
        return _run_checks(
            session_factory,
            modules=modules,
            limit=limit,
            max_seconds=max_seconds,
            run_id=run_id,
            clock=clock,
            document_ids=document_ids,
            now=now,
        )


def _run_checks(
    session_factory: sessionmaker[Session],
    *,
    modules: Sequence[CheckModule],
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float],
    document_ids: Collection[int] | None,
    now: Callable[[], datetime],
) -> CheckResult:
    log = get_logger()

    with session_factory.begin() as session:
        run_pk = PipelineRunRepo(session).start(stage=STAGE, source=None, run_id=run_id)

    checked = errors = 0
    findings: Counter[str] = Counter()
    stopped_early = False
    stop_reason: str | None = None
    in_flight = False

    def result() -> CheckResult:
        return CheckResult(
            run_id=run_id,
            checked=checked,
            findings=dict(findings),
            errors=errors,
            stopped_early=stopped_early,
            stop_reason=stop_reason,
        )

    try:
        try:
            for module in modules:
                module.refresh_reference_data()
        except Exception as exc:
            stopped_early = True
            stop_reason = "reference_data_unavailable"
            errors += 1
            log.error("check_reference_data_unavailable", error=repr(exc))
        else:
            with session_factory() as session:
                queue = DocumentRepo(session).pending_for_check(limit, document_ids=document_ids)
            started = clock()
            for index, (document_id, doc) in enumerate(queue):
                # index > 0 ensures progress; budget is checked between documents only.
                if index and max_seconds is not None and clock() - started >= max_seconds:
                    stopped_early = True
                    stop_reason = "time_budget"
                    log.warning("check_budget_exhausted", unprocessed=len(queue) - index)
                    break
                with structlog.contextvars.bound_contextvars(document_id=document_id):
                    try:
                        with session_factory() as session:
                            refs = ReferenceRepo(session).list_for_document(document_id)
                        found = {module.name: module.check(doc, refs) for module in modules}
                        with session_factory.begin() as session:
                            reference_ids = ReferenceRepo(session).reference_ids_by_doi(document_id)
                            for name, module_findings in found.items():
                                FindingRepo(session).add(
                                    document_id, name, module_findings, reference_ids
                                )
                            DocumentRepo(session).set_status(document_id, "checked")
                            ErrorRepo(session).clear(document_id)
                    except Exception as exc:
                        errors += 1
                        log.error("check_failed", error=repr(exc))
                        record_problem(
                            session_factory, document_id, STAGE, type(exc).__name__[:64], now()
                        )
                        continue
                checked += 1
                for name, module_findings in found.items():
                    if module_findings:
                        findings[name] += len(module_findings)
    except BaseException as exc:
        errors += 1
        in_flight = True
        log.error("check_failed", error=repr(exc))
        raise
    finally:
        final_result = result()
        try:
            with session_factory.begin() as session:
                PipelineRunRepo(session).finish(
                    run_pk,
                    items_processed=checked,
                    errors_count=errors,
                    meta={
                        "run_id": run_id,
                        "findings": dict(findings),
                        "stopped_early": stopped_early,
                        "stop_reason": stop_reason,
                    },
                )
        except Exception as finish_exc:
            if not in_flight:
                raise
            log.error("finish_failed", error=repr(finish_exc))

    log.info("check_done", **asdict(final_result))
    return final_result
