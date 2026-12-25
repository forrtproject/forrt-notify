import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.logging import get_logger
from forrt_notify.models.db import PipelineRun

LEASE_STAGE = "lease"
LEASE_MARGIN_SECONDS = 1800
HEARTBEAT = timedelta(minutes=5)


class LeaseHeld(Exception):
    def __init__(self, holder: str, expires_at: datetime) -> None:
        super().__init__(f"pipeline busy: held by {holder} until {expires_at.isoformat()}")
        self.holder = holder
        self.expires_at = expires_at


def _active(session: Session) -> list[PipelineRun]:
    stmt = sa.select(PipelineRun).where(
        PipelineRun.stage == LEASE_STAGE, PipelineRun.finished_at.is_(None)
    )
    return list(session.scalars(stmt))


def _expires_at(row: PipelineRun) -> datetime:
    return datetime.fromisoformat(row.meta_json["expires_at"])


def cap_budget(max_seconds: float | None, ttl_minutes: float) -> float:
    ceiling = max(ttl_minutes * 60 - LEASE_MARGIN_SECONDS, 0.0)
    return ceiling if max_seconds is None else min(max_seconds, ceiling)


def acquire_lease(
    session_factory: sessionmaker[Session], *, holder: str, ttl: timedelta, now: datetime
) -> int:
    for attempt in (1, 2):
        try:
            with session_factory.begin() as session:
                for row in _active(session):
                    if _expires_at(row) <= now:
                        row.finished_at = now
                        row.meta_json = {**row.meta_json, "expired": True}
                session.flush()
                live = _active(session)
                if live:
                    raise LeaseHeld(live[0].meta_json["holder"], _expires_at(live[0]))
                lease = PipelineRun(
                    stage=LEASE_STAGE,
                    started_at=now,
                    meta_json={"holder": holder, "expires_at": (now + ttl).isoformat()},
                )
                session.add(lease)
                session.flush()
                return lease.id
        except IntegrityError:
            with session_factory() as session:
                current = _active(session)
            if current:
                raise LeaseHeld(current[0].meta_json["holder"], _expires_at(current[0])) from None
            if attempt == 2:
                raise
    raise AssertionError("unreachable")


def renew_lease(
    session_factory: sessionmaker[Session], lease_id: int, *, ttl: timedelta, now: datetime
) -> None:
    with session_factory.begin() as session:
        row = session.get(PipelineRun, lease_id)
        if row is not None and row.finished_at is None:
            row.meta_json = {**row.meta_json, "expires_at": (now + ttl).isoformat()}


def release_lease(session_factory: sessionmaker[Session], lease_id: int, *, now: datetime) -> None:
    with session_factory.begin() as session:
        row = session.get(PipelineRun, lease_id)
        if row is not None and row.finished_at is None:
            row.finished_at = now


@contextmanager
def pipeline_lease(
    session_factory: sessionmaker[Session],
    *,
    holder: str,
    ttl: timedelta,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
    heartbeat: timedelta = HEARTBEAT,
) -> Iterator[Callable[[], None]]:
    lease_id = acquire_lease(session_factory, holder=holder, ttl=ttl, now=now())

    def renew() -> None:
        renew_lease(session_factory, lease_id, ttl=ttl, now=now())

    stop = threading.Event()
    # The run's own time budget uses a clock that pauses while the machine sleeps.
    beat = threading.Thread(
        target=_keep_alive, args=(renew, stop, heartbeat), name="lease-heartbeat", daemon=True
    )
    beat.start()
    try:
        yield renew
    finally:
        stop.set()
        beat.join()
        release_lease(session_factory, lease_id, now=now())


def _keep_alive(renew: Callable[[], None], stop: threading.Event, every: timedelta) -> None:
    while not stop.wait(every.total_seconds()):
        try:
            renew()
        except Exception as exc:
            get_logger().warning("lease_renew_failed", error=repr(exc))
