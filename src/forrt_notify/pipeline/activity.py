import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.db import RunActivity
from forrt_notify.redact import redact

DETAIL_MAX = 300


def utc_now() -> datetime:
    return datetime.now(UTC)


class Reporter(Protocol):
    def report(
        self,
        step: str,
        *,
        document_id: int | None = None,
        detail: str | None = None,
        position: int | None = None,
        total: int | None = None,
    ) -> None: ...


class NullReporter:
    def report(
        self,
        step: str,
        *,
        document_id: int | None = None,
        detail: str | None = None,
        position: int | None = None,
        total: int | None = None,
    ) -> None:
        return None


class ActivityReporter:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        run_pk: int,
        *,
        now: Callable[[], datetime] = utc_now,
        clock: Callable[[], float] = time.monotonic,
        min_interval: float = 1.0,
    ) -> None:
        self._session_factory = session_factory
        self._run_pk = run_pk
        self._now = now
        self._clock = clock
        self._min_interval = min_interval
        self._last_write: float | None = None
        self._last_key: tuple[str, int | None] | None = None

    def report(
        self,
        step: str,
        *,
        document_id: int | None = None,
        detail: str | None = None,
        position: int | None = None,
        total: int | None = None,
    ) -> None:
        key = (step, document_id)
        tick = self._clock()
        if (
            key == self._last_key
            and self._last_write is not None
            and tick - self._last_write < self._min_interval
        ):
            return
        try:
            with self._session_factory.begin() as session:
                session.merge(
                    RunActivity(
                        run_pk=self._run_pk,
                        document_id=document_id,
                        step=step,
                        detail=None if detail is None else redact(detail, DETAIL_MAX),
                        position=position,
                        total=total,
                        updated_at=self._now(),
                    )
                )
        except Exception as exc:
            get_logger().error("activity_report_failed", error_type=type(exc).__name__)
        # Set on failure too, so a locked database is not retried (and waited on) every call.
        self._last_write = tick
        self._last_key = key
