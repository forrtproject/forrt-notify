from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from forrt_notify.models.db import Base, Document
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo
from forrt_notify.pipeline.retry import (
    RETRY_STAGES,
    RetryError,
    requeue,
    retry_stage,
    retryable_problem_ids,
)

NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.mark.parametrize(
    ("status", "stage"),
    [
        ("ingested", "parse"),
        ("skipped", "parse"),
        ("unsupported", "parse"),
        ("parsed", "enrich"),
        ("enriched", "check"),
        ("checked", "gate"),
        ("gated", None),
        ("delivering", None),
        ("notified", None),
        ("delivery_failed", None),
        ("weird", None),
    ],
)
def test_retry_stage_table(status, stage):
    assert retry_stage(status) == stage


def test_retry_stages_are_in_pipeline_order():
    assert RETRY_STAGES == ("parse", "enrich", "check", "gate")


@pytest.fixture
def session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def add_doc(session, status):
    doc = Document(
        source="s",
        source_id=f"id-{status}",
        work_family_id="f",
        work_type="preprint",
        title="t",
        landing_url="u",
        status=status,
        published_at=NOW,
    )
    session.add(doc)
    session.flush()
    return doc.id


@pytest.mark.parametrize("status", ["skipped", "unsupported"])
def test_requeue_resets_parked_documents_to_ingested(session, status):
    doc_id = add_doc(session, status)
    assert requeue(session, doc_id) == "parse"
    assert session.get(Document, doc_id).status == "ingested"


def test_requeue_keeps_status_and_error_row(session):
    doc_id = add_doc(session, "parsed")
    ErrorRepo(session).record(doc_id, "enrich", "ReadTimeout", NOW)
    assert requeue(session, doc_id) == "enrich"
    assert session.get(Document, doc_id).status == "parsed"
    assert ErrorRepo(session).get(doc_id) is not None


@pytest.mark.parametrize("status", ["gated", "notified", "delivering", "delivery_failed"])
def test_requeue_refuses_later_statuses(session, status):
    doc_id = add_doc(session, status)
    with pytest.raises(RetryError):
        requeue(session, doc_id)
    assert session.get(Document, doc_id).status == status


def test_requeue_unknown_document_raises(session):
    with pytest.raises(RetryError):
        requeue(session, 999)


def test_error_repo_upserts_and_counts_attempts_per_stage(session):
    doc_id = add_doc(session, "parsed")
    repo = ErrorRepo(session)
    assert repo.get(doc_id) is None
    repo.record(doc_id, "enrich", "A", NOW)
    repo.record(doc_id, "enrich", "B", NOW)
    row = repo.get(doc_id)
    assert (row.stage, row.reason, row.attempts) == ("enrich", "B", 2)
    repo.record(doc_id, "check", "C", NOW)
    row = repo.get(doc_id)
    assert (row.stage, row.reason, row.attempts) == ("check", "C", 1)
    repo.clear(doc_id)
    assert repo.get(doc_id) is None
    repo.clear(doc_id)


def test_error_repo_truncates_reason(session):
    doc_id = add_doc(session, "parsed")
    ErrorRepo(session).record(doc_id, "enrich", "x" * 100, NOW)
    assert len(ErrorRepo(session).get(doc_id).reason) == 64


def test_document_ids_filter_every_pending_query(session):
    a = add_doc(session, "parsed")
    session.add(
        Document(
            source="s",
            source_id="other",
            work_family_id="g",
            work_type="preprint",
            title="t",
            landing_url="u",
            status="parsed",
            published_at=NOW,
        )
    )
    session.flush()
    repo = DocumentRepo(session)
    assert len(repo.pending_for_enrich(10)) == 2
    assert [i for i, _ in repo.pending_for_enrich(10, document_ids=[a])] == [a]
    assert repo.pending_for_enrich(10, document_ids=[]) == []


def test_retryable_problem_ids_need_the_stage_and_a_status_that_retries_there(session):
    parsed = add_doc(session, "parsed")
    enriched = add_doc(session, "enriched")
    notified = add_doc(session, "notified")
    repo = ErrorRepo(session)
    repo.record(parsed, "enrich", "A", NOW)
    repo.record(enriched, "enrich", "B", NOW)
    repo.record(notified, "enrich", "C", NOW)
    assert retryable_problem_ids(session, "enrich") == [parsed]
    assert retryable_problem_ids(session, "check") == []


def test_plan_retry_rejects_a_non_retryable_paper_without_changing_anything(session):
    import typer

    from forrt_notify.cli import _plan_retry

    add_doc(session, "notified")
    skipped = add_doc(session, "skipped")
    session.commit()
    with pytest.raises(typer.Exit):
        _plan_retry(lambda: session, ["id-skipped", "id-notified"], None)
    assert session.get(Document, skipped).status == "skipped"
