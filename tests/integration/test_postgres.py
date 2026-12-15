import threading
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from sqlalchemy import select

from forrt_notify.models.db import (
    Document,
    DoiLookupCache,
    PipelineRun,
    RunActivity,
    SyncState,
    make_engine,
    make_readonly_engine,
    make_session_factory,
)
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo, PipelineRunRepo
from forrt_notify.models.schemas import SourceDocument, WorkType
from forrt_notify.parsing.lookup_cache import CachedLookup
from forrt_notify.parsing.matching import ReferenceQuery
from forrt_notify.pipeline.activity import ActivityReporter
from forrt_notify.pipeline.lease import LeaseHeld, acquire_lease

pytestmark = pytest.mark.postgres_only

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=180)
NESTED = {"a": {"b": [1, 2, {"c": None}]}, "name": "Zoë – 研究", "ok": True}


def _doc() -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id="d1",
        work_family_id="d1",
        work_type=WorkType.PREPRINT,
        title="Doc",
        landing_url="https://example.org",
        published_at=NOW,
    )


def test_concurrent_acquire_has_exactly_one_winner(migrated_url):
    engines = [make_engine(migrated_url) for _ in range(2)]
    factories = [make_session_factory(e) for e in engines]
    barrier = threading.Barrier(2)
    outcomes: list[object] = []

    def attempt(i: int) -> None:
        barrier.wait()
        try:
            outcomes.append(acquire_lease(factories[i], holder=f"run-{i}", ttl=TTL, now=NOW))
        except LeaseHeld as exc:
            outcomes.append(exc)

    threads = [threading.Thread(target=attempt, args=(i,)) for i in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for e in engines:
        e.dispose()
    assert sum(isinstance(o, LeaseHeld) for o in outcomes) == 1
    assert sum(isinstance(o, int) for o in outcomes) == 1


def test_partial_unique_index_rejects_second_active_lease(migrated_url):
    engine = make_engine(migrated_url)
    insert = sa.text(
        "INSERT INTO pipeline_runs (stage, started_at, items_processed, errors_count, meta_json) "
        "VALUES ('lease', now(), 0, 0, '{}')"
    )
    with pytest.raises(sa.exc.IntegrityError), engine.begin() as conn:
        conn.execute(insert)
        conn.execute(insert)
    engine.dispose()


def test_readonly_engine_refuses_insert(database_url, engine):
    ro = make_readonly_engine(database_url)
    with ro.connect() as conn, pytest.raises(sa.exc.DBAPIError, match="read-only"):
        conn.execute(
            sa.text(
                "INSERT INTO sync_state (source, cursor_json, updated_at) VALUES ('a', '{}', now())"
            )
        )
    ro.dispose()


def test_json_columns_round_trip_through_jsonb(session_factory):
    with session_factory.begin() as s:
        run = PipelineRun(stage="x", meta_json=NESTED)
        s.add(run)
        s.add(SyncState(source="osf", cursor_json=NESTED))
        doc_id, _ = DocumentRepo(s).upsert(_doc())
        s.get_one(Document, doc_id).metadata_json = NESTED
        s.flush()
        run_id = run.id
    with session_factory() as s:
        assert s.get_one(PipelineRun, run_id).meta_json == NESTED
        assert s.get_one(SyncState, "osf").cursor_json == NESTED
        assert s.get_one(Document, doc_id).metadata_json == NESTED
        col_type = s.scalar(
            sa.text(
                "SELECT data_type FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = 'pipeline_runs' "
                "AND column_name = 'meta_json'"
            )
        )
    assert col_type == "jsonb"


def test_error_record_twice_upserts(session_factory):
    with session_factory.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(_doc())
    for message in ("first", "second"):
        with session_factory.begin() as s:
            ErrorRepo(s).record(doc_id, "parse", "no_file", NOW, message)
    with session_factory() as s:
        row = s.execute(sa.text("SELECT attempts, message FROM document_errors")).one()
    assert tuple(row) == (2, "second")


def test_activity_report_twice_upserts(session_factory):
    with session_factory.begin() as s:
        run_pk = PipelineRunRepo(s).start(stage="parse", source=None, run_id="r")
    reporter = ActivityReporter(session_factory, run_pk, min_interval=0)
    reporter.report("downloading", detail="a")
    reporter.report("extracting", detail="b")
    with session_factory() as s:
        rows = s.scalars(select(RunActivity)).all()
    assert [(r.step, r.detail) for r in rows] == [("extracting", "b")]


class _Inner:
    name = "crossref"

    def __init__(self) -> None:
        self.doi: str | None = None

    def cache_tag(self) -> str:
        return "v1"

    def find_doi(self, query: ReferenceQuery) -> str | None:
        return self.doi


def test_cache_write_twice_on_same_key_updates(session_factory):
    lookup = CachedLookup(_Inner(), session_factory, miss_ttl=TTL, now=lambda: NOW)
    lookup._write("k" * 64, None)
    lookup._write("k" * 64, "10.1/x")
    with session_factory() as s:
        rows = s.scalars(select(DoiLookupCache)).all()
    assert [r.doi for r in rows] == ["10.1/x"]
