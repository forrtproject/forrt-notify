import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
import structlog
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from typer.testing import CliRunner

from forrt_notify.cli import app
from forrt_notify.http import TransientHTTPError
from forrt_notify.logging import configure_logging, get_logger
from forrt_notify.models.db import (
    Document,
    PipelineRun,
    RunActivity,
)
from forrt_notify.models.repositories import DocumentRepo, PipelineRunRepo, SyncStateRepo
from forrt_notify.models.schemas import RetiredStatus, SourceDocument, WorkType
from forrt_notify.sources.ingest import IngestResult, ingest_sources, run_ingest

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures" / "osf"
API = "https://api.osf.io/v2"
START = datetime(2026, 9, 17, tzinfo=UTC).date()
T0 = datetime(2026, 10, 1, tzinfo=UTC)


def load(name: str):
    return json.loads((FIXTURES / name).read_text())


def make_doc(i: int) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"d{i}_v1",
        work_family_id=f"d{i}",
        version=1,
        work_type=WorkType.PREPRINT,
        title=f"Doc {i}",
        landing_url=f"https://example.org/d{i}",
        published_at=T0 + timedelta(days=i),
    )


class FakeAdapter:
    name = "fake"

    def __init__(self, docs=(), error: Exception | None = None, clock_jump=None):
        self.docs = list(docs)
        self.clock_jump = clock_jump
        self.error = error
        self.since: list[datetime] = []

    def fetch_since(self, since, *, limit):
        self.since.append(since)
        get_logger().info("adapter_event")
        if self.clock_jump:
            self.clock_jump()
        if self.error:
            raise self.error
        return self.docs

    def fetch_one(self, identifier):
        return None


def ingest(adapter, sf, **kw):
    return run_ingest(adapter, sf, start_date=START, limit=100, max_seconds=None, run_id="r1", **kw)


def stored_cursor(sf):
    with sf() as s:
        return SyncStateRepo(s).get("fake")


def test_first_run_uses_start_date_and_sets_cursor(session_factory):
    adapter = FakeAdapter([make_doc(i) for i in (1, 2, 3)])
    result = ingest(adapter, session_factory)
    assert adapter.since == [datetime(2026, 9, 17, tzinfo=UTC)]
    assert (result.fetched, result.created, result.updated, result.errors) == (3, 3, 0, 0)
    assert result.cursor == make_doc(3).published_at
    assert stored_cursor(session_factory) == {"cursor": make_doc(3).published_at.isoformat()}


def test_second_run_uses_cursor_and_is_idempotent(session_factory):
    docs = [make_doc(i) for i in (1, 2, 3)]
    ingest(FakeAdapter(docs), session_factory)
    adapter = FakeAdapter(docs)
    result = ingest(adapter, session_factory)
    assert adapter.since == [make_doc(3).published_at]
    assert (result.created, result.updated) == (0, 3)
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Document)) == 3


def test_sync_cursor_orders_docs_and_sets_cursor(session_factory):
    cursors = {1: T0 + timedelta(days=30), 2: T0 + timedelta(days=10), 3: T0 + timedelta(days=20)}
    docs = [
        make_doc(i).model_copy(update={"metadata": {"sync_cursor": cursors[i].isoformat()}})
        for i in (1, 2, 3)
    ]
    result = ingest(FakeAdapter(docs), session_factory)
    assert result.cursor == cursors[1]
    assert stored_cursor(session_factory) == {"cursor": cursors[1].isoformat()}
    with session_factory() as s:
        assert s.scalars(select(Document.source_id).order_by(Document.id)).all() == [
            "d2_v1",
            "d3_v1",
            "d1_v1",
        ]


def test_max_seconds_stops_early(session_factory):
    ticks = iter(range(0, 1000, 10))
    adapter = FakeAdapter([make_doc(i) for i in (1, 2, 3)])
    result = run_ingest(
        adapter,
        session_factory,
        start_date=START,
        limit=100,
        max_seconds=15,
        run_id="r1",
        clock=lambda: float(next(ticks)),
    )
    assert result.stopped_early is True
    assert result.created == 1
    assert result.cursor == make_doc(1).published_at
    assert stored_cursor(session_factory) == {"cursor": make_doc(1).published_at.isoformat()}
    with session_factory() as s:
        assert s.scalars(select(PipelineRun)).one().finished_at is not None


def test_slow_fetch_does_not_consume_budget_and_stores_one_doc(session_factory):
    now = [0.0]

    def tick() -> float:
        now[0] += 1000
        return now[0]

    adapter = FakeAdapter([make_doc(i) for i in (1, 2, 3)], clock_jump=tick)
    result = run_ingest(
        adapter,
        session_factory,
        start_date=START,
        limit=100,
        max_seconds=5,
        run_id="r1",
        clock=tick,
    )
    assert result.created == 1
    assert result.stopped_early is True
    assert result.cursor == make_doc(1).published_at
    assert stored_cursor(session_factory) == {"cursor": make_doc(1).published_at.isoformat()}


def test_budget_boundary_is_exclusive_of_elapsed_equal(session_factory):
    ticks = iter([0.0, 10.0, 20.0, 30.0])
    result = run_ingest(
        FakeAdapter([make_doc(i) for i in (1, 2, 3)]),
        session_factory,
        start_date=START,
        limit=100,
        max_seconds=10,
        run_id="r1",
        clock=lambda: next(ticks),
    )
    assert result.created == 1
    assert result.stopped_early is True


def test_budget_warning_reports_unprocessed_count(session_factory, capsys):
    structlog.reset_defaults()
    configure_logging(json=True)
    ticks = iter([0.0, 10.0, 20.0, 30.0])
    run_ingest(
        FakeAdapter([make_doc(i) for i in (1, 2, 3)]),
        session_factory,
        start_date=START,
        limit=100,
        max_seconds=10,
        run_id="r1",
        clock=lambda: next(ticks),
    )
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    warning = next(e for e in events if e["event"] == "ingest_budget_exhausted")
    assert warning["unprocessed"] == 2
    structlog.reset_defaults()


def test_adapter_logs_carry_run_context_and_it_is_cleared(session_factory, capsys):
    structlog.reset_defaults()
    configure_logging(json=True)
    ingest(FakeAdapter([make_doc(1)]), session_factory)
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines()]
    event = next(e for e in events if e["event"] == "adapter_event")
    assert (event["run_id"], event["stage"], event["source"]) == ("r1", "ingest", "fake")
    assert structlog.contextvars.get_contextvars() == {}
    structlog.reset_defaults()


def test_finish_failure_does_not_mask_original_error(session_factory, monkeypatch):
    def broken_finish(self, *args, **kwargs):
        raise RuntimeError("finish broke")

    monkeypatch.setattr(PipelineRunRepo, "finish", broken_finish)
    with pytest.raises(TransientHTTPError):
        ingest(FakeAdapter(error=TransientHTTPError("boom")), session_factory)


def test_finish_failure_without_prior_error_propagates(session_factory, monkeypatch):
    def broken_finish(self, *args, **kwargs):
        raise RuntimeError("finish broke")

    monkeypatch.setattr(PipelineRunRepo, "finish", broken_finish)
    with pytest.raises(RuntimeError, match="finish broke"):
        ingest(FakeAdapter([make_doc(1)]), session_factory)


def test_transient_error_reraises_and_closes_run(session_factory):
    ingest(FakeAdapter([make_doc(1)]), session_factory)
    before = stored_cursor(session_factory)
    with pytest.raises(TransientHTTPError):
        ingest(FakeAdapter(error=TransientHTTPError("boom")), session_factory)
    assert stored_cursor(session_factory) == before
    with session_factory() as s:
        run = s.scalars(select(PipelineRun).order_by(PipelineRun.id.desc())).first()
        assert run.finished_at is not None
        assert run.errors_count == 1


def _fail_on(monkeypatch, source_id):
    real = DocumentRepo.upsert

    def flaky(self, doc):
        if doc.source_id == source_id:
            raise IntegrityError("insert", {}, Exception("duplicate"))
        return real(self, doc)

    monkeypatch.setattr(DocumentRepo, "upsert", flaky)


def test_failed_document_is_skipped_and_cursor_stops_before_it(session_factory, monkeypatch):
    _fail_on(monkeypatch, "d2_v1")
    result = ingest(FakeAdapter([make_doc(i) for i in (1, 2, 3)]), session_factory)
    assert (result.created, result.errors) == (2, 1)
    assert result.cursor == make_doc(1).published_at
    with session_factory() as s:
        assert set(s.scalars(select(Document.source_id))) == {"d1_v1", "d3_v1"}
    assert stored_cursor(session_factory) == {"cursor": make_doc(1).published_at.isoformat()}


def test_first_document_failing_leaves_cursor_unset(session_factory, monkeypatch):
    _fail_on(monkeypatch, "d1_v1")
    adapter = FakeAdapter([make_doc(i) for i in (1, 2)])
    result = ingest(adapter, session_factory)
    assert (result.created, result.errors, result.cursor) == (1, 1, None)
    assert stored_cursor(session_factory) is None
    ingest(adapter, session_factory)
    assert adapter.since[-1] == datetime(2026, 9, 17, tzinfo=UTC)


def test_unexpected_error_still_finishes_run(session_factory, monkeypatch):
    def boom(self, doc):
        raise KeyboardInterrupt

    monkeypatch.setattr(DocumentRepo, "upsert", boom)
    with pytest.raises(KeyboardInterrupt):
        ingest(FakeAdapter([make_doc(1)]), session_factory)
    with session_factory() as s:
        run = s.scalars(select(PipelineRun)).one()
        assert run.finished_at is not None
        assert run.errors_count == 1


def test_error_outside_upsert_still_finishes_run(session_factory):
    adapter = FakeAdapter([make_doc(1), make_doc(2)])
    adapter.docs[1] = adapter.docs[1].model_copy(update={"published_at": "not-a-datetime"})
    with pytest.raises(TypeError):
        ingest(adapter, session_factory)
    with session_factory() as s:
        run = s.scalars(select(PipelineRun)).one()
        assert run.finished_at is not None
        assert run.errors_count == 1


def test_cli_run_ingest_with_osf_fixtures(migrated_url, monkeypatch):
    monkeypatch.setenv("OSF__REQUEST_DELAY_SECONDS", "0")
    runner = CliRunner()
    with respx.mock(assert_all_called=False) as router:
        router.get(
            f"{API}/preprints/",
            params={"filter[date_modified][gte]": "2026-12-08T21:00:00+00:00"},
        ).mock(return_value=httpx.Response(200, json=load("preprints_page2.json")))
        router.get(f"{API}/preprints/").mock(
            return_value=httpx.Response(200, json=load("preprints_page1.json"))
        )
        for fid in ("filea0000000000000000001", "fileb0000000000000000002"):
            router.get(f"{API}/files/{fid}/").mock(
                return_value=httpx.Response(200, json=load(f"file_{fid}.json"))
            )
        result = runner.invoke(
            app, ["run", "--stage", "ingest", "--source", "osf_preprints", "--limit", "10"]
        )
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["created"] == 3
    assert payload["errors"] == 0


def test_cli_unknown_stage_exits_2():
    result = CliRunner().invoke(app, ["run", "--stage", "extract"])
    assert result.exit_code == 2
    assert "stage not implemented yet" in result.stderr


def test_cli_unknown_source_exits_2_without_traceback(engine, database_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", database_url)
    result = CliRunner().invoke(app, ["run", "--stage", "ingest", "--source", "nope"])
    assert result.exit_code == 2
    assert "unknown source 'nope'" in result.stderr
    assert "Traceback" not in result.stderr
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_ingest_reports_fetching_then_each_saved_document(session_factory, reports):
    adapter = FakeAdapter([make_doc(1), make_doc(2)])
    ingest(adapter, session_factory)
    assert reports[0][0] == "fetching"
    assert reports[0][1]["detail"].startswith("fake since ")
    saving = [kw for step, kw in reports if step == "saving"]
    assert [(k["detail"], k["position"], k["total"]) for k in saving] == [
        ("Doc 1", 1, 2),
        ("Doc 2", 2, 2),
    ]
    assert all(k["document_id"] for k in saving)
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0


def retired(doc: SourceDocument, status: RetiredStatus) -> SourceDocument:
    return doc.model_copy(update={"retired_as": status})


def statuses(sf):
    with sf() as s:
        return dict(s.execute(select(Document.source_id, Document.status)).all())


def test_withdrawn_and_old_records_are_not_stored_but_move_the_cursor(session_factory):
    docs = [
        make_doc(1),
        retired(make_doc(2), RetiredStatus.WITHDRAWN),
        retired(make_doc(3), RetiredStatus.OLD_VERSION),
    ]
    result = ingest(FakeAdapter(docs), session_factory)
    assert (result.fetched, result.created, result.updated, result.filtered) == (3, 1, 0, 2)
    assert statuses(session_factory) == {"d1_v1": "ingested"}
    assert stored_cursor(session_factory) == {"cursor": make_doc(3).published_at.isoformat()}


def test_stored_paper_that_is_withdrawn_leaves_the_queue(session_factory):
    ingest(FakeAdapter([make_doc(1)]), session_factory)
    ingest(FakeAdapter([retired(make_doc(1), RetiredStatus.WITHDRAWN)]), session_factory)
    assert statuses(session_factory) == {"d1_v1": "withdrawn"}


def test_new_version_retires_the_stored_older_one(session_factory):
    ingest(FakeAdapter([make_doc(1)]), session_factory)
    newer = make_doc(1).model_copy(update={"source_id": "d1_v2", "version": 2})
    ingest(FakeAdapter([newer]), session_factory)
    assert statuses(session_factory) == {"d1_v1": "old_version", "d1_v2": "ingested"}


def test_an_old_version_edited_later_does_not_return(session_factory):
    newer = make_doc(1).model_copy(update={"source_id": "d1_v2", "version": 2})
    ingest(FakeAdapter([newer]), session_factory)
    result = ingest(FakeAdapter([make_doc(1)]), session_factory)
    assert (result.created, result.filtered) == (0, 1)
    assert statuses(session_factory) == {"d1_v2": "ingested"}


def test_an_earlier_version_counts_again_once_the_newer_one_is_withdrawn(session_factory):
    newer = make_doc(1).model_copy(update={"source_id": "d1_v2", "version": 2})
    ingest(FakeAdapter([newer]), session_factory)
    withdrawn = newer.model_copy(update={"retired_as": RetiredStatus.WITHDRAWN})
    ingest(FakeAdapter([withdrawn, make_doc(1)]), session_factory)
    assert statuses(session_factory) == {"d1_v2": "withdrawn", "d1_v1": "ingested"}


def outcome(created: int) -> IngestResult:
    return IngestResult(
        fetched=created,
        created=created,
        updated=0,
        filtered=0,
        errors=0,
        cursor=T0,
        stopped_early=False,
    )


def test_sources_share_the_time_budget_and_add_up():
    ticks = iter([0.0, 0.0, 40.0])
    budgets: list[tuple[str, float | None]] = []

    def one(name, remaining):
        budgets.append((name, remaining))
        return outcome(2)

    result = ingest_sources(["a", "b"], one, max_seconds=100, clock=lambda: next(ticks))
    assert budgets == [("a", 100), ("b", 60)]
    assert (result.created, result.errors, result.cursor) == (4, 0, None)


def test_one_failed_source_is_counted_and_all_failing_raises():
    def one(name, remaining):
        if name == "down":
            raise TransientHTTPError("503")
        return outcome(1)

    result = ingest_sources(["down", "up"], one, max_seconds=None)
    assert (result.created, result.errors) == (1, 1)
    with pytest.raises(TransientHTTPError):
        ingest_sources(["down"], one, max_seconds=None)
