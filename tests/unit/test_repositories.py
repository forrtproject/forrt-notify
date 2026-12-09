from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from forrt_notify.models.db import Base, Document, Notification, make_session_factory
from forrt_notify.models.repositories import DocumentRepo, PipelineRunRepo, SyncStateRepo
from forrt_notify.models.schemas import SourceDocument, WorkType


@pytest.fixture
def session():
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        yield s


def _doc(**overrides) -> SourceDocument:
    data = {
        "source": "osf_preprints",
        "source_id": "abc12_v1",
        "work_family_id": "abc12",
        "version": 1,
        "work_type": WorkType.PREPRINT,
        "provider": "psyarxiv",
        "title": "A title",
        "doi": "10.31234/osf.io/abc12",
        "related_dois": ["10.1/x"],
        "landing_url": "https://osf.io/abc12",
        "file_url": "https://osf.io/download/abc12",
        "file_mime": "application/pdf",
        "published_at": datetime(2026, 10, 1, 12, 0, tzinfo=UTC),
        "metadata": {"is_latest_version": True},
    }
    data.update(overrides)
    return SourceDocument(**data)


def test_upsert_new_document_is_created(session: Session):
    doc_id, created = DocumentRepo(session).upsert(_doc())
    assert created is True
    assert doc_id > 0


def test_upsert_existing_updates_in_place(session: Session):
    repo = DocumentRepo(session)
    first_id, _ = repo.upsert(_doc())
    second_id, created = repo.upsert(_doc(title="New title"))
    assert (second_id, created) == (first_id, False)
    stored = repo.get_by_source_id("abc12_v1")
    assert stored is not None
    assert stored.title == "New title"


def test_get_by_source_id_round_trips(session: Session):
    repo = DocumentRepo(session)
    doc = _doc()
    repo.upsert(doc)
    session.expire_all()
    assert repo.get_by_source_id("abc12_v1") == doc


def test_non_utc_published_at_keeps_the_instant(session: Session):
    repo = DocumentRepo(session)
    local = datetime(2026, 10, 1, 12, 0, tzinfo=timezone(timedelta(hours=2)))
    repo.upsert(_doc(published_at=local))
    session.expire_all()
    stored = repo.get_by_source_id("abc12_v1")
    assert stored is not None
    assert stored.published_at == datetime(2026, 10, 1, 10, 0, tzinfo=UTC)
    assert stored.published_at.utcoffset() == timedelta(0)


def test_get_by_source_id_missing(session: Session):
    assert DocumentRepo(session).get_by_source_id("nope") is None


def test_sync_state_round_trip(session: Session):
    repo = SyncStateRepo(session)
    assert repo.get("osf_preprints") is None
    repo.set("osf_preprints", {"date_published": "2026-10-01T00:00:00+00:00"})
    repo.set("osf_preprints", {"date_published": "2026-10-02T00:00:00+00:00"})
    session.expire_all()
    assert repo.get("osf_preprints") == {"date_published": "2026-10-02T00:00:00+00:00"}


def test_pipeline_run_start_finish(session: Session):
    repo = PipelineRunRepo(session)
    pk = repo.start(stage="ingest", source="osf_preprints", run_id="r1")
    repo.finish(pk, items_processed=3, errors_count=1, meta={"k": "v"})
    from forrt_notify.models.db import PipelineRun

    row = session.get(PipelineRun, pk)
    assert row is not None
    assert (row.items_processed, row.errors_count) == (3, 1)
    assert row.meta_json == {"run_id": "r1", "k": "v"}
    assert row.finished_at is not None


def _notification(doc_id: int, status: str) -> Notification:
    return Notification(
        work_family_id="abc12",
        document_id=doc_id,
        finding_ids_json=[],
        recipient_policy="dry",
        status=status,
    )


def test_second_sent_notification_per_family_rejected(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    session.add(_notification(doc_id, "sent"))
    session.flush()
    session.add(_notification(doc_id, "sent"))
    with pytest.raises(IntegrityError):
        session.flush()


def test_multiple_dry_run_notifications_allowed(session: Session):
    doc_id, _ = DocumentRepo(session).upsert(_doc())
    session.add_all([_notification(doc_id, "dry_run"), _notification(doc_id, "dry_run")])
    session.flush()
    assert session.query(Notification).count() == 2
    assert session.query(Document).count() == 1
