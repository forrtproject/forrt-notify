import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy import update
from typer.testing import CliRunner

from forrt_notify.cli import app
from forrt_notify.models.db import Base, FindingRow, Reference, make_engine, make_session_factory
from forrt_notify.models.repositories import DocumentRepo, FindingRepo, ReferenceRepo
from forrt_notify.models.schemas import (
    ExtractedReference,
    Finding,
    FindingCategory,
    SourceDocument,
    WorkType,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FUTURE = datetime(2099, 1, 1, tzinfo=UTC)
PAST = datetime(2020, 1, 1, tzinfo=UTC)


@pytest.fixture
def factory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    url = f"sqlite:///{tmp_path / 'notify.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.chdir(REPO_ROOT)
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def _seed(factory, expires_at: datetime | None = FUTURE) -> int:
    with factory.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(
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
        ReferenceRepo(s).replace(
            doc_id, [ExtractedReference(ref_index=1, raw_citation="raw cite", doi="10.1000/a")]
        )
        s.execute(update(Reference).values(doi_source="crossref", match_distance=0.3))
        FindingRepo(s).add(
            doc_id,
            "flora_replications",
            [
                Finding(
                    check_module="flora_replications",
                    category=FindingCategory.UNCITED_REPLICATION,
                    original_doi="10.1000/a",
                    original_citation="raw cite",
                    evidence_doi="10.1000/rep",
                    evidence_url="https://doi.org/10.1000/rep",
                    summary="A summary.",
                    confidence="ungated",
                    match_distance=0.3,
                    payload={},
                )
            ],
            ReferenceRepo(s).reference_ids_by_doi(doc_id),
        )
        row = s.query(FindingRow).one()
        row.gate_status = "pending_review"
        row.gated_at = datetime(2026, 11, 1, tzinfo=UTC)
        row.expires_at = expires_at
        return row.id


def _row(factory, fid: int) -> FindingRow:
    with factory() as s:
        row = s.get(FindingRow, fid)
        assert row is not None
        s.expunge(row)
        return row


def test_review_list_default_pending(factory):
    fid = _seed(factory)
    result = CliRunner().invoke(app, ["review", "list"])
    assert result.exit_code == 0, result.output
    *fields, expires = result.output.strip().split("\t")
    assert fields == [
        str(fid),
        "abc12_v1",
        "flora_replications",
        "uncited_replication",
        "10.1000/a",
        "crossref",
        "0.300",
    ]
    assert expires.startswith("2099-01-01")


def test_review_list_empty(factory):
    result = CliRunner().invoke(app, ["review", "list", "--status", "rejected"])
    assert result.exit_code == 0
    assert result.output.strip() == "no findings"


def test_review_list_bad_status_exits_2(factory):
    result = CliRunner().invoke(app, ["review", "list", "--status", "bogus"])
    assert result.exit_code == 2


def test_review_show_json(factory):
    fid = _seed(factory)
    result = CliRunner().invoke(app, ["review", "show", str(fid)])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["item"]["finding_id"] == fid
    assert data["raw_citation"] == "raw cite"
    assert data["document_title"] == "A title"
    assert data["item"]["expires_at"].startswith("2099-01-01")


def test_review_approve_then_list_empty(factory):
    fid = _seed(factory)
    result = CliRunner().invoke(app, ["review", "approve", str(fid)])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"finding {fid} approved"
    assert _row(factory, fid).gate_status == "approved"
    listed = CliRunner().invoke(app, ["review", "list"])
    assert listed.output.strip() == "no findings"


def test_review_reject_note_stored(factory):
    fid = _seed(factory)
    result = CliRunner().invoke(app, ["review", "reject", str(fid), "--note", "wrong match"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == f"finding {fid} rejected"
    row = _row(factory, fid)
    assert (row.gate_status, row.review_note) == ("rejected", "wrong match")


def test_review_approve_non_pending_exits_1(factory):
    fid = _seed(factory)
    assert CliRunner().invoke(app, ["review", "reject", str(fid)]).exit_code == 0
    result = CliRunner().invoke(app, ["review", "approve", str(fid)])
    assert result.exit_code == 1
    assert "not pending_review" in result.output
    assert _row(factory, fid).gate_status == "rejected"


def test_review_approve_expired_persists_expired(factory):
    fid = _seed(factory, expires_at=PAST)
    result = CliRunner().invoke(app, ["review", "approve", str(fid)])
    assert result.exit_code == 1
    assert "expired" in result.output
    assert _row(factory, fid).gate_status == "expired"


def test_review_expire_count(factory):
    fid = _seed(factory, expires_at=PAST)
    result = CliRunner().invoke(app, ["review", "expire"])
    assert result.exit_code == 0, result.output
    assert result.output.strip() == "expired 1"
    assert _row(factory, fid).gate_status == "expired"
