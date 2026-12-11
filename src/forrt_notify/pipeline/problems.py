from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.repositories import ErrorRepo

PARSE_SKIP_REASONS = frozenset(
    {
        "no_file",
        "file_gone",
        "file_unavailable",
        "too_large",
        "too_short",
        "unsupported_format",
        "conversion_unavailable",
        "conversion_failed",
        "grobid_rejected",
    }
)


def problem_kind(stage: str, reason: str) -> str:
    if stage == "parse" and reason in PARSE_SKIP_REASONS:
        return "skipped"
    if stage == "deliver" and reason == "parked":
        return "parked"
    return "failed"


def record_problem(
    session_factory: sessionmaker[Session],
    document_id: int,
    stage: str,
    reason: str,
    now: datetime,
) -> None:
    try:
        with session_factory.begin() as session:
            ErrorRepo(session).record(document_id, stage, reason, now)
    except Exception as exc:
        get_logger().error("error_record_failed", error_type=type(exc).__name__)
