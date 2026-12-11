from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from typer.testing import CliRunner

from alembic import command
from forrt_notify.cli import app
from forrt_notify.models.db import Document, make_engine, make_session_factory
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo
from forrt_notify.models.schemas import SourceDocument, WorkType
from forrt_notify.pipeline.lease import acquire_lease

REPO_ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
def sf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    url = f"sqlite:///{tmp_path / 'notify.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("FORRT_NOTIFY_ENV_FILE", str(tmp_path / "missing.env"))
    monkeypatch.chdir(REPO_ROOT)
    command.upgrade(Config(str(REPO_ROOT / "alembic.ini")), "head")
    return make_session_factory(make_engine(url))


def add(sf, i: int, status: str, *, problem: tuple[str, str] | None = None) -> int:
    doc = SourceDocument(
        source="fake",
        source_id=f"d{i}",
        work_family_id=f"d{i}",
        work_type=WorkType.PREPRINT,
        title=f"Doc {i}",
        landing_url="https://example.org",
        published_at=datetime(2026, 10, 1, tzinfo=UTC),
    )
    with sf.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(doc)
        DocumentRepo(s).set_status(doc_id, status)
        if problem:
            ErrorRepo(s).record(doc_id, *problem, NOW)
    return doc_id


def state(sf, doc_id: int):
    with sf() as s:
        err = ErrorRepo(s).get(doc_id)
        return s.get(Document, doc_id).status, err


def test_retry_paper_reruns_only_that_paper_and_clears_its_problem(sf):
    target = add(sf, 1, "checked", problem=("gate", "KeyError"))
    bystander = add(sf, 2, "checked")
    result = CliRunner().invoke(app, ["retry", "--paper", "d1"])
    assert result.exit_code == 0, result.output
    assert state(sf, target) == ("gated", None)
    assert state(sf, bystander)[0] == "checked"


def test_retry_stage_reruns_every_paper_with_a_problem_at_that_stage(sf):
    first = add(sf, 1, "checked", problem=("gate", "KeyError"))
    second = add(sf, 2, "checked", problem=("gate", "KeyError"))
    other_stage = add(sf, 3, "parsed", problem=("enrich", "ReadTimeout"))
    unflagged = add(sf, 4, "checked")
    result = CliRunner().invoke(app, ["retry", "--stage", "gate"])
    assert result.exit_code == 0, result.output
    assert state(sf, first) == ("gated", None)
    assert state(sf, second) == ("gated", None)
    assert state(sf, other_stage)[0] == "parsed"
    assert state(sf, unflagged)[0] == "checked"


def test_retry_keeps_problem_row_when_stage_fails_again(sf, monkeypatch):
    import forrt_notify.pipeline.gate as stage

    doc_id = add(sf, 1, "checked", problem=("gate", "KeyError"))
    add_finding_error = lambda *a, **k: (_ for _ in ()).throw(KeyError("x"))  # noqa: E731
    monkeypatch.setattr(stage.FindingRepo, "ungated_for_document", add_finding_error)
    result = CliRunner().invoke(app, ["retry", "--paper", "d1"])
    assert result.exit_code == 1
    status, err = state(sf, doc_id)
    assert (status, err.stage, err.attempts) == ("checked", "gate", 2)


def test_retry_unknown_paper_exits_2(sf):
    assert CliRunner().invoke(app, ["retry", "--paper", "nope"]).exit_code == 2


def test_retry_paper_past_the_retry_stages_exits_2(sf):
    add(sf, 1, "notified")
    assert CliRunner().invoke(app, ["retry", "--paper", "d1"]).exit_code == 2


def test_retry_exits_3_when_busy(sf):
    add(sf, 1, "checked", problem=("gate", "KeyError"))
    acquire_lease(sf, holder="run-a", ttl=timedelta(hours=1), now=datetime.now(UTC))
    result = CliRunner().invoke(app, ["retry", "--stage", "gate"])
    assert result.exit_code == 3
    assert "pipeline busy" in result.output
