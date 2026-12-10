from datetime import UTC, datetime, timedelta

import pytest

from forrt_notify.gating import GateStatus
from forrt_notify.gating.send_rule import GatedFinding, find_ready, send_decision
from forrt_notify.models.db import Base, Document, FindingRow, make_engine, make_session_factory

G = datetime(2026, 11, 1, tzinfo=UTC)
HOLD = timedelta(hours=48)


def _f(fid: int, status: GateStatus, expires_at: datetime | None = None) -> GatedFinding:
    gated_at = None if status is GateStatus.UNGATED else G
    return GatedFinding(fid, status, gated_at, expires_at)


def _pending(fid: int) -> GatedFinding:
    return _f(fid, GateStatus.PENDING_REVIEW, G + timedelta(days=14))


def test_all_passed_ready_now():
    d = send_decision(
        [_f(2, GateStatus.APPROVED), _f(1, GateStatus.AUTO_PASS)], now=G, mixed_hold=HOLD
    )
    assert (d.ready, d.finding_ids, d.reason) == (True, (1, 2), "all_passed")


def test_mixed_holds_until_48h():
    d = send_decision(
        [_f(1, GateStatus.AUTO_PASS), _pending(2)],
        now=G + timedelta(hours=47, minutes=59),
        mixed_hold=HOLD,
    )
    assert (d.ready, d.finding_ids, d.hold_until, d.reason) == (
        False,
        (),
        G + HOLD,
        "mixed_hold",
    )


def test_mixed_after_hold_sends_passed_only():
    d = send_decision([_f(1, GateStatus.AUTO_PASS), _pending(2)], now=G + HOLD, mixed_hold=HOLD)
    assert (d.ready, d.finding_ids, d.hold_until, d.reason) == (
        True,
        (1,),
        None,
        "mixed_hold_elapsed",
    )


def test_mixed_pending_resolved_early_is_ready():
    d = send_decision(
        [_f(1, GateStatus.AUTO_PASS), _f(2, GateStatus.APPROVED)],
        now=G + timedelta(hours=1),
        mixed_hold=HOLD,
    )
    assert (d.ready, d.finding_ids, d.reason) == (True, (1, 2), "all_passed")


def test_only_pending_never_ready():
    d = send_decision([_pending(1)], now=G + timedelta(days=13), mixed_hold=HOLD)
    assert (d.ready, d.finding_ids, d.reason) == (False, (), "awaiting_review")


def test_only_pending_then_approved_is_ready():
    d = send_decision([_f(1, GateStatus.APPROVED)], now=G + timedelta(days=3), mixed_hold=HOLD)
    assert (d.ready, d.finding_ids, d.reason) == (True, (1,), "all_passed")


def test_pending_past_expiry_counts_as_expired():
    expiry = G + timedelta(days=14)
    d = send_decision(
        [GatedFinding(1, GateStatus.PENDING_REVIEW, G, expiry)], now=expiry, mixed_hold=HOLD
    )
    assert (d.ready, d.finding_ids, d.reason) == (False, (), "nothing_passed")


def test_no_findings_is_nothing_passed():
    d = send_decision([], now=G, mixed_hold=HOLD)
    assert (d.ready, d.reason) == (False, "nothing_passed")


def test_regression_70_never_includes_rejected_expired_pending_or_ungated():
    findings = [
        _f(1, GateStatus.AUTO_PASS),
        _f(2, GateStatus.APPROVED),
        _f(3, GateStatus.REJECTED),
        _f(4, GateStatus.EXPIRED),
        _pending(5),
        _f(6, GateStatus.UNGATED),
    ]
    d = send_decision(findings, now=G + timedelta(days=3), mixed_hold=HOLD)
    assert d.ready
    assert d.finding_ids == (1, 2)


@pytest.fixture
def session():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def _doc(session, n: int, status: str) -> int:
    doc = Document(
        source="osf_preprints",
        source_id=f"d{n}",
        work_family_id=f"d{n}",
        work_type="preprint",
        title="t",
        landing_url="https://osf.io/x",
        status=status,
        published_at=G,
    )
    session.add(doc)
    session.flush()
    return doc.id


def _finding(session, doc_id: int, gate_status: GateStatus, expires_at=None) -> None:
    session.add(
        FindingRow(
            document_id=doc_id,
            check_module="m",
            category="c",
            original_doi="10.1/a",
            confidence="high",
            gate_status=gate_status,
            gated_at=G,
            expires_at=expires_at,
        )
    )


def test_find_ready_filters_status_and_limit(session):
    d1 = _doc(session, 1, "gated")
    d2 = _doc(session, 2, "gated")
    d3 = _doc(session, 3, "gated")
    d4 = _doc(session, 4, "checked")
    _finding(session, d1, GateStatus.AUTO_PASS)
    _finding(session, d2, GateStatus.AUTO_PASS)
    _finding(session, d2, GateStatus.PENDING_REVIEW, G + timedelta(days=14))
    _finding(session, d3, GateStatus.APPROVED)
    _finding(session, d4, GateStatus.AUTO_PASS)
    session.flush()

    now = G + timedelta(hours=1)
    ready = find_ready(session, now=now, mixed_hold=HOLD, limit=10)
    assert [doc_id for doc_id, _ in ready] == [d1, d3]
    assert all(d.ready for _, d in ready)
    assert [i for i, _ in find_ready(session, now=now, mixed_hold=HOLD, limit=1)] == [d1]


def test_find_ready_skips_gated_documents_without_passed_findings(session):
    d1 = _doc(session, 1, "gated")
    d2 = _doc(session, 2, "gated")
    d3 = _doc(session, 3, "gated")
    d4 = _doc(session, 4, "gated")
    _finding(session, d1, GateStatus.REJECTED)
    _finding(session, d2, GateStatus.EXPIRED)
    _finding(session, d4, GateStatus.AUTO_PASS)
    session.flush()
    ready = find_ready(session, now=G, mixed_hold=HOLD, limit=10)
    assert [doc_id for doc_id, _ in ready] == [d4]
    assert d3 not in [doc_id for doc_id, _ in ready]


def test_find_ready_limit_zero_or_negative_returns_nothing(session):
    _finding(session, _doc(session, 1, "gated"), GateStatus.AUTO_PASS)
    session.flush()
    assert find_ready(session, now=G, mixed_hold=HOLD, limit=0) == []
    assert find_ready(session, now=G, mixed_hold=HOLD, limit=-1) == []
