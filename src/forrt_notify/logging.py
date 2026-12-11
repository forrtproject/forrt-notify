import sys
import uuid

import structlog

from forrt_notify.redact import redact, redact_secrets


def redact_event(
    _: structlog.types.WrappedLogger, __: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    return {k: redact_secrets(v) if isinstance(v, str) else v for k, v in event_dict.items()}


def configure_logging(*, json: bool) -> None:
    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if json
        else structlog.dev.ConsoleRenderer(exception_formatter=structlog.dev.plain_traceback)
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            redact_event,
            renderer,
        ],
        wrapper_class=structlog.stdlib.BoundLogger,
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=False,
    )


def log_failure(
    log: structlog.stdlib.BoundLogger,
    event: str,
    exc: BaseException,
    *,
    expected: tuple[type[BaseException], ...] = (),
) -> None:
    if isinstance(exc, KeyboardInterrupt | SystemExit):
        log.warning("interrupted")
    elif isinstance(exc, expected):
        log.error(event, error=redact(repr(exc)))
    else:
        log.exception(event, error_type=type(exc).__name__)


def get_logger(**context: str) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.get_logger().bind(**context)
    return logger


def new_run_id() -> str:
    return uuid.uuid4().hex
