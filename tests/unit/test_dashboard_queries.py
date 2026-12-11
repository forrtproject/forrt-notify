from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Base,
    Document,
    FindingRow,
    Notification,
    PipelineRun,
    database_label,
    make_engine,
    make_readonly_engine,
)
from forrt_notify.models.queries import (
    LeaseInfo,
    active_lease,
    document_counts,
    documents_by_status,
    findings_by_module,
    notification_counts,
    recent_runs,
    review_queue,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    url = f"sqlite:///{tmp_path / 't.db'}"
    Base.metadata.create_all(make_engine(url))
    return url


@pytest.fixture
def seed(db_url: str):  # type: ignore[no-untyped-def]
    with Session(make_engine(db_url)) as s:
        yield s
        s.commit()


@pytest.fixture
def ro(db_url: str, seed: Session):  # type: ignore[no-untyped-def]
    seed.commit()
    with Session(make_readonly_engine(db_url)) as s:
        yield s


def _doc(n: int, status: str, published_day: int = 1) -> Document:
    return Document(
        source="osf",
        source_id=f"osf:{n}",
        work_family_id=f"fam{n}",
        work_type="preprint",
        provider="psyarxiv",
        title=f"Title {n}",
        landing_url="https://x",
        status=status,
        published_at=datetime(2026, 1, published_day, tzinfo=UTC),
    )


def _finding(module: str, gate: str, doc_id: int, expires: datetime | None = None) -> FindingRow:
    return FindingRow(
        document_id=doc_id,
        original_doi="10.1/x",
        check_module=module,
        category="c",
        confidence="high",
        gate_status=gate,
        expires_at=expires,
    )


def test_readonly_engine_missing_file_raises_and_creates_nothing(tmp_path: Path) -> None:
    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        make_readonly_engine(f"sqlite:///{path}")
    assert not path.exists()


def test_readonly_engine_rejects_writes(db_url: str) -> None:
    engine = make_readonly_engine(db_url)
    with engine.connect() as conn, pytest.raises(OperationalError):
        conn.execute(sa.text("INSERT INTO sync_state (source, cursor_json) VALUES ('a', '{}')"))


def test_readonly_engine_rejects_memory() -> None:
    with pytest.raises(ValueError):
        make_readonly_engine("sqlite://")


def test_readonly_engine_handles_hash_in_path(tmp_path: Path) -> None:
    url = f"sqlite:///{tmp_path / 'a#b.db'}"
    engine = make_engine(url)
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(_doc(1, "parsed"))
        s.commit()
    before = sorted(p.name for p in tmp_path.iterdir())
    with Session(make_readonly_engine(url)) as s:
        assert document_counts(s)["parsed"] == 1
    assert sorted(p.name for p in tmp_path.iterdir()) == before


def test_database_label_hides_credentials() -> None:
    assert (
        database_label("postgresql+psycopg://user:secret@db.example:5432/notify")
        == "postgresql://db.example/notify"
    )
    assert (
        database_label("postgresql+psycopg:///notify?host=/var/run/postgresql")
        == "postgresql://localhost/notify"
    )
    assert database_label("postgresql://db.example") == "postgresql://db.example/"
    assert database_label("sqlite:///./data/x.db") == "./data/x.db"


def test_document_counts_include_zero_statuses(seed: Session, ro: Session) -> None:
    seed.add_all([_doc(1, "parsed"), _doc(2, "parsed"), _doc(3, "skipped"), _doc(4, "weird")])
    seed.commit()
    counts = document_counts(ro)
    assert counts["parsed"] == 2
    assert counts["skipped"] == 1
    assert counts["notified"] == 0
    assert counts["weird"] == 1


def test_findings_by_module_groups(seed: Session, ro: Session) -> None:
    seed.add(_doc(1, "checked"))
    seed.flush()
    seed.add_all(
        [
            _finding("flora", "pending_review", 1),
            _finding("flora", "pending_review", 1),
            _finding("flora", "approved", 1),
            _finding("retraction", "approved", 1),
        ]
    )
    seed.commit()
    rows = [(f.check_module, f.gate_status, f.count) for f in findings_by_module(ro)]
    assert rows == [
        ("flora", "approved", 1),
        ("flora", "pending_review", 2),
        ("retraction", "approved", 1),
    ]


def test_review_queue_pending_and_next_expiry(seed: Session, ro: Session) -> None:
    seed.add(_doc(1, "gated"))
    seed.flush()
    early, late = NOW + timedelta(days=1), NOW + timedelta(days=3)
    seed.add_all(
        [
            _finding("flora", "pending_review", 1, late),
            _finding("flora", "pending_review", 1, early),
            _finding("flora", "approved", 1, NOW),
        ]
    )
    seed.commit()
    summary = review_queue(ro)
    assert summary.pending == 2
    assert summary.next_expiry == early


def test_review_queue_empty(ro: Session) -> None:
    summary = review_queue(ro)
    assert (summary.pending, summary.next_expiry) == (0, None)


def test_notification_counts(seed: Session, ro: Session) -> None:
    seed.add(_doc(1, "notified"))
    seed.flush()
    seed.add_all(
        Notification(document_id=1, recipient_policy="p", status=s)
        for s in ("sent", "sent", "failed")
    )
    seed.commit()
    assert notification_counts(ro) == {"sent": 2, "failed": 1}


def test_active_lease_ignores_expired_and_finished(seed: Session, ro: Session) -> None:
    def lease(holder: str, expires: datetime, finished: bool) -> PipelineRun:
        return PipelineRun(
            stage="lease",
            started_at=NOW - timedelta(minutes=5),
            finished_at=NOW if finished else None,
            meta_json={"holder": holder, "expires_at": expires.isoformat()},
        )

    expired = lease("old", NOW - timedelta(hours=1), False)
    seed.add_all([expired, lease("done", NOW + timedelta(hours=1), True)])
    seed.commit()
    assert active_lease(ro, NOW) is None
    seed.delete(expired)
    seed.commit()
    seed.add(lease("live", NOW + timedelta(hours=1), False))
    seed.commit()
    assert active_lease(ro, NOW) == LeaseInfo(
        holder="live", started_at=NOW - timedelta(minutes=5), expires_at=NOW + timedelta(hours=1)
    )


@pytest.mark.parametrize(
    "meta",
    [
        {},
        {"holder": "x", "expires_at": "not a date"},
        {"holder": "x", "expires_at": "2026-12-10T13:00:00"},
    ],
)
def test_active_lease_skips_malformed_rows(seed: Session, ro: Session, meta: dict) -> None:
    seed.add(PipelineRun(stage="lease", started_at=NOW - timedelta(minutes=5), meta_json=meta))
    seed.commit()
    assert active_lease(ro, NOW) is None


def test_recent_runs_excludes_lease_and_orders_newest_first(seed: Session, ro: Session) -> None:
    t0 = NOW - timedelta(hours=2)
    seed.add_all(
        [
            PipelineRun(stage="lease", started_at=NOW, meta_json={}),
            PipelineRun(
                stage="ingest",
                source="osf",
                started_at=t0,
                finished_at=t0 + timedelta(minutes=1),
                items_processed=3,
                meta_json={"stopped_early": True},
            ),
            PipelineRun(stage="parse", started_at=t0 + timedelta(hours=1)),
        ]
    )
    seed.commit()
    runs = recent_runs(ro, 10)
    assert [r.stage for r in runs] == ["parse", "ingest"]
    assert runs[0].duration_seconds is None
    assert runs[0].stopped_early is None
    assert runs[1].duration_seconds == 60.0
    assert runs[1].stopped_early is True
    assert runs[1].items_processed == 3


def test_documents_by_status_filters_and_limits(seed: Session, ro: Session) -> None:
    seed.add_all(
        [_doc(1, "skipped", 1), _doc(2, "skipped", 3), _doc(3, "skipped", 2), _doc(4, "parsed")]
    )
    seed.commit()
    docs = documents_by_status(ro, "skipped", 2)
    assert [d.source_id for d in docs] == ["osf:2", "osf:3"]
    assert docs[0].title == "Title 2"
    assert docs[0].provider == "psyarxiv"
