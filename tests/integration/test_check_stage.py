from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from forrt_notify.checks.flora_data import FloraCsvCache, FloraDataUnavailable, load_flora_csv
from forrt_notify.checks.flora_replications import FloraReplicationsCheck
from forrt_notify.checks.retraction_data import load_retraction_statuses
from forrt_notify.checks.retractions import RetractionsCheck
from forrt_notify.config import FloraSettings, RetractionsSettings
from forrt_notify.http import TransientHTTPError, build_client
from forrt_notify.models.db import (
    Base,
    Document,
    FindingRow,
    PipelineRun,
    Reference,
    RunActivity,
    make_session_factory,
)
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo, FindingRepo, ReferenceRepo
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)
from forrt_notify.pipeline.check import run_checks

FIXTURE = Path(__file__).parents[1] / "fixtures" / "flora" / "flora_filtered_slice.csv"
RETRACTION_SLICE = (
    Path(__file__).parents[1] / "fixtures" / "retractions" / "retraction_watch_slice.csv"
)
KIDD = "10.1126/science.1239918"
RETRACTED = "10.9999/ret.a"


def make_doc(i: int) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"d{i}_v1",
        work_family_id=f"d{i}",
        version=1,
        work_type=WorkType.PREPRINT,
        title=f"Doc {i}",
        doi=f"10.31234/osf.io/d{i}",
        landing_url=f"https://example.org/d{i}",
        published_at=datetime(2026, 10, i, tzinfo=UTC),
    )


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def seed(sf, i: int, dois: list[str | None]) -> int:
    with sf.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(make_doc(i))
        ReferenceRepo(s).replace(
            doc_id,
            [
                ExtractedReference(
                    ref_index=n,
                    raw_citation=f"ref {n}",
                    doi=d,
                    doi_source="grobid",
                    match_distance=0.3,
                )
                for n, d in enumerate(dois)
            ],
        )
        DocumentRepo(s).set_status(doc_id, "enriched")
    return doc_id


def flora_check() -> FloraReplicationsCheck:
    return FloraReplicationsCheck(
        settings=FloraSettings(), pairs=load_flora_csv(FIXTURE, replications_only=False)
    )


def run(sf, modules=None, **kw):
    kw.setdefault("limit", 100)
    kw.setdefault("max_seconds", None)
    return run_checks(sf, modules=modules or [flora_check()], run_id="r1", **kw)


def status(sf, doc_id) -> str:
    with sf() as s:
        return s.get(Document, doc_id).status


def test_kidd_citing_document_gets_linked_findings_and_is_checked(session_factory):
    doc_id = seed(session_factory, 1, [None, KIDD])
    result = run(session_factory)
    assert (result.checked, result.errors, result.stopped_early) == (1, 0, False)
    assert result.findings == {"flora_replications": 5}
    assert status(session_factory, doc_id) == "checked"
    with session_factory() as s:
        rows = s.scalars(select(FindingRow)).all()
        assert len(rows) == 5
        assert all(r.reference_id and r.document_id is None for r in rows)
        assert {r.gate_status for r in rows} == {"ungated"}
        found = FindingRepo(s).list_for_document(doc_id)
        run_row = s.scalar(select(PipelineRun))
    assert {f.original_doi for f in found} == {KIDD}
    assert {f.match_distance for f in found} == {0.3}
    assert all(f.summary and f.evidence_url for f in found)
    assert run_row.stage == "check" and run_row.finished_at is not None
    assert run_row.meta_json["run_id"] == "r1"


def test_second_run_adds_nothing(session_factory):
    seed(session_factory, 1, [KIDD])
    run(session_factory)
    again = run(session_factory)
    assert again.checked == 0
    with session_factory() as s:
        assert len(s.scalars(select(FindingRow)).all()) == 5


def test_document_citing_nothing_in_flora_is_checked_without_findings(session_factory):
    doc_id = seed(session_factory, 1, ["10.9999/unknown"])
    result = run(session_factory)
    assert (result.checked, result.findings) == (1, {})
    assert status(session_factory, doc_id) == "checked"


class FailingRefresh:
    name = "failing"

    def __init__(self, error: Exception) -> None:
        self._error = error

    def refresh_reference_data(self) -> None:
        raise self._error

    def check(self, doc, refs):
        raise AssertionError("must not run")


@pytest.mark.parametrize("error", [FloraDataUnavailable("x"), TransientHTTPError("y")])
def test_refresh_failure_stops_before_any_document(session_factory, error):
    doc_id = seed(session_factory, 1, [KIDD])
    result = run(session_factory, modules=[FailingRefresh(error)])
    assert result.stopped_early and result.checked == 0 and result.errors == 1
    assert result.stop_reason == "reference_data_unavailable"
    assert status(session_factory, doc_id) == "enriched"
    with session_factory() as s:
        assert s.scalar(select(PipelineRun)).finished_at is not None


class ExplodesOnFirstDoc:
    name = "boom"

    def refresh_reference_data(self) -> None:
        pass

    def check(self, doc, refs):
        if doc.source_id == "d1_v1":
            raise RuntimeError("boom")
        return []


def test_module_exception_leaves_document_enriched_and_continues(session_factory):
    first = seed(session_factory, 1, [KIDD])
    second = seed(session_factory, 2, [KIDD])
    result = run(session_factory, modules=[ExplodesOnFirstDoc()])
    assert (result.checked, result.errors) == (1, 1)
    assert status(session_factory, first) == "enriched"
    assert status(session_factory, second) == "checked"


def test_budget_stops_between_documents(session_factory):
    seed(session_factory, 1, [KIDD])
    second = seed(session_factory, 2, [KIDD])
    ticks = iter([0.0, 10.0, 20.0])
    result = run(session_factory, max_seconds=5, clock=lambda: next(ticks))
    assert (result.checked, result.stopped_early) == (1, True)
    assert result.stop_reason == "time_budget"
    assert status(session_factory, second) == "enriched"


class UnlinkedFinding:
    name = "unlinked"

    def refresh_reference_data(self) -> None:
        pass

    def check(self, doc, refs):
        return [
            Finding(
                check_module=self.name,
                category=FindingCategory.UNCITED_REPLICATION,
                original_doi="10.5555/not-a-reference",
                original_citation="Somebody (2001)",
                summary="s",
                confidence="ungated",
            )
        ]


def test_finding_without_reference_is_stored_against_the_document(session_factory):
    doc_id = seed(session_factory, 1, [KIDD])
    result = run(session_factory, modules=[UnlinkedFinding()])
    assert result.findings == {"unlinked": 1}
    with session_factory() as s:
        row = s.scalars(select(FindingRow)).one()
        assert (row.reference_id, row.document_id, row.original_doi) == (
            None,
            doc_id,
            "10.5555/not-a-reference",
        )
        assert FindingRepo(s).list_for_document(doc_id)[0].original_citation == "Somebody (2001)"


def test_duplicate_reference_doi_links_all_findings_to_lowest_ref_index(session_factory):
    doc_id = seed(session_factory, 1, [KIDD, KIDD.upper()])
    run(session_factory)
    with session_factory() as s:
        first = s.scalar(
            select(Reference.id).where(Reference.document_id == doc_id, Reference.ref_index == 0)
        )
        linked = [r.reference_id for r in s.scalars(select(FindingRow))]
    assert linked == [first] * 5


@respx.mock
def test_real_cache_without_file_and_http_500_stops_stage(session_factory, tmp_path):
    respx.get("https://example.org/flora.csv").mock(return_value=httpx.Response(500))
    doc_id = seed(session_factory, 1, [KIDD])
    with build_client(timeout=5) as client:
        cache = FloraCsvCache(
            client,
            url="https://example.org/flora.csv",
            path=tmp_path / "flora" / "flora.csv",
            ttl_hours=48,
            timeout_seconds=5,
        )
        module = FloraReplicationsCheck(settings=FloraSettings(use_api=False), cache=cache)
        result = run(session_factory, modules=[module])
    assert result.stopped_early and result.checked == 0 and result.errors == 1
    assert status(session_factory, doc_id) == "enriched"
    with session_factory() as s:
        assert s.scalars(select(FindingRow)).all() == []


def retractions_check() -> RetractionsCheck:
    return RetractionsCheck(
        settings=RetractionsSettings(), statuses=load_retraction_statuses(RETRACTION_SLICE)
    )


def test_flora_and_retractions_run_together_and_rerun_adds_nothing(session_factory):
    doc_id = seed(session_factory, 1, [RETRACTED, KIDD])
    modules = [flora_check(), retractions_check()]
    result = run(session_factory, modules=modules)
    assert (result.checked, result.errors) == (1, 0)
    assert result.findings == {"flora_replications": 5, "retractions": 1}
    assert status(session_factory, doc_id) == "checked"
    with session_factory() as s:
        found = FindingRepo(s).list_for_document(doc_id)
    retraction = [f for f in found if f.check_module == "retractions"]
    assert [(f.category, f.original_doi) for f in retraction] == [
        (FindingCategory.CITED_RETRACTION, RETRACTED)
    ]
    assert {f.original_doi for f in found if f.check_module == "flora_replications"} == {KIDD}
    again = run(session_factory, modules=modules)
    assert again.checked == 0
    with session_factory() as s:
        assert len(s.scalars(select(FindingRow)).all()) == 6


@respx.mock
def test_retraction_csv_unavailable_stops_stage_before_any_findings(session_factory, tmp_path):
    settings = RetractionsSettings(csv_path=str(tmp_path / "retractions" / "rw.csv"))
    respx.get(settings.csv_url).mock(return_value=httpx.Response(500))
    doc_id = seed(session_factory, 1, [RETRACTED, KIDD])
    with build_client(timeout=5) as client:
        module = RetractionsCheck(settings=settings, client=client)
        result = run(session_factory, modules=[flora_check(), module])
    assert result.stopped_early and result.checked == 0 and result.errors == 1
    assert status(session_factory, doc_id) == "enriched"
    with session_factory() as s:
        assert s.scalars(select(FindingRow)).all() == []


class BrokenCheck:
    name = "broken"

    def refresh_reference_data(self) -> None:
        pass

    def check(self, doc, refs):
        raise ValueError("boom")


def test_check_failure_records_problem_and_success_clears_it(session_factory):
    doc_id = seed(session_factory, 1, [KIDD])
    now = datetime(2026, 11, 1, tzinfo=UTC)
    result = run(session_factory, modules=[BrokenCheck()], now=lambda: now)
    assert result.errors == 1
    with session_factory() as s:
        err = ErrorRepo(s).get(doc_id)
    assert (err.stage, err.reason, err.attempts, err.last_at) == ("check", "ValueError", 1, now)
    run(session_factory)
    with session_factory() as s:
        assert ErrorRepo(s).get(doc_id) is None
    assert status(session_factory, doc_id) == "checked"


def test_check_only_runs_named_documents(session_factory):
    first = seed(session_factory, 1, [KIDD])
    second = seed(session_factory, 2, [KIDD])
    result = run(session_factory, document_ids=[second])
    assert result.checked == 1
    assert status(session_factory, first) == "enriched"
    assert status(session_factory, second) == "checked"


def test_check_reports_module_names_and_clears_row_on_finish(session_factory, reports):
    doc_id = seed(session_factory, 1, [None, KIDD])
    run(session_factory)
    assert reports == [
        (
            "checking",
            {
                "document_id": doc_id,
                "detail": "flora_replications",
                "position": 1,
                "total": 1,
            },
        )
    ]
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0
