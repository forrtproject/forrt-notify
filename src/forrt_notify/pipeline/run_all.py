import dataclasses
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from forrt_notify.logging import get_logger

STAGES = ("ingest", "parse", "enrich", "check", "gate", "deliver")


@dataclass(frozen=True)
class RunAllResult:
    run_id: str
    stages: dict[str, dict[str, Any]]
    errors: int


def _as_dict(result: Any) -> dict[str, Any]:
    payload = dataclasses.asdict(result)
    return {k: v.isoformat() if hasattr(v, "isoformat") else v for k, v in payload.items()}


def run_all(
    stage_runners: Mapping[str, Callable[[int, float | None], Any]],
    *,
    limit: int,
    max_seconds: float | None,
    run_id: str,
    clock: Callable[[], float] = time.monotonic,
    before_stage: Callable[[], None] | None = None,
) -> RunAllResult:
    log = get_logger()
    started = clock()
    stages: dict[str, dict[str, Any]] = {}
    errors = 0
    out_of_budget = False
    for name in STAGES:
        remaining = None if max_seconds is None else max_seconds - (clock() - started)
        if out_of_budget or (remaining is not None and remaining <= 0):
            out_of_budget = True
            stages[name] = {"skipped": "budget"}
            continue
        try:
            if before_stage is not None:
                before_stage()
            result = stage_runners[name](limit, remaining)
        except Exception as exc:
            log.error(
                "run_all_stage_failed",
                stage=name,
                error=repr(exc) if name != "deliver" else type(exc).__name__,
            )
            stages[name] = {"failed": type(exc).__name__}
            errors += 1
            continue
        stages[name] = _as_dict(result)
        errors += result.errors
    return RunAllResult(run_id=run_id, stages=stages, errors=errors)
