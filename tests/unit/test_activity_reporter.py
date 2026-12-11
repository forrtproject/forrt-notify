import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from forrt_notify.models.db import Base, PipelineRun, RunActivity, make_session_factory
from forrt_notify.models.repositories import PipelineRunRepo
from forrt_notify.pipeline.activity import ActivityReporter, NullReporter


class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


@pytest.fixture
def sf():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


@pytest.fixture
def run_pk(sf):
    with sf.begin() as s:
        return PipelineRunRepo(s).start(stage="parse", source=None, run_id="r")


def row(sf):
    with sf() as s:
        return s.scalar(select(RunActivity))


def test_report_upserts_single_row(sf, run_pk):
    reporter = ActivityReporter(sf, run_pk, min_interval=0)
    reporter.report("downloading", detail="a", position=1, total=3)
    reporter.report("extracting", detail="b", position=2, total=3)
    with sf() as s:
        rows = s.scalars(select(RunActivity)).all()
    assert [(r.step, r.detail, r.position, r.total) for r in rows] == [("extracting", "b", 2, 3)]


def test_throttles_same_step_and_document_until_interval(sf, run_pk):
    clock = FakeClock()
    reporter = ActivityReporter(sf, run_pk, clock=clock, min_interval=1.0)
    reporter.report("looking_up", detail="one")
    clock.t = 0.5
    reporter.report("looking_up", detail="two")
    assert row(sf).detail == "one"
    clock.t = 1.0
    reporter.report("looking_up", detail="three")
    assert row(sf).detail == "three"


def test_step_change_writes_immediately(sf, run_pk):
    reporter = ActivityReporter(sf, run_pk, clock=FakeClock(), min_interval=60)
    reporter.report("downloading")
    reporter.report("extracting")
    assert row(sf).step == "extracting"


def test_document_change_writes_immediately(sf, run_pk):
    from forrt_notify.models.db import Document

    with sf.begin() as s:
        for n in (1, 2):
            s.add(
                Document(
                    source="x",
                    source_id=f"x{n}",
                    work_family_id=f"f{n}",
                    version=1,
                    work_type="preprint",
                    title="t",
                    landing_url="u",
                    status="ingested",
                    published_at=s.get(PipelineRun, run_pk).started_at,
                )
            )
    reporter = ActivityReporter(sf, run_pk, clock=FakeClock(), min_interval=60)
    reporter.report("checking", document_id=1)
    reporter.report("checking", document_id=2)
    assert row(sf).document_id == 2


def test_detail_truncated_to_300(sf, run_pk):
    ActivityReporter(sf, run_pk).report("looking_up", detail="x" * 500)
    assert len(row(sf).detail) == 300


def test_timestamp_comes_from_injected_now(sf, run_pk):
    from datetime import UTC, datetime

    stamp = datetime(2026, 12, 1, tzinfo=UTC)
    ActivityReporter(sf, run_pk, now=lambda: stamp).report("fetching")
    assert row(sf).updated_at == stamp


def test_db_error_is_swallowed_and_logged(run_pk, capsys):
    broken = make_session_factory(create_engine("sqlite://"))
    ActivityReporter(broken, run_pk).report("fetching")
    captured = capsys.readouterr()
    assert "activity_report_failed" in captured.out + captured.err


def test_failed_write_is_not_retried_within_the_window(sf, run_pk, monkeypatch):
    reporter = ActivityReporter(sf, run_pk, clock=FakeClock(), min_interval=60)
    with monkeypatch.context() as m:
        m.setattr(sf, "begin", lambda: (_ for _ in ()).throw(RuntimeError("down")))
        reporter.report("fetching")
    reporter.report("fetching")
    assert row(sf) is None
    reporter.report("looking_up")
    assert row(sf).step == "looking_up"


def test_detail_is_redacted(sf, run_pk):
    ActivityReporter(sf, run_pk).report("looking_up", detail="Reference 1: mail jane@uni.edu")
    assert "uni.edu" not in row(sf).detail


def test_null_reporter_accepts_report():
    assert NullReporter().report("x", document_id=1, detail="d", position=1, total=2) is None


def test_finish_deletes_activity_row(sf, run_pk):
    ActivityReporter(sf, run_pk).report("parsing")
    with sf.begin() as s:
        PipelineRunRepo(s).finish(run_pk, items_processed=0, errors_count=0, meta={})
    assert row(sf) is None
