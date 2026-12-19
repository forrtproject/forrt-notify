from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from forrt_notify.config import GatingSettings
from forrt_notify.gating import find_ready
from forrt_notify.http import TransientHTTPError
from forrt_notify.models.db import (
    Document,
    FindingRow,
    PipelineRun,
    RunActivity,
)
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo, FindingRepo, ReferenceRepo
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)
from forrt_notify.pipeline.gate import run_gate

NOW = datetime(2026, 11, 1, tzinfo=UTC)
SETTINGS = GatingSettings()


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


def seed(sf, i: int, refs: list[tuple[str, float | None]]) -> int:
    with sf.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(make_doc(i))
        ReferenceRepo(s).replace(
            doc_id,
            [
                ExtractedReference(
                    ref_index=n,
                    raw_citation=f"Author{n}, A. (2010). The title of cited work {n}. Journal.",
                    doi=f"10.1234/d{i}.{n}",
                    doi_source=source,
                    match_distance=distance,
                )
                for n, (source, distance) in enumerate(refs)
            ],
        )
        ids = ReferenceRepo(s).reference_ids_by_doi(doc_id)
        findings = [
            Finding(
                check_module="m",
                category=FindingCategory.UNCITED_REPLICATION,
                original_doi=f"10.1234/d{i}.{n}",
                original_citation=f"ref {n}",
                summary="s",
                confidence="high",
            )
            for n in range(len(refs))
        ]
        FindingRepo(s).add(doc_id, "m", findings, ids)
        DocumentRepo(s).set_status(doc_id, "checked")
    return doc_id


BANDS = [("grobid", 0.1), ("grobid", 0.4), ("grobid", 0.5), ("raw", None)]


class Citations:
    """Knows the last reference of each paper; every other DOI belongs to another work."""

    def __init__(self, error: Exception | None = None):
        self.error = error

    def fetch(self, doi):
        if self.error:
            raise self.error
        n = doi.rsplit(".", 1)[1]
        if n == "3":
            return "Author3, A. (2010). The title of cited work 3. Journal."
        return "Other, B. (1999). Something else entirely. Elsewhere."


def run(sf, **kw):
    kw.setdefault("limit", 100)
    kw.setdefault("max_seconds", None)
    kw.setdefault("now", lambda: NOW)
    kw.setdefault("citations", Citations())
    return run_gate(sf, settings=SETTINGS, run_id="r1", **kw)


def status(sf, doc_id) -> str:
    with sf() as s:
        return s.get(Document, doc_id).status


def gate_statuses(sf) -> list[str]:
    with sf() as s:
        return [r.gate_status for r in s.scalars(select(FindingRow).order_by(FindingRow.id))]


def test_gate_stage_assigns_bands_and_marks_gated(session_factory):
    doc_id = seed(session_factory, 1, BANDS)
    result = run(session_factory)
    assert result.outcomes == {"auto_pass": 2, "rejected": 2}
    assert (result.gated, result.errors, result.stopped_early) == (1, 0, False)
    assert status(session_factory, doc_id) == "gated"
    assert gate_statuses(session_factory) == [
        "auto_pass",
        "rejected",
        "rejected",
        "auto_pass",
    ]


def test_paper_with_nothing_to_send_gets_its_own_end_state(session_factory):
    no_findings = seed(session_factory, 1, [])
    all_rejected = seed(session_factory, 2, [("grobid", 0.5), ("openalex", None)])
    result = run(session_factory)
    assert (result.gated, result.outcomes) == (2, {"rejected": 2})
    assert status(session_factory, no_findings) == "nothing_to_send"
    assert status(session_factory, all_rejected) == "nothing_to_send"


def test_rerun_does_not_touch_gated_documents(session_factory):
    seed(session_factory, 1, BANDS)
    run(session_factory)
    before = gate_statuses(session_factory)
    again = run(session_factory, now=lambda: NOW + timedelta(days=1))
    assert (again.gated, again.outcomes) == (0, {})
    assert gate_statuses(session_factory) == before


def test_one_bad_document_does_not_stop_the_run(session_factory, monkeypatch):
    bad = seed(session_factory, 1, BANDS)
    good = seed(session_factory, 2, BANDS)
    original = FindingRepo.apply_gate
    with session_factory() as s:
        bad_finding = s.scalar(select(FindingRow.id).order_by(FindingRow.id).offset(2))

    def flaky(self, finding_id, decision, **kw):
        if finding_id == bad_finding:
            raise RuntimeError("boom")
        return original(self, finding_id, decision, **kw)

    monkeypatch.setattr(FindingRepo, "apply_gate", flaky)
    result = run(session_factory)
    assert (result.gated, result.errors) == (1, 1)
    assert status(session_factory, bad) == "checked"
    assert status(session_factory, good) == "gated"
    with session_factory() as s:
        bad_rows = s.scalars(select(FindingRow).order_by(FindingRow.id).limit(4)).all()
    assert {r.gate_status for r in bad_rows} == {"ungated"}


def test_budget_stops_between_documents(session_factory):
    seed(session_factory, 1, BANDS)
    second = seed(session_factory, 2, BANDS)
    ticks = iter([0.0, 10.0, 20.0])
    result = run(session_factory, max_seconds=5, clock=lambda: next(ticks))
    assert (result.gated, result.stopped_early) == (1, True)
    assert result.stop_reason == "time_budget"
    assert status(session_factory, second) == "checked"


def test_pipeline_run_row_written(session_factory):
    seed(session_factory, 1, BANDS)
    run(session_factory)
    with session_factory() as s:
        row = s.scalar(select(PipelineRun))
    assert row.stage == "gate" and row.finished_at is not None
    assert row.items_processed == 1 and row.errors_count == 0
    assert row.meta_json["run_id"] == "r1"
    assert row.meta_json["stop_reason"] is None
    assert row.meta_json["outcomes"] == {"auto_pass": 2, "rejected": 2}


def test_find_ready_end_to_end_after_gate(session_factory):
    all_pass = seed(session_factory, 1, [("grobid", 0.1), ("grobid", 0.15)])
    mixed = seed(session_factory, 2, [("grobid", 0.1), ("grobid", 0.4)])
    seed(session_factory, 3, [("grobid", 0.5)])
    run(session_factory)
    with session_factory() as s:
        ready = dict(find_ready(s, limit=10))
    assert {doc_id: len(ids) for doc_id, ids in ready.items()} == {all_pass: 2, mixed: 1}


def test_gate_failure_records_problem_and_success_clears_it(session_factory, monkeypatch):
    import forrt_notify.pipeline.gate as stage

    doc_id = seed(session_factory, 1, BANDS)
    original = stage.gate_reference
    monkeypatch.setattr(
        stage, "gate_reference", lambda *a, **k: (_ for _ in ()).throw(KeyError("x"))
    )
    assert run(session_factory).errors == 1
    run(session_factory)
    with session_factory() as s:
        err = ErrorRepo(s).get(doc_id)
    assert (err.stage, err.reason, err.attempts, err.last_at) == ("gate", "KeyError", 2, NOW)
    monkeypatch.setattr(stage, "gate_reference", original)
    run(session_factory)
    with session_factory() as s:
        assert ErrorRepo(s).get(doc_id) is None
    assert status(session_factory, doc_id) == "gated"


def test_gate_only_runs_named_documents(session_factory):
    first = seed(session_factory, 1, BANDS)
    second = seed(session_factory, 2, BANDS)
    result = run(session_factory, document_ids=[second])
    assert result.gated == 1
    assert status(session_factory, first) == "checked"
    assert status(session_factory, second) == "gated"


def test_gate_reports_each_document_and_clears_row_on_finish(session_factory, reports):
    doc_id = seed(session_factory, 1, BANDS)
    run(session_factory)
    assert reports == [
        (
            "gating",
            {"document_id": doc_id, "detail": "4 findings", "position": 1, "total": 1},
        )
    ]
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0


def test_printed_doi_of_another_paper_is_rejected(session_factory):
    doc_id = seed(session_factory, 1, [("raw", None)])
    assert run(session_factory).outcomes == {"rejected": 1}
    assert status(session_factory, doc_id) == "nothing_to_send"


def test_temporary_lookup_failure_leaves_the_paper_queued(session_factory):
    doc_id = seed(session_factory, 1, BANDS)
    result = run(session_factory, citations=Citations(TransientHTTPError("503")))
    assert (result.gated, result.errors, result.stop_reason) == (0, 0, "lookup_unavailable")
    assert status(session_factory, doc_id) == "checked"
    assert set(gate_statuses(session_factory)) == {"ungated"}
    run(session_factory)
    assert status(session_factory, doc_id) == "gated"
