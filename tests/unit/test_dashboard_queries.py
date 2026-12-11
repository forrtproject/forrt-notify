from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Base,
    Document,
    DocumentArtifact,
    FindingRow,
    Notification,
    NotificationFinding,
    PipelineRun,
    Reference,
    database_label,
    make_engine,
    make_readonly_engine,
)
from forrt_notify.models.queries import (
    DayCount,
    LeaseInfo,
    active_lease,
    document_counts,
    documents_by_status,
    findings_by_module,
    ingest_activity,
    notification_counts,
    provider_counts,
    recent_runs,
    review_queue,
    step_items,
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


def _ingested(n: int, status: str, at: datetime, provider: str | None = "psyarxiv") -> Document:
    doc = _doc(n, status)
    doc.ingested_at = at
    doc.provider = provider
    return doc


def test_ingest_activity_buckets_by_utc_day_and_status(seed: Session, ro: Session) -> None:
    seed.add_all(
        [
            _ingested(1, "ingested", datetime(2026, 12, 8, 23, 59, tzinfo=UTC)),
            _ingested(2, "notified", datetime(2026, 12, 8, 0, 0, tzinfo=UTC)),
            _ingested(3, "notified", datetime(2026, 12, 8, 5, 0, tzinfo=UTC)),
            _ingested(4, "ingested", datetime(2026, 12, 10, 1, 0, tzinfo=UTC)),
            _ingested(5, "ingested", datetime(2026, 12, 6, 11, 59, tzinfo=UTC)),
        ]
    )
    seed.commit()
    days = ingest_activity(ro, days=3, now=NOW)
    assert days == [
        DayCount(date(2026, 12, 7), {}),
        DayCount(date(2026, 12, 8), {"ingested": 1, "notified": 2}),
        DayCount(date(2026, 12, 9), {}),
        DayCount(date(2026, 12, 10), {"ingested": 1}),
    ]


def test_ingest_activity_includes_documents_exactly_at_window_start(
    seed: Session, ro: Session
) -> None:
    seed.add_all(
        [
            _ingested(1, "ingested", NOW - timedelta(days=2)),
            _ingested(2, "ingested", NOW - timedelta(days=2, seconds=1)),
        ]
    )
    seed.commit()
    days = ingest_activity(ro, days=2, now=NOW)
    assert [d.date for d in days] == [date(2026, 12, 8), date(2026, 12, 9), date(2026, 12, 10)]
    assert days[0].statuses == {"ingested": 1}


def test_provider_counts_largest_first_with_unknown(seed: Session, ro: Session) -> None:
    seed.add_all(
        [
            _ingested(1, "ingested", NOW, "osf"),
            _ingested(2, "ingested", NOW, "psyarxiv"),
            _ingested(3, "ingested", NOW, "psyarxiv"),
            _ingested(4, "ingested", NOW, None),
        ]
    )
    seed.commit()
    counts = provider_counts(ro)
    assert list(counts.items()) == [("psyarxiv", 2), ("osf", 1), ("unknown", 1)]


def test_recent_runs_filters_by_stage(seed: Session, ro: Session) -> None:
    seed.add_all(
        [
            PipelineRun(stage="parse", started_at=NOW),
            PipelineRun(stage="ingest", started_at=NOW),
            PipelineRun(stage="parse", started_at=NOW - timedelta(hours=1)),
        ]
    )
    seed.commit()
    assert [r.stage for r in recent_runs(ro, 10, "parse")] == ["parse", "parse"]
    assert recent_runs(ro, 10, "nope") == []
    assert len(recent_runs(ro, 10)) == 3


def _seed_pipeline(seed: Session) -> None:
    docs = [_doc(n, "notified") for n in (1, 2, 3)]
    for i, d in enumerate(docs):
        d.ingested_at = NOW - timedelta(hours=3 - i)
    seed.add_all(docs)
    seed.flush()
    seed.add_all(
        [
            DocumentArtifact(document_id=1, parsed_at=NOW - timedelta(hours=2)),
            DocumentArtifact(document_id=2, parsed_at=NOW - timedelta(hours=1)),
            DocumentArtifact(document_id=3),
        ]
    )
    seed.add_all(
        [
            Reference(document_id=1, ref_index=0, raw_citation="short", doi="10.1/a"),
            Reference(
                document_id=2,
                ref_index=0,
                raw_citation="x" * 200,
                doi="10.1/b",
                doi_source="crossref",
                match_distance=0.123456,
            ),
            Reference(document_id=2, ref_index=1, raw_citation="no doi"),
        ]
    )
    seed.flush()
    seed.add_all(
        [
            FindingRow(
                reference_id=1,
                check_module="flora",
                category="replication",
                evidence_doi="10.9/e",
                confidence="high",
            ),
            FindingRow(
                document_id=2,
                original_doi="10.2/o",
                check_module="retraction",
                category="retracted",
                confidence="high",
                gate_status="auto_pass",
                gated_at=NOW,
                payload_json={"_stored": {"match_distance": 0.5}},
            ),
        ]
    )
    seed.flush()
    seed.add_all(
        [
            Notification(document_id=1, recipient_policy="p", status="sent", sent_at=NOW),
            Notification(document_id=2, recipient_policy="p", status="failed"),
        ]
    )
    seed.flush()
    seed.add_all(
        [
            NotificationFinding(notification_id=1, finding_id=1),
            NotificationFinding(notification_id=1, finding_id=2),
        ]
    )
    seed.commit()


def test_step_items_ingest(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "ingest", limit=10, offset=0)
    assert page.columns == ["Title", "Server", "Published", "Status"]
    assert page.total == 3
    assert [r[0] for r in page.rows] == ["Title 3", "Title 2", "Title 1"]
    assert page.rows[0][1:] == ["psyarxiv", "2026-01-01T00:00:00+00:00", "notified"]


def test_step_items_parse(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "parse", limit=10, offset=0)
    assert page.columns == ["Title", "References", "Parsed"]
    assert page.total == 2
    assert [r[:2] for r in page.rows] == [["Title 2", 2], ["Title 1", 1]]
    assert page.rows[0][2] == "2026-12-10T11:00:00+00:00"


def test_step_items_enrich_truncates_and_rounds(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "enrich", limit=10, offset=0)
    assert page.columns == ["Citation", "DOI", "Found by", "Distance"]
    assert page.total == 2
    citation, doi, source, distance = page.rows[0]
    assert (doi, source, distance) == ("10.1/b", "crossref", 0.123)
    assert isinstance(citation, str)
    assert len(citation) == 161 and citation.endswith("…")
    assert page.rows[1] == ["short", "10.1/a", None, None]


def test_step_items_check(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "check", limit=10, offset=0)
    assert page.columns == ["Check", "Category", "Cited DOI", "Evidence DOI", "Preprint"]
    assert page.rows == [
        ["retraction", "retracted", "10.2/o", None, "Title 2"],
        ["flora", "replication", "10.1/a", "10.9/e", "Title 1"],
    ]


def test_step_items_gate(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "gate", limit=10, offset=0)
    assert page.columns == ["Check", "Outcome", "Distance", "Gated"]
    assert page.total == 1
    assert page.rows == [["retraction", "auto_pass", 0.5, "2026-12-10T12:00:00+00:00"]]


def test_step_items_deliver(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    page = step_items(ro, "deliver", limit=10, offset=0)
    assert page.columns == ["Preprint", "Status", "Sent", "Findings"]
    assert page.rows == [
        ["Title 2", "failed", None, 0],
        ["Title 1", "sent", "2026-12-10T12:00:00+00:00", 2],
    ]


def test_step_items_pages_and_reports_total(seed: Session, ro: Session) -> None:
    _seed_pipeline(seed)
    first = step_items(ro, "ingest", limit=2, offset=0)
    second = step_items(ro, "ingest", limit=2, offset=2)
    assert first.total == second.total == 3
    assert [r[0] for r in first.rows + second.rows] == ["Title 3", "Title 2", "Title 1"]


def test_step_items_unknown_step_raises(ro: Session) -> None:
    with pytest.raises(KeyError):
        step_items(ro, "nope", limit=10, offset=0)
