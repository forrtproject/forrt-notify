import re
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.repositories import ErrorRepo
from forrt_notify.redact import redact

DEFAULT_MAX_FILE_MB = 50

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
    message: str | None = None,
) -> None:
    try:
        with session_factory.begin() as session:
            ErrorRepo(session).record(document_id, stage, reason, now, message)
    except Exception as exc:
        get_logger().error("error_record_failed", error_type=type(exc).__name__)


@dataclass(frozen=True)
class Explanation:
    title: str
    hint: str | None = None


RETRY_LATER = "Usually temporary; retry later."
_RATE_LIMIT_HINT = "The service allows only so many requests a day; add an API key or wait."
_TIMEOUTS = ("ReadTimeout", "ConnectTimeout", "TimeoutException")
_DATABASE_ERRORS = ("IntegrityError", "OperationalError")
_UNREADABLE_REFERENCES = ("TeiParseError", "JatsParseError", "tei_invalid", "jats_invalid")


def _is_rate_limited(message: str | None) -> bool:
    text = (message or "").lower()
    return bool(re.search(r"\b429\b|retry after", text))


def explain(
    stage: str,
    reason: str,
    message: str | None,
    *,
    attempts: int | None = None,
    max_file_mb: int = DEFAULT_MAX_FILE_MB,
) -> Explanation:
    fixed = {
        "no_file": Explanation("The preprint has no file on OSF."),
        "file_gone": Explanation("The file was removed from OSF."),
        "file_unavailable": Explanation("OSF could not serve the file.", RETRY_LATER),
        "too_large": Explanation(f"The file is over the {max_file_mb} MB limit."),
        "too_short": Explanation("The file has too little text to contain references."),
        "unreadable": Explanation("The PDF has no readable text (it may be scanned)."),
        "unsupported_format": Explanation("This file type cannot be read."),
        "conversion_unavailable": Explanation(
            "LibreOffice is not installed, so Word/ODT files cannot be converted.",
            "Install LibreOffice, then retry.",
        ),
        "conversion_failed": Explanation("LibreOffice could not convert the file to PDF."),
        "grobid_rejected": Explanation("GROBID could not extract references from this PDF."),
        "delivery_failed": Explanation("The notification could not be written."),
    }
    if reason in fixed:
        return fixed[reason]
    if reason == "parked":
        tries = "several" if attempts is None else str(attempts)
        return Explanation(f"Delivery failed {tries} times, so it was parked.")
    if reason in _TIMEOUTS:
        return Explanation("The server took too long to answer.", RETRY_LATER)
    if reason == "ConnectError":
        return Explanation(
            "Could not connect to the server.", "Check that GROBID / the network is up."
        )
    if reason == "TransientHTTPError":
        if _is_rate_limited(message):
            return Explanation("Rate limit reached.", _RATE_LIMIT_HINT)
        return Explanation("The service kept failing.")
    if reason == "HTTPStatusError":
        status = re.search(r"\b[1-5]\d\d\b", message or "")
        shown = f" ({status.group()})" if status else ""
        return Explanation(f"The server answered with an error{shown}.")
    if reason in _DATABASE_ERRORS:
        return Explanation("The database rejected the change.")
    if reason in _UNREADABLE_REFERENCES:
        return Explanation("The extracted references could not be read.")
    return Explanation(f"Failed with {reason}")


def explain_stop(stop_reason: str, detail: str | None) -> Explanation:
    if stop_reason == "time_budget":
        return Explanation("Ran out of time; the rest continues next run.")
    if stop_reason == "lookup_unavailable":
        hint = None
        if _is_rate_limited(detail):
            hint = (
                "OpenAlex daily limit used up: set ENRICHMENT__OPENALEX_API_KEY "
                "or wait until it resets."
                if "openalex" in (detail or "").lower()
                else _RATE_LIMIT_HINT
            )
        return Explanation("Crossref/OpenAlex lookups failed.", hint)
    if stop_reason == "reference_data_unavailable":
        return Explanation("The FLORA or Retraction Watch data could not be loaded.")
    if stop_reason == "parse_failed":
        return Explanation("A paper failed to parse and the run stopped.", "See Problems.")
    if stop_reason == "delivery_aborted":
        return Explanation("The delivery sink stopped the run.")
    return Explanation(f"Stopped: {stop_reason}")


def failure_message(exc: BaseException) -> str:
    return redact(str(exc))
