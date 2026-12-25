from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session, sessionmaker

from forrt_notify.models.db import PipelineRun, make_engine, make_session_factory
from forrt_notify.pipeline.lease import (
    LeaseHeld,
    acquire_lease,
    cap_budget,
    pipeline_lease,
    release_lease,
    renew_lease,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=180)


@pytest.fixture
def db_url(migrated_url: str, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(REPO_ROOT)
    return migrated_url


@pytest.fixture
def sf(db_url: str) -> sessionmaker[Session]:
    return make_session_factory(make_engine(db_url))


def test_second_acquire_raises_lease_held(sf):
    acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    with pytest.raises(LeaseHeld) as info:
        acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + timedelta(minutes=1))
    assert info.value.holder == "run-a"
    assert info.value.expires_at == NOW + TTL


def test_release_allows_reacquire(sf):
    lease_id = acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    release_lease(sf, lease_id, now=NOW)
    assert acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW) != lease_id


def test_expired_lease_is_taken_over(sf):
    old_id = acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    new_id = acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + TTL + timedelta(seconds=1))
    assert new_id != old_id
    with sf() as session:
        old = session.get(PipelineRun, old_id)
        assert old is not None
        assert old.finished_at is not None
        assert old.meta_json["expired"] is True


def test_lease_not_taken_before_expiry(sf):
    acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    with pytest.raises(LeaseHeld):
        acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + TTL - timedelta(seconds=1))


def test_lease_released_on_exception(sf):
    with pytest.raises(RuntimeError), pipeline_lease(sf, holder="run-a", ttl=TTL):
        raise RuntimeError("boom")
    acquire_lease(sf, holder="run-b", ttl=TTL, now=datetime.now(UTC))


def test_context_holds_lease_inside(sf):
    with pipeline_lease(sf, holder="run-a", ttl=TTL), pytest.raises(LeaseHeld):
        acquire_lease(sf, holder="run-b", ttl=TTL, now=datetime.now(UTC))


def test_index_rejects_two_active_leases(db_url: str):
    engine = make_engine(db_url)
    insert = sa.text(
        "INSERT INTO pipeline_runs (stage, started_at, items_processed, errors_count, meta_json) "
        "VALUES ('lease', '2026-12-10 12:00:00', 0, 0, '{}')"
    )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(insert)
        conn.execute(insert)


def test_run_stage_exits_3_when_busy(db_url: str, tmp_path: Path, monkeypatch):
    from typer.testing import CliRunner

    from forrt_notify.cli import app

    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "missing.env"))
    sf = make_session_factory(make_engine(db_url))
    acquire_lease(sf, holder="run-a", ttl=TTL, now=datetime.now(UTC))
    result = CliRunner().invoke(app, ["run", "--stage", "gate"])
    assert result.exit_code == 3
    assert "pipeline busy: held by run-a until" in result.output


def test_renew_extends_expiry(sf):
    lease_id = acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    later = NOW + timedelta(minutes=100)
    renew_lease(sf, lease_id, ttl=TTL, now=later)
    with pytest.raises(LeaseHeld) as info:
        acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + TTL + timedelta(seconds=1))
    assert info.value.expires_at == later + TTL


def test_pipeline_lease_yields_renew(sf):
    clock = [NOW]
    with pipeline_lease(sf, holder="run-a", ttl=TTL, now=lambda: clock[0]) as renew:
        clock[0] = NOW + timedelta(minutes=100)
        renew()
        with pytest.raises(LeaseHeld):
            acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + TTL + timedelta(seconds=1))


def test_unexpired_lease_blocks_even_without_unique_index(sf):
    acquire_lease(sf, holder="run-a", ttl=TTL, now=NOW)
    with sf.begin() as session:
        session.execute(sa.text("DROP INDEX IF EXISTS uq_pipeline_runs_active_lease"))
    with pytest.raises(LeaseHeld):
        acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + timedelta(minutes=1))


@pytest.mark.parametrize(
    ("requested", "expected"), [(None, 9000.0), (99999.0, 9000.0), (60.0, 60.0)]
)
def test_cap_budget(requested, expected):
    assert cap_budget(requested, 180) == expected


def test_cap_budget_never_negative():
    assert cap_budget(None, 10) == 0.0


def test_lease_released_on_keyboard_interrupt(sf):
    with pytest.raises(KeyboardInterrupt), pipeline_lease(sf, holder="run-a", ttl=TTL):
        raise KeyboardInterrupt
    acquire_lease(sf, holder="run-b", ttl=TTL, now=datetime.now(UTC))


def test_sigterm_handler_raises_keyboard_interrupt_and_is_restored(sf, db_url):
    import signal

    from forrt_notify.cli import _leased

    before = signal.getsignal(signal.SIGTERM)
    with pytest.raises(KeyboardInterrupt), _leased("r1", None):
        signal.raise_signal(signal.SIGTERM)
    assert signal.getsignal(signal.SIGTERM) == before
    acquire_lease(sf, holder="run-b", ttl=TTL, now=datetime.now(UTC))


def _active_expiry(sf) -> datetime | None:
    with sf() as session:
        row = session.scalars(
            sa.select(PipelineRun).where(
                PipelineRun.stage == "lease", PipelineRun.finished_at.is_(None)
            )
        ).first()
    return datetime.fromisoformat(row.meta_json["expires_at"]) if row else None


def _wait_for(condition, seconds: float = 3.0) -> bool:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_heartbeat_keeps_a_running_lease_alive(sf):
    clock = [NOW]
    beat = timedelta(milliseconds=10)
    with pipeline_lease(sf, holder="run-a", ttl=TTL, now=lambda: clock[0], heartbeat=beat):
        clock[0] = NOW + TTL
        assert _wait_for(lambda: _active_expiry(sf) == NOW + TTL + TTL)
        with pytest.raises(LeaseHeld):
            acquire_lease(sf, holder="run-b", ttl=TTL, now=NOW + TTL + timedelta(seconds=1))


def test_heartbeat_stops_when_the_lease_is_released(sf):
    import threading

    with pipeline_lease(sf, holder="run-a", ttl=TTL, heartbeat=timedelta(milliseconds=10)):
        pass
    assert not any(t.name == "lease-heartbeat" for t in threading.enumerate())
    assert _active_expiry(sf) is None


def test_failed_heartbeat_does_not_stop_the_run(sf, monkeypatch):
    import forrt_notify.pipeline.lease as lease

    calls = []

    def broken(*args, **kwargs):
        calls.append(1)
        raise sa.exc.OperationalError("renew", {}, Exception("database is locked"))

    monkeypatch.setattr(lease, "renew_lease", broken)
    with pipeline_lease(sf, holder="run-a", ttl=TTL, heartbeat=timedelta(milliseconds=10)):
        assert _wait_for(lambda: len(calls) >= 2)
    acquire_lease(sf, holder="run-b", ttl=TTL, now=datetime.now(UTC))
