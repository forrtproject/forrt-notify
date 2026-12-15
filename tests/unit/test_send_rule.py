from datetime import UTC, datetime

import pytest

from forrt_notify.gating import GateStatus, find_ready
from forrt_notify.models.db import Document, FindingRow

G = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def session(session_factory):
    with session_factory() as s:
        yield s


def _doc(session, n: int, status: str = "gated") -> int:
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


def _finding(session, doc_id: int, gate_status: GateStatus) -> int:
    row = FindingRow(
        document_id=doc_id,
        check_module="m",
        category="c",
        original_doi="10.1/a",
        confidence="high",
        gate_status=gate_status,
        gated_at=G,
    )
    session.add(row)
    session.flush()
    return row.id


def test_find_ready_returns_only_passed_findings_of_gated_documents(session):
    mixed, rejected, unchecked, empty = (
        _doc(session, 1),
        _doc(session, 2),
        _doc(session, 3, "checked"),
        _doc(session, 4),
    )
    first = _finding(session, mixed, GateStatus.AUTO_PASS)
    _finding(session, mixed, GateStatus.REJECTED)
    _finding(session, mixed, GateStatus.UNGATED)
    second = _finding(session, mixed, GateStatus.AUTO_PASS)
    _finding(session, rejected, GateStatus.REJECTED)
    _finding(session, unchecked, GateStatus.AUTO_PASS)
    assert find_ready(session, limit=10) == [(mixed, (first, second))]
    assert empty not in dict(find_ready(session, limit=10))


def test_find_ready_limit_counts_documents(session):
    docs = [_doc(session, n) for n in (1, 2)]
    for doc_id in docs:
        _finding(session, doc_id, GateStatus.AUTO_PASS)
        _finding(session, doc_id, GateStatus.AUTO_PASS)
    assert [d for d, _ in find_ready(session, limit=1)] == docs[:1]
    assert [d for d, _ in find_ready(session, limit=2)] == docs
    assert find_ready(session, limit=0) == []
    assert find_ready(session, limit=-1) == []
