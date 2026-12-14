from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from forrt_notify.models.db import (
    Base,
    Document,
    DocumentError,
    FindingRow,
    PipelineRun,
    Reference,
    RunActivity,
    database_label,
    make_engine,
    make_readonly_engine,
)
from forrt_notify.models.queries import (
    LeaseInfo,
    PaperPage,
    active_lease,
    current_activity,
    document_counts,
    papers_page,
    problem_counts,
    problems_page,
    progress_counts,
    review_cards,
    review_queue,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


@pytest.fixture
def db_url(engine: sa.Engine, database_url: str) -> str:
    return database_url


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


@pytest.mark.sqlite_only
def test_readonly_engine_missing_file_raises_and_creates_nothing(tmp_path: Path) -> None:
    path = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        make_readonly_engine(f"sqlite:///{path}")
    assert not path.exists()


def test_readonly_engine_rejects_writes(db_url: str) -> None:
    engine = make_readonly_engine(db_url)
    with engine.connect() as conn, pytest.raises(DBAPIError):
        conn.execute(sa.text("INSERT INTO sync_state (source, cursor_json) VALUES ('a', '{}')"))


@pytest.mark.sqlite_only
def test_readonly_engine_rejects_memory() -> None:
    with pytest.raises(ValueError):
        make_readonly_engine("sqlite://")


@pytest.mark.sqlite_only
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


def _err(doc_id: int, stage: str, last_at: datetime, attempts: int = 1) -> DocumentError:
    return DocumentError(
        document_id=doc_id, stage=stage, reason="ReadTimeout", attempts=attempts, last_at=last_at
    )


def test_papers_page_filters_status_and_counts_references_and_findings(
    seed: Session, ro: Session
) -> None:
    seed.add_all([_doc(1, "checked"), _doc(2, "checked"), _doc(3, "parsed")])
    seed.flush()
    seed.add_all(
        [
            Reference(document_id=1, ref_index=0, raw_citation="a", doi="10.1/a"),
            Reference(document_id=1, ref_index=1, raw_citation="b"),
        ]
    )
    seed.flush()
    seed.add_all(
        [
            FindingRow(
                reference_id=1,
                check_module="flora",
                category="c",
                confidence="high",
            ),
            _finding("retraction", "ungated", 1),
            _err(1, "check", NOW, attempts=3),
        ]
    )
    seed.commit()
    page = papers_page(ro, status="checked", limit=10, offset=0, now=NOW)
    assert page.total == 2
    first, second = page.rows
    assert (first.source_id, first.references, first.findings) == ("osf:1", 2, 2)
    assert first.retry_stage == "gate"
    assert (first.error.stage, first.error.attempts) == ("check", 3)
    assert (second.references, second.findings, second.error) == (0, 0, None)


def test_papers_page_paginates_in_id_order_and_unknown_status_is_empty(
    seed: Session, ro: Session
) -> None:
    seed.add_all(_doc(n, "parsed") for n in range(1, 6))
    seed.commit()
    page = papers_page(ro, status="parsed", limit=2, offset=2, now=NOW)
    assert (page.total, [r.source_id for r in page.rows]) == (5, ["osf:3", "osf:4"])
    empty = papers_page(ro, status="nope", limit=10, offset=0, now=NOW)
    assert (empty.total, empty.rows) == (0, [])


def test_problems_page_newest_first_and_filtered(seed: Session, ro: Session) -> None:
    seed.add_all([_doc(1, "parsed"), _doc(2, "ingested"), _doc(3, "parsed")])
    seed.flush()
    seed.add_all(
        [
            _err(1, "enrich", NOW - timedelta(hours=2)),
            _err(2, "parse", NOW),
            _err(3, "enrich", NOW - timedelta(hours=1)),
        ]
    )
    seed.commit()
    everything = problems_page(ro, stage=None, limit=10, offset=0)
    assert [r.source_id for r in everything.rows] == ["osf:2", "osf:3", "osf:1"]
    enrich = problems_page(ro, stage="enrich", limit=10, offset=0)
    assert (enrich.total, [r.source_id for r in enrich.rows]) == (2, ["osf:3", "osf:1"])
    assert problem_counts(ro) == {"enrich": 2, "parse": 1}


def test_review_cards_only_pending_and_unexpired(seed: Session, ro: Session) -> None:
    doc = _doc(1, "gated")
    doc.doi = "10.31234/x"
    seed.add(doc)
    seed.flush()
    live = _finding("flora", "pending_review", 1, NOW + timedelta(days=2))
    live.gated_at = NOW - timedelta(days=1)
    live.evidence_doi = "10.9/m"
    live.payload_json = {"_stored": {"summary": "looks close", "match_distance": 0.4}}
    seed.add_all(
        [
            live,
            _finding("flora", "pending_review", 1, NOW - timedelta(hours=1)),
            _finding("flora", "approved", 1),
        ]
    )
    seed.commit()
    [card] = review_cards(ro, NOW)
    assert card.preprint_title == "Title 1"
    assert card.preprint_doi == "10.31234/x"
    assert (card.cited_doi, card.matched_doi) == ("10.1/x", "10.9/m")
    assert (card.distance, card.evidence) == (0.4, "looks close")
    assert card.created_at == NOW - timedelta(days=1)
    assert card.expires_at == NOW + timedelta(days=2)


def test_progress_counts_enriched_and_completed(seed: Session, ro: Session) -> None:
    statuses = ["parsed", "enriched", "checked", "gated", "gated", "gated", "gated", "notified"]
    docs = [_doc(n, status) for n, status in enumerate(statuses, 1)]
    seed.add_all([*docs, _doc(9, "delivery_failed"), _doc(10, "skipped")])
    seed.flush()
    _, _, _, no_findings, to_send, in_review, review_expired, _ = docs
    ref = Reference(document_id=to_send.id, ref_index=0, raw_citation="r")
    seed.add(ref)
    seed.flush()
    passed_via_reference = _finding("retractions", "auto_pass", to_send.id)
    passed_via_reference.document_id = None
    passed_via_reference.original_doi = None
    passed_via_reference.reference_id = ref.id
    seed.add_all(
        [
            passed_via_reference,
            _finding("flora", "rejected", no_findings.id),
            _finding("flora", "pending_review", in_review.id, NOW + timedelta(days=1)),
            _finding("flora", "pending_review", review_expired.id, NOW - timedelta(days=1)),
        ]
    )
    seed.commit()
    progress = progress_counts(ro, NOW)
    assert progress.enriched == 8
    assert progress.notified == 1
    assert progress.nothing_to_send == 2
    assert progress.completed == 3


def _seed_gated(seed: Session) -> None:
    statuses = ["gated", "gated", "gated", "gated", "notified", "parsed"]
    docs = [_doc(n, status) for n, status in enumerate(statuses, 1)]
    seed.add_all(docs)
    seed.flush()
    to_send, no_findings, in_review, review_expired, _, _ = docs
    ref = Reference(document_id=to_send.id, ref_index=0, raw_citation="r")
    seed.add(ref)
    seed.flush()
    via_reference = _finding("retractions", "auto_pass", to_send.id)
    via_reference.document_id = None
    via_reference.original_doi = None
    via_reference.reference_id = ref.id
    seed.add_all(
        [
            via_reference,
            _finding("flora", "rejected", no_findings.id),
            _finding("flora", "pending_review", in_review.id, NOW + timedelta(days=1)),
            _finding("flora", "pending_review", review_expired.id, NOW - timedelta(days=1)),
        ]
    )
    seed.commit()


def _sources(page: PaperPage) -> list[str]:
    return [r.source_id for r in page.rows]


def test_papers_page_ready_is_gated_and_still_waiting(seed: Session, ro: Session) -> None:
    _seed_gated(seed)
    page = papers_page(ro, status="ready", limit=10, offset=0, now=NOW)
    assert (page.total, _sources(page)) == (2, ["osf:1", "osf:3"])


def test_papers_page_done_is_notified_or_nothing_to_send(seed: Session, ro: Session) -> None:
    _seed_gated(seed)
    page = papers_page(ro, status="done", limit=10, offset=0, now=NOW)
    assert (page.total, _sources(page)) == (3, ["osf:2", "osf:4", "osf:5"])


def _lease_row() -> PipelineRun:
    return PipelineRun(
        stage="lease",
        started_at=NOW - timedelta(minutes=5),
        meta_json={"holder": "me", "expires_at": (NOW + timedelta(hours=1)).isoformat()},
    )


def _run(stage: str, minutes_ago: int, *, finished: bool = False) -> PipelineRun:
    return PipelineRun(
        stage=stage,
        started_at=NOW - timedelta(minutes=minutes_ago),
        finished_at=NOW if finished else None,
        meta_json={},
    )


def test_current_activity_none_without_lease(seed: Session, ro: Session) -> None:
    seed.add(_run("parse", 1))
    seed.commit()
    assert current_activity(ro, NOW) is None


def test_current_activity_between_stages_has_no_stage(seed: Session, ro: Session) -> None:
    seed.add_all([_lease_row(), _run("parse", 1, finished=True)])
    seed.commit()
    found = current_activity(ro, NOW)
    assert found is not None and found.stage is None


def test_current_activity_picks_latest_unfinished_non_lease_run(seed: Session, ro: Session) -> None:
    doc = _doc(1, "parsed")
    older, newer = _run("parse", 4), _run("check", 1)
    seed.add_all([_lease_row(), doc, older, newer])
    seed.flush()
    seed.add_all(
        [
            RunActivity(run_pk=older.id, step="extracting", updated_at=NOW),
            RunActivity(
                run_pk=newer.id,
                document_id=doc.id,
                step="checking",
                detail="flora",
                position=2,
                total=5,
                updated_at=NOW,
            ),
        ]
    )
    seed.commit()
    found = current_activity(ro, NOW)
    assert found is not None
    assert (found.stage, found.step, found.detail, found.position, found.total) == (
        "check",
        "checking",
        "flora",
        2,
        5,
    )
    assert found.paper is not None and found.paper.source_id == "osf:1"


def test_current_activity_before_first_report_has_null_step(seed: Session, ro: Session) -> None:
    seed.add_all([_lease_row(), _run("gate", 1)])
    seed.commit()
    found = current_activity(ro, NOW)
    assert found is not None and found.stage == "gate"
    assert (found.step, found.detail, found.updated_at, found.paper) == (None, None, None, None)


def test_current_activity_ignores_unfinished_runs_older_than_the_lease(
    seed: Session, ro: Session
) -> None:
    seed.add_all([_lease_row(), _run("enrich", 2 * 24 * 60)])
    seed.commit()
    found = current_activity(ro, NOW)
    assert found is not None
    assert found.stage is None
    assert found.started_at == NOW - timedelta(minutes=5)
    assert (found.step, found.paper) == (None, None)
