import json
from datetime import UTC, datetime, timedelta

import pytest
import structlog.testing
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from forrt_notify.config import GatingSettings, NotificationSettings
from forrt_notify.delivery.base import DeliveryAborted
from forrt_notify.delivery.sinks import DryRunSink, JsonFileSink
from forrt_notify.models.db import (
    Base,
    Document,
    DocumentError,
    FindingRow,
    Notification,
    NotificationFinding,
    PipelineRun,
    RunActivity,
    make_session_factory,
)
from forrt_notify.models.repositories import (
    DocumentRepo,
    ErrorRepo,
    FindingRepo,
    NotificationRepo,
)
from forrt_notify.models.schemas import (
    DeliveryResult,
    DeliveryStatus,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)
from forrt_notify.pipeline.deliver import run_deliver

NOW = datetime(2026, 11, 1, tzinfo=UTC)


class RecordingSink:
    name = "recording"

    def __init__(self, behaviour=None):
        self.payloads = []
        self.behaviour = behaviour or (lambda payload: DeliveryResult(status=DeliveryStatus.SENT))

    def send(self, payload):
        self.payloads.append(payload)
        return self.behaviour(payload)


@pytest.fixture
def sf():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def make_doc(i: int, version: int = 1) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"d{i}_v{version}",
        work_family_id=f"d{i}",
        version=version,
        work_type=WorkType.PREPRINT,
        provider="psyarxiv",
        title=f"Doc {i}",
        landing_url=f"https://example.org/d{i}",
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
    )


def retraction(n: int, citation: str) -> Finding:
    return Finding(
        check_module="retractions",
        category=FindingCategory.CITED_RETRACTION,
        original_doi=f"10.1/o{n}",
        original_citation=citation,
        evidence_doi=f"10.2/n{n}",
        summary="s",
        confidence="high",
        payload={"notice_date": None},
    )


def seed(sf, i, gate_statuses=("auto_pass",), version=1, citations=None, gated_at=NOW):
    with sf.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(make_doc(i, version))
        findings = [
            retraction(n, (citations or {}).get(n, f"Cited {i}.{n}"))
            for n in range(len(gate_statuses))
        ]
        FindingRepo(s).add(doc_id, "retractions", findings, {})
        rows = s.scalars(
            select(FindingRow).where(FindingRow.document_id == doc_id).order_by(FindingRow.id)
        ).all()
        for row, status in zip(rows, gate_statuses, strict=True):
            row.gate_status = status
            row.gated_at = gated_at
            if status == "pending_review":
                row.expires_at = gated_at + timedelta(days=30)
        DocumentRepo(s).set_status(doc_id, "gated")
    return doc_id


def deliver(sf, sink, **kw):
    kw.setdefault("limit", 100)
    kw.setdefault("max_attempts", 3)
    kw.setdefault("max_seconds", None)
    kw.setdefault("now", lambda: NOW)
    return run_deliver(
        sf,
        sink=sink,
        gating=GatingSettings(),
        notification=NotificationSettings(),
        recipient_policy="none",
        run_id="r1",
        **kw,
    )


def status(sf, doc_id):
    with sf() as s:
        return s.get(Document, doc_id).status


def notifications(sf):
    with sf() as s:
        return [(n.document_id, n.status) for n in s.scalars(select(Notification))]


def test_deliver_dry_run_marks_notified_and_links_findings(sf):
    doc_id = seed(sf, 1, ("auto_pass", "approved"))
    sink = DryRunSink()
    result = deliver(sf, sink)
    assert (result.delivered, result.statuses, result.errors) == (1, {"dry_run": 1}, 0)
    assert result.stopped_early is False
    assert status(sf, doc_id) == "notified"
    assert notifications(sf) == [(doc_id, "dry_run")]
    with sf() as s:
        finding_ids = set(s.scalars(select(FindingRow.id)))
        assert set(s.scalars(select(NotificationFinding.finding_id))) == finding_ids
        run = s.scalar(select(PipelineRun))
        assert (run.stage, run.items_processed, run.errors_count) == ("deliver", 1, 0)


def test_regression_double_notification(sf):
    first = seed(sf, 1, version=1)
    with sf.begin() as s:
        ids = list(s.scalars(select(FindingRow.id)))
        NotificationRepo(s).record(
            first,
            ids,
            DeliveryResult(status=DeliveryStatus.SENT),
            recipient_policy="none",
            now=NOW,
        )
        DocumentRepo(s).set_status(first, "notified")
    second = seed(sf, 1, version=2)
    sink = RecordingSink()
    result = deliver(sf, sink)
    assert sink.payloads == []
    assert result.statuses == {"suppressed": 1}
    assert status(sf, second) == "notified"
    assert (second, "suppressed") in notifications(sf)


def test_rejected_finding_not_rendered(sf):
    seed(
        sf,
        1,
        ("auto_pass", "rejected"),
        citations={0: "Kept citation text", 1: "Rejected citation text"},
    )
    sink = RecordingSink()
    deliver(sf, sink)
    (payload,) = sink.payloads
    assert "Kept citation text" in payload.body_text
    assert "Rejected citation text" not in payload.body_text
    assert len(payload.findings) == 1


def test_sink_failure_keeps_gated_and_continues(sf):
    first = seed(sf, 1)
    second = seed(sf, 2)

    def behaviour(payload):
        if payload.source_id == "d1_v1":
            raise RuntimeError("boom")
        return DeliveryResult(status=DeliveryStatus.SENT)

    result = deliver(sf, RecordingSink(behaviour))
    assert result.errors == 1
    assert result.delivered == 1
    assert result.statuses == {"failed": 1, "sent": 1}
    assert status(sf, first) == "gated"
    assert status(sf, second) == "notified"
    assert (first, "failed") in notifications(sf)


def test_sink_returning_failed_keeps_gated(sf):
    doc_id = seed(sf, 1)
    result = deliver(
        sf, RecordingSink(lambda p: DeliveryResult(status=DeliveryStatus.FAILED, detail="x"))
    )
    assert result.errors == 1
    assert status(sf, doc_id) == "gated"
    assert notifications(sf) == [(doc_id, "failed")]


def test_delivery_aborted_stops_run(sf):
    first = seed(sf, 1)
    second = seed(sf, 2)

    def behaviour(payload):
        raise DeliveryAborted("provider down")

    sink = RecordingSink(behaviour)
    result = deliver(sf, sink)
    assert len(sink.payloads) == 1
    assert (result.errors, result.stopped_early) == (1, True)
    assert result.stop_reason == "delivery_aborted"
    assert status(sf, first) == "gated"
    assert status(sf, second) == "gated"
    assert notifications(sf) == [(first, "failed")]


def test_held_document_not_delivered(sf):
    doc_id = seed(sf, 1, ("auto_pass", "pending_review"), gated_at=NOW)
    sink = RecordingSink()
    result = deliver(sf, sink, now=lambda: NOW + timedelta(hours=1))
    assert sink.payloads == []
    assert result.delivered == 0
    assert status(sf, doc_id) == "gated"


def test_budget_stops_between_documents(sf):
    seed(sf, 1)
    seed(sf, 2)
    ticks = iter([0.0, 5.0, 10.0, 15.0])
    sink = RecordingSink()
    result = deliver(sf, sink, max_seconds=1.0, clock=lambda: next(ticks))
    assert len(sink.payloads) == 1
    assert result.stopped_early is True
    assert result.stop_reason == "time_budget"


def test_json_file_sink_end_to_end(sf, tmp_path):
    seed(sf, 1)
    result = deliver(sf, JsonFileSink(tmp_path / "outbox"))
    assert result.statuses == {"dry_run": 1}
    data = json.loads((tmp_path / "outbox" / "d1_v1.json").read_text())
    assert data["source_id"] == "d1_v1"
    assert (tmp_path / "outbox" / "d1_v1.html").exists()
    assert (tmp_path / "outbox" / "d1_v1.txt").exists()


def test_sink_exception_text_is_not_logged(sf):
    seed(sf, 1)

    def behaviour(payload):
        raise ValueError("x@example.org refused")

    with structlog.testing.capture_logs() as logs:
        deliver(sf, RecordingSink(behaviour))
    assert "@example.org" not in repr(logs)
    assert any(entry.get("error_type") == "ValueError" for entry in logs)


def test_sink_failed_detail_is_not_logged(sf):
    seed(sf, 1)
    failed = DeliveryResult(status=DeliveryStatus.FAILED, detail="x@example.org refused")
    with structlog.testing.capture_logs() as logs:
        deliver(sf, RecordingSink(lambda p: failed))
    assert "@example.org" not in repr(logs)


def test_document_is_delivering_while_sink_runs(sf):
    doc_id = seed(sf, 1)
    seen = []

    def behaviour(payload):
        seen.append(status(sf, doc_id))
        return DeliveryResult(status=DeliveryStatus.SENT)

    deliver(sf, RecordingSink(behaviour))
    assert seen == ["delivering"]
    assert status(sf, doc_id) == "notified"


def test_commit_failure_after_send_stays_delivering(sf, monkeypatch):
    doc_id = seed(sf, 1)

    def boom(*args, **kwargs):
        raise RuntimeError("db gone")

    monkeypatch.setattr(NotificationRepo, "record", boom)
    sink = RecordingSink()
    with pytest.raises(RuntimeError):
        deliver(sf, sink)
    assert len(sink.payloads) == 1
    assert status(sf, doc_id) == "delivering"
    monkeypatch.undo()
    deliver(sf, sink)
    assert len(sink.payloads) == 1


def test_document_parked_after_max_attempts(sf):
    doc_id = seed(sf, 1)
    failing = RecordingSink(lambda p: DeliveryResult(status=DeliveryStatus.FAILED))
    for _ in range(3):
        deliver(sf, failing)
    assert status(sf, doc_id) == "gated"
    with structlog.testing.capture_logs() as logs:
        result = deliver(sf, failing)
    assert len(failing.payloads) == 3
    assert status(sf, doc_id) == "delivery_failed"
    assert result.statuses == {"parked": 1}
    assert result.errors == 0
    assert any(e["event"] == "delivery_parked" and e["attempts"] == 3 for e in logs)


def test_parked_document_does_not_starve_the_next(sf):
    first = seed(sf, 1)
    second = seed(sf, 2)
    with sf.begin() as s:
        repo = NotificationRepo(s)
        for _ in range(3):
            repo.record(
                first,
                [],
                DeliveryResult(status=DeliveryStatus.FAILED),
                recipient_policy="none",
                now=NOW,
            )
    deliver(sf, RecordingSink(), limit=2)
    assert status(sf, first) == "delivery_failed"
    assert status(sf, second) == "notified"


def test_two_versions_of_one_family_send_once(sf):
    v1 = seed(sf, 1, version=1)
    v2 = seed(sf, 1, version=2)
    sink = RecordingSink()
    result = deliver(sf, sink)
    assert len(sink.payloads) == 1
    assert result.statuses == {"sent": 1, "suppressed": 1}
    assert status(sf, v1) == status(sf, v2) == "notified"
    with sf() as s:
        assert NotificationRepo(s).family_sent("d1")
        suppressed = s.scalar(select(Notification).where(Notification.status == "suppressed"))
        linked = s.scalars(
            select(NotificationFinding.finding_id).where(
                NotificationFinding.notification_id == suppressed.id
            )
        ).all()
        assert len(linked) == 1


def problem(sf, doc_id):
    with sf() as s:
        err = ErrorRepo(s).get(doc_id)
    return None if err is None else (err.stage, err.reason, err.attempts)


def test_failed_outcome_records_problem_and_success_clears_it(sf):
    doc_id = seed(sf, 1)
    deliver(sf, RecordingSink(lambda p: DeliveryResult(status=DeliveryStatus.FAILED)))
    assert problem(sf, doc_id) == ("deliver", "delivery_failed", 1)
    deliver(sf, RecordingSink(lambda p: DeliveryResult(status=DeliveryStatus.FAILED)))
    assert problem(sf, doc_id) == ("deliver", "delivery_failed", 2)
    deliver(sf, RecordingSink())
    assert problem(sf, doc_id) is None
    assert status(sf, doc_id) == "notified"


def test_sink_exception_records_exception_type(sf):
    doc_id = seed(sf, 1)

    def behaviour(payload):
        raise ValueError("boom")

    deliver(sf, RecordingSink(behaviour))
    assert problem(sf, doc_id) == ("deliver", "ValueError", 1)


def test_parking_records_problem(sf):
    doc_id = seed(sf, 1)
    failing = RecordingSink(lambda p: DeliveryResult(status=DeliveryStatus.FAILED))
    for _ in range(4):
        deliver(sf, failing)
    assert status(sf, doc_id) == "delivery_failed"
    assert problem(sf, doc_id) == ("deliver", "parked", 4)


def test_delivery_aborted_records_no_problem(sf):
    doc_id = seed(sf, 1)

    def behaviour(payload):
        raise DeliveryAborted("provider down")

    deliver(sf, RecordingSink(behaviour))
    assert problem(sf, doc_id) is None


def test_suppressed_delivery_clears_problem(sf):
    first = seed(sf, 1)
    deliver(sf, RecordingSink())
    later = seed(sf, 2, version=2)
    with sf.begin() as s:
        ErrorRepo(s).record(later, "deliver", "delivery_failed", NOW)
    del first
    deliver(sf, RecordingSink())
    assert problem(sf, later) is None


def test_deliver_reports_each_document_and_clears_row_on_finish(sf, reports):
    doc_id = seed(sf, 1, ("auto_pass", "approved"))
    deliver(sf, DryRunSink())
    assert reports == [
        (
            "delivering",
            {"document_id": doc_id, "detail": "2 findings", "position": 1, "total": 1},
        )
    ]
    with sf() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0


def test_deliver_stores_no_exception_text(sf):
    seed(sf, 1)
    secret = "https://x.example/send?to=jane%40uni.edu&secret=abc"

    def fail(payload):
        raise ValueError(secret)

    def abort(payload):
        raise DeliveryAborted(secret)

    deliver(sf, RecordingSink(fail))
    deliver(sf, RecordingSink(abort))
    with sf() as session:
        errors = session.execute(select(DocumentError.message, DocumentError.reason)).all()
        metas = [run.meta_json for run in session.scalars(select(PipelineRun))]
    assert errors == [(None, "ValueError")]
    dump = repr(errors) + repr(metas)
    assert "uni.edu" not in dump
    assert "abc" not in dump
    assert any(meta.get("stop_detail") == "DeliveryAborted" for meta in metas)
