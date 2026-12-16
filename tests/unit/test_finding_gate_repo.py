from datetime import UTC, datetime

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from forrt_notify.gating import GateDecision, GateStatus
from forrt_notify.models.db import FindingRow, Reference
from forrt_notify.models.repositories import (
    DocumentRepo,
    FindingRepo,
    GateInput,
    ReferenceRepo,
)
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)

NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def session(session_factory):
    with session_factory() as s:
        yield s


def _finding(original_doi: str, distance: float | None) -> Finding:
    return Finding(
        check_module="flora_replications",
        category=FindingCategory.UNCITED_REPLICATION,
        original_doi=original_doi,
        original_citation="Orig (2013)",
        evidence_doi="10.1000/rep",
        evidence_url="https://doi.org/10.1000/rep",
        summary="A summary.",
        confidence="ungated",
        match_distance=distance,
        payload={},
    )


def _seed(session: Session) -> int:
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
        doc_id, [ExtractedReference(ref_index=1, raw_citation="raw", doi="10.1000/a")]
    )
    session.execute(update(Reference).values(doi_source="crossref", match_distance=0.3))
    ids = ReferenceRepo(session).reference_ids_by_doi(doc_id)
    FindingRepo(session).add(
        doc_id,
        "flora_replications",
        [_finding("10.1000/a", 0.3), _finding("10.1000/b", 0.1)],
        ids,
    )
    return doc_id


def _ids(session: Session) -> list[int]:
    return list(session.scalars(select(FindingRow.id).order_by(FindingRow.id)))


def test_ungated_for_document_reference_and_document_level(session: Session):
    doc_id = _seed(session)
    id1, id2 = _ids(session)
    repo = FindingRepo(session)
    assert repo.ungated_for_document(doc_id) == [
        GateInput(id1, "raw", "10.1000/a", 0.3),
        GateInput(id2, None, "10.1000/b", 0.1),
    ]
    repo.apply_gate(id1, GateDecision(GateStatus.AUTO_PASS, "high", "r"), now=NOW)
    assert repo.ungated_for_document(doc_id) == [GateInput(id2, None, "10.1000/b", 0.1)]


def test_apply_gate_stores_the_decision(session: Session):
    _seed(session)
    fid = _ids(session)[0]
    FindingRepo(session).apply_gate(fid, GateDecision(GateStatus.REJECTED, "low", "r"), now=NOW)
    row = session.get(FindingRow, fid)
    assert row is not None
    assert (row.gate_status, row.confidence, row.gated_at) == ("rejected", "low", NOW)


def test_apply_gate_twice_raises(session: Session):
    _seed(session)
    fid = _ids(session)[0]
    decision = GateDecision(GateStatus.AUTO_PASS, "high", "r")
    repo = FindingRepo(session)
    repo.apply_gate(fid, decision, now=NOW)
    with pytest.raises(ValueError):
        repo.apply_gate(fid, decision, now=NOW)


def test_apply_gate_unknown_id_raises(session: Session):
    with pytest.raises(LookupError):
        FindingRepo(session).apply_gate(
            999, GateDecision(GateStatus.AUTO_PASS, "high", "r"), now=NOW
        )
