from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import update
from sqlalchemy.orm import Session

from forrt_notify.gating import GateStatus
from forrt_notify.gating.review_queue import ReviewError, ReviewItem, ReviewQueue
from forrt_notify.models.db import Base, FindingRow, Reference, make_engine, make_session_factory
from forrt_notify.models.repositories import DocumentRepo, FindingRepo, ReferenceRepo
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)

NOW = datetime(2026, 11, 10, tzinfo=UTC)


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def _finding(
    original_doi: str, distance: float | None = 0.3, citation: str = "Orig (2013)"
) -> Finding:
    return Finding(
        check_module="flora_replications",
        category=FindingCategory.UNCITED_REPLICATION,
        original_doi=original_doi,
        original_citation=citation,
        evidence_doi="10.1000/rep",
        evidence_url="https://doi.org/10.1000/rep",
        summary="A summary.",
        confidence="ungated",
        match_distance=distance,
        payload={},
    )


def _seed(session: Session) -> tuple[int, int, int]:
    doc_id, _ = DocumentRepo(session).upsert(
        SourceDocument(
            source="osf_preprints",
            source_id="abc12_v1",
            work_family_id="abc12",
            version=1,
            work_type=WorkType.PREPRINT,
            title="A title",
            landing_url="https://osf.io/abc12",
            published_at=datetime(2026, 10, 1, tzinfo=UTC),
        )
    )
    ReferenceRepo(session).replace(
        doc_id, [ExtractedReference(ref_index=1, raw_citation="raw cite", doi="10.1000/a")]
    )
    session.execute(update(Reference).values(doi_source="crossref", match_distance=0.3))
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    FindingRepo(session).add(
        doc_id,
        "flora_replications",
        [_finding("10.1000/a", citation="raw cite"), _finding("10.1000/b", 0.28)],
        ids,
    )
    first, second = (r.id for r in session.query(FindingRow).order_by(FindingRow.id))
    return doc_id, first, second


def _set(session: Session, fid: int, status: str, expires_at: datetime | None = None) -> None:
    session.execute(
        update(FindingRow)
        .where(FindingRow.id == fid)
        .values(gate_status=status, expires_at=expires_at, gated_at=NOW - timedelta(days=1))
    )
    session.flush()


def _row(session: Session, fid: int) -> FindingRow:
    session.expire_all()
    row = session.get(FindingRow, fid)
    assert row is not None
    return row


def test_list_defaults_to_pending_sorted_by_expiry(session: Session):
    _, a, b = _seed(session)
    _set(session, a, "pending_review", NOW + timedelta(days=5))
    _set(session, b, "pending_review", NOW + timedelta(days=2))
    items = ReviewQueue(session).list()
    assert [i.finding_id for i in items] == [b, a]
    assert items[1] == ReviewItem(
        finding_id=a,
        document_id=items[1].document_id,
        source_id="abc12_v1",
        check_module="flora_replications",
        category="uncited_replication",
        gate_status="pending_review",
        original_doi="10.1000/a",
        evidence_doi="10.1000/rep",
        doi_source="crossref",
        match_distance=0.3,
        expires_at=NOW + timedelta(days=5),
    )
    assert len(ReviewQueue(session).list(limit=1)) == 1


def test_list_other_status(session: Session):
    _, a, b = _seed(session)
    _set(session, a, "pending_review", NOW + timedelta(days=5))
    _set(session, b, "rejected")
    items = ReviewQueue(session).list(GateStatus.REJECTED)
    assert [i.finding_id for i in items] == [b]
    assert items[0].original_doi == "10.1000/b"
    assert items[0].doi_source is None
    assert items[0].match_distance == 0.28


def test_show_includes_reference_and_document(session: Session):
    doc_id, a, b = _seed(session)
    _set(session, a, "pending_review", NOW + timedelta(days=5))
    _set(session, b, "pending_review", NOW + timedelta(days=5))
    detail = ReviewQueue(session).show(a)
    assert detail.item.document_id == doc_id
    assert detail.raw_citation == "raw cite"
    assert detail.summary == "A summary."
    assert detail.evidence_url == "https://doi.org/10.1000/rep"
    assert detail.document_title == "A title"
    assert detail.landing_url == "https://osf.io/abc12"
    assert detail.reviewed_at is None
    assert detail.review_note is None
    assert ReviewQueue(session).show(b).raw_citation == "Orig (2013)"


def test_approve_pending(session: Session):
    _, a, _ = _seed(session)
    _set(session, a, "pending_review", NOW + timedelta(days=5))
    ReviewQueue(session).approve(a, now=NOW)
    row = _row(session, a)
    assert (row.gate_status, row.confidence) == ("approved", "high")
    assert row.reviewed_at == NOW
    assert row.review_note is None


def test_reject_with_note(session: Session):
    _, a, _ = _seed(session)
    _set(session, a, "pending_review", NOW + timedelta(days=5))
    ReviewQueue(session).reject(a, now=NOW, note="wrong paper")
    row = _row(session, a)
    assert (row.gate_status, row.confidence) == ("rejected", "low")
    assert (row.reviewed_at, row.review_note) == (NOW, "wrong paper")
    assert ReviewQueue(session).show(a).review_note == "wrong paper"


@pytest.mark.parametrize("status", ["auto_pass", "rejected"])
def test_approve_non_pending_raises_and_changes_nothing(session: Session, status: str):
    _, a, _ = _seed(session)
    _set(session, a, status)
    before = _row(session, a).confidence
    with pytest.raises(ReviewError, match=f"finding {a} is {status}, not pending_review"):
        ReviewQueue(session).approve(a, now=NOW)
    with pytest.raises(ReviewError):
        ReviewQueue(session).reject(a, now=NOW)
    row = _row(session, a)
    assert (row.gate_status, row.confidence, row.reviewed_at) == (status, before, None)


def test_approve_after_ttl_marks_expired_and_raises(session: Session):
    _, a, _ = _seed(session)
    _set(session, a, "pending_review", NOW)
    with pytest.raises(ReviewError, match=f"finding {a} expired at"):
        ReviewQueue(session).approve(a, now=NOW)
    session.commit()
    row = _row(session, a)
    assert row.gate_status == "expired"
    assert row.reviewed_at is None


def test_expire_marks_only_past_ttl_pending(session: Session):
    _, a, b = _seed(session)
    _set(session, a, "pending_review", NOW)
    queue = ReviewQueue(session)
    assert queue.expire(now=NOW - timedelta(seconds=1)) == 0
    assert _row(session, a).gate_status == "pending_review"
    _set(session, b, "auto_pass")
    assert queue.expire(now=NOW) == 1
    assert _row(session, a).gate_status == "expired"
    assert _row(session, b).gate_status == "auto_pass"
    assert queue.expire(now=NOW) == 0


def test_unknown_id_raises(session: Session):
    with pytest.raises(ReviewError, match="finding 99 not found"):
        ReviewQueue(session).approve(99, now=NOW)
    with pytest.raises(ReviewError, match="finding 99 not found"):
        ReviewQueue(session).show(99)


def test_list_excludes_pending_past_ttl_when_now_given(session: Session):
    _, a, b = _seed(session)
    _set(session, a, "pending_review", NOW - timedelta(seconds=1))
    _set(session, b, "pending_review", NOW + timedelta(days=1))
    assert [i.finding_id for i in ReviewQueue(session).list(now=NOW)] == [b]
    assert [i.finding_id for i in ReviewQueue(session).list()] == [a, b]
    assert _row(session, a).gate_status == "pending_review"


def test_show_reports_expired_for_pending_past_ttl(session: Session):
    _, a, _ = _seed(session)
    _set(session, a, "pending_review", NOW)
    assert ReviewQueue(session).show(a, now=NOW).item.gate_status == "expired"
    assert ReviewQueue(session).show(a).item.gate_status == "pending_review"
    assert ReviewQueue(session).show(a, now=NOW - timedelta(seconds=1)).item.gate_status == (
        "pending_review"
    )
    assert _row(session, a).gate_status == "pending_review"
