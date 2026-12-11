from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.pool import StaticPool

from forrt_notify.models.db import (
    Base,
    FindingRow,
    Notification,
    NotificationFinding,
    SentFamily,
    make_session_factory,
)
from forrt_notify.models.repositories import DocumentRepo, FindingRepo, NotificationRepo
from forrt_notify.models.schemas import (
    DeliveryResult,
    DeliveryStatus,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)

NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def add_doc(session, source_id="d1_v2", family="d1"):
    doc = SourceDocument(
        source="fake",
        source_id=source_id,
        work_family_id=family,
        work_type=WorkType.PREPRINT,
        title="T",
        landing_url="https://example.org/x",
        published_at=NOW,
    )
    return DocumentRepo(session).upsert(doc)[0]


def finding(n: int, citation: str | None = None) -> Finding:
    return Finding(
        check_module="retractions",
        category=FindingCategory.CITED_RETRACTION,
        original_doi=f"10.1/o{n}",
        original_citation=citation or f"cite {n}",
        evidence_doi=f"10.2/n{n}",
        evidence_url="https://e.example",
        summary=f"s{n}",
        confidence="high",
        match_distance=0.25,
        payload={"k": n},
    )


def add_findings(session, doc_id, n):
    FindingRepo(session).add(doc_id, "retractions", [finding(i) for i in range(n)], {})
    return list(session.scalars(select(FindingRow.id).order_by(FindingRow.id)))


def result(status, **kw):
    return DeliveryResult(status=status, **kw)


def test_record_sent_writes_family(session):
    doc_id = add_doc(session)
    ids = add_findings(session, doc_id, 2)
    repo = NotificationRepo(session)
    nid = repo.record(
        doc_id,
        ids,
        result(DeliveryStatus.SENT, provider_msg_id="m1"),
        recipient_policy="none",
        now=NOW,
    )
    row = session.get(Notification, nid)
    assert (row.status, row.provider_msg_id, row.sent_at, row.recipient_policy) == (
        "sent",
        "m1",
        NOW,
        "none",
    )
    assert session.get(SentFamily, "d1").notification_id == nid
    links = session.scalars(select(NotificationFinding.finding_id)).all()
    assert sorted(links) == sorted(ids)


def test_record_dry_run_writes_no_family(session):
    doc_id = add_doc(session)
    ids = add_findings(session, doc_id, 1)
    nid = NotificationRepo(session).record(
        doc_id, ids, result(DeliveryStatus.DRY_RUN), recipient_policy="none", now=NOW
    )
    assert session.get(Notification, nid).sent_at is None
    assert session.scalars(select(SentFamily)).all() == []


@pytest.mark.parametrize("status", [DeliveryStatus.SUPPRESSED, DeliveryStatus.FAILED])
def test_record_suppressed_and_failed_write_no_family_or_sent_at(session, status):
    doc_id = add_doc(session)
    ids = add_findings(session, doc_id, 1)
    nid = NotificationRepo(session).record(
        doc_id, ids, result(status), recipient_policy="none", now=NOW
    )
    assert session.get(Notification, nid).sent_at is None
    assert session.scalars(select(SentFamily)).all() == []


def test_family_sent(session):
    doc_id = add_doc(session)
    ids = add_findings(session, doc_id, 1)
    repo = NotificationRepo(session)
    assert not repo.family_sent("d1")
    repo.record(doc_id, ids, result(DeliveryStatus.SENT), recipient_policy="none", now=NOW)
    assert repo.family_sent("d1")
    assert not repo.family_sent("other")


def test_get_many_order_and_unknown(session):
    doc_id = add_doc(session)
    ids = add_findings(session, doc_id, 3)
    repo = FindingRepo(session)
    got = repo.get_many([ids[2], ids[0]])
    assert [f.original_doi for f in got] == ["10.1/o0", "10.1/o2"]
    assert got[0] == repo.list_for_document(doc_id)[0]
    with pytest.raises(LookupError):
        repo.get_many([ids[0], 9999])


def test_failed_count_counts_only_failed_rows_of_that_document(session):
    doc_id = add_doc(session)
    other = add_doc(session, "d2_v1", "d2")
    repo = NotificationRepo(session)
    for status, target in [
        (DeliveryStatus.FAILED, doc_id),
        (DeliveryStatus.FAILED, doc_id),
        (DeliveryStatus.DRY_RUN, doc_id),
        (DeliveryStatus.FAILED, other),
    ]:
        repo.record(target, [], result(status), recipient_policy="none", now=NOW)
    assert repo.failed_count(doc_id) == 2
    assert NotificationRepo(session).failed_count(999) == 0
