import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from forrt_notify.dashboard.api import create_app  # noqa: E402
from forrt_notify.models.db import (  # noqa: E402
    Base,
    Document,
    DocumentError,
    FindingRow,
    PipelineRun,
    make_engine,
    make_readonly_engine,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
GUARD = {"X-Forrt-Notify": "1"}


class FakeProc:
    def __init__(self, code: int | None = None) -> None:
        self.code = code

    def poll(self) -> int | None:
        return self.code


def _launcher(launched: list[list[str]], proc: FakeProc | None = None) -> Any:
    def launch(args: list[str]) -> FakeProc:
        launched.append(args)
        return proc or FakeProc(0)

    return launch


def _client(
    path: Path,
    static_dir: Path | None = None,
    *,
    launcher: list[list[str]] | None = None,
    proc: FakeProc | None = None,
    actions: bool = True,
) -> TestClient:
    url = f"sqlite:///{path}"
    app = create_app(
        make_readonly_engine(url),
        database="test.db",
        static_dir=static_dir,
        clock=lambda: NOW,
        write_engine=make_engine(url) if actions else None,
        launcher=_launcher(launcher, proc) if launcher is not None and actions else None,
    )
    return TestClient(app)


def _doc(n: int, status: str) -> Document:
    return Document(
        source="osf",
        source_id=f"osf:{n}",
        work_family_id=f"fam{n}",
        work_type="preprint",
        provider="psyarxiv",
        doi=f"10.1/p{n}",
        title=f"Title {n}",
        landing_url="https://x",
        status=status,
        published_at=NOW - timedelta(days=n),
    )


def _lease(expires: datetime) -> PipelineRun:
    return PipelineRun(
        stage="lease",
        started_at=NOW - timedelta(minutes=5),
        meta_json={"holder": "me", "expires_at": expires.isoformat()},
    )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "t.db"
    Base.metadata.create_all(make_engine(f"sqlite:///{path}"))
    return path


@pytest.fixture
def seeded(db_path: Path) -> Path:
    with Session(make_engine(f"sqlite:///{db_path}")) as s:
        s.add_all(
            [
                _doc(1, "parsed"),
                _doc(2, "parsed"),
                _doc(3, "checked"),
                _doc(4, "notified"),
                _doc(5, "skipped"),
            ]
        )
        s.flush()
        s.add_all(
            [
                DocumentError(
                    document_id=1,
                    stage="enrich",
                    reason="ReadTimeout",
                    attempts=3,
                    last_at=NOW - timedelta(hours=2),
                ),
                DocumentError(
                    document_id=5, stage="parse", reason="no_file", attempts=1, last_at=NOW
                ),
                FindingRow(
                    document_id=3,
                    original_doi="10.1/cited",
                    evidence_doi="10.2/match",
                    check_module="flora",
                    category="replication",
                    confidence="medium",
                    gate_status="pending_review",
                    gated_at=NOW - timedelta(days=1),
                    expires_at=NOW + timedelta(days=5),
                    payload_json={"_stored": {"summary": "close", "match_distance": 0.3}},
                ),
            ]
        )
        s.commit()
    return db_path


def _set_lease(path: Path) -> None:
    with Session(make_engine(f"sqlite:///{path}")) as s:
        s.add(_lease(NOW + timedelta(hours=1)))
        s.commit()


def test_summary_shape(seeded: Path) -> None:
    _set_lease(seeded)
    body = _client(seeded, launcher=[]).get("/api/summary").json()
    assert set(body) == {
        "database",
        "documents",
        "problems",
        "problems_by_status",
        "progress",
        "review",
        "lease",
        "actions",
    }
    assert body["database"] == "test.db"
    assert body["documents"]["parsed"] == 2
    assert body["problems"] == {"enrich": 1, "parse": 1}
    assert body["problems_by_status"] == {"parsed": 1, "skipped": 1}
    assert set(body["progress"]) == {"enriched", "notified", "nothing_to_send", "completed"}
    assert body["review"] == {"pending": 1, "next_expiry": (NOW + timedelta(days=5)).isoformat()}
    assert body["lease"]["holder"] == "me"
    assert body["actions"] is True


def test_summary_reports_actions_off_without_write_engine(db_path: Path) -> None:
    body = _client(db_path, actions=False).get("/api/summary").json()
    assert body["actions"] is False
    assert body["lease"] is None
    assert body["review"] == {"pending": 0, "next_expiry": None}


def test_papers_row_shape_and_paging(seeded: Path) -> None:
    body = _client(seeded).get("/api/papers", params={"status": "parsed", "limit": 1}).json()
    assert body["total"] == 2
    [row] = body["rows"]
    assert row == {
        "source_id": "osf:1",
        "title": "Title 1",
        "doi": "10.1/p1",
        "provider": "psyarxiv",
        "published_at": (NOW - timedelta(days=1)).isoformat(),
        "status": "parsed",
        "references": 0,
        "findings": 0,
        "retry_stage": "enrich",
        "error": {
            "stage": "enrich",
            "reason": "ReadTimeout",
            "attempts": 3,
            "last_at": (NOW - timedelta(hours=2)).isoformat(),
            "kind": "failed",
        },
    }
    second = _client(seeded).get("/api/papers", params={"status": "parsed", "offset": 1}).json()
    assert [r["source_id"] for r in second["rows"]] == ["osf:2"]
    assert second["rows"][0]["error"] is None


def test_papers_unknown_status_is_empty(seeded: Path) -> None:
    body = _client(seeded).get("/api/papers", params={"status": "nope"}).json()
    assert body == {"total": 0, "rows": []}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {}])
def test_papers_bounds(db_path: Path, params: dict[str, int]) -> None:
    query = {"status": "parsed", **params} if params else {}
    assert _client(db_path).get("/api/papers", params=query).status_code == 422


def test_problems_newest_first_and_filter(seeded: Path) -> None:
    client = _client(seeded)
    body = client.get("/api/problems").json()
    assert body["total"] == 2
    assert [r["source_id"] for r in body["rows"]] == ["osf:5", "osf:1"]
    enrich = client.get("/api/problems", params={"stage": "enrich"}).json()
    assert [r["source_id"] for r in enrich["rows"]] == ["osf:1"]
    assert client.get("/api/problems", params={"limit": 101}).status_code == 422


def test_review_items(seeded: Path) -> None:
    [item] = _client(seeded).get("/api/review").json()["items"]
    assert item == {
        "finding_id": 1,
        "preprint_title": "Title 3",
        "preprint_doi": "10.1/p3",
        "check_module": "flora",
        "category": "replication",
        "reference_text": None,
        "cited_doi": "10.1/cited",
        "matched_doi": "10.2/match",
        "distance": 0.3,
        "evidence": "close",
        "created_at": (NOW - timedelta(days=1)).isoformat(),
        "expires_at": (NOW + timedelta(days=5)).isoformat(),
    }


def test_review_hides_expired(seeded: Path) -> None:
    with Session(make_engine(f"sqlite:///{seeded}")) as s:
        s.get(FindingRow, 1).expires_at = NOW - timedelta(minutes=1)
        s.commit()
    assert _client(seeded).get("/api/review").json() == {"items": []}


@pytest.mark.parametrize("path", ["runs", "activity", "documents", "steps/parse"])
def test_removed_endpoints_are_gone(db_path: Path, path: str) -> None:
    assert _client(db_path).get(f"/api/{path}").status_code in (404, 405)


def test_get_does_not_write(seeded: Path) -> None:
    client = _client(seeded)
    before = hashlib.sha256(seeded.read_bytes()).hexdigest()
    for url in ("/api/summary", "/api/papers?status=parsed", "/api/problems", "/api/review"):
        assert client.get(url).status_code == 200
    assert hashlib.sha256(seeded.read_bytes()).hexdigest() == before


def test_retry_paper_launches_cli(seeded: Path) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:1/retry", headers=GUARD)
    assert response.status_code == 202
    assert response.json() == {"stage": "enrich"}
    assert launched == [["retry", "--paper=osf:1"]]


def test_retry_paper_skipped_goes_back_to_parse(seeded: Path) -> None:
    response = _client(seeded, launcher=[]).post("/api/papers/osf:5/retry", headers=GUARD)
    assert response.json() == {"stage": "parse"}


def test_retry_paper_unknown_is_404(seeded: Path) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:99/retry", headers=GUARD)
    assert response.status_code == 404
    assert launched == []


def test_retry_paper_not_retryable_is_422(seeded: Path) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:4/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []


def test_retry_paper_while_run_active_is_409(seeded: Path) -> None:
    _set_lease(seeded)
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:1/retry", headers=GUARD)
    assert response.status_code == 409
    assert response.json() == {"detail": "A pipeline run is in progress"}
    assert launched == []


def test_retry_stage_launches_cli_with_count(seeded: Path) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 202
    assert response.json() == {"count": 1}
    assert launched == [["retry", "--stage", "enrich"]]


def test_retry_stage_unknown_or_deliver_is_404(seeded: Path) -> None:
    client = _client(seeded, launcher=[])
    assert client.post("/api/problems/deliver/retry", headers=GUARD).status_code == 404
    assert client.post("/api/problems/nope/retry", headers=GUARD).status_code == 404


def test_retry_stage_without_problems_is_422(seeded: Path) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/check/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []


def test_retry_stage_while_run_active_is_409(seeded: Path) -> None:
    _set_lease(seeded)
    response = _client(seeded, launcher=[]).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 409


def test_approve_and_reject_record_decision(seeded: Path) -> None:
    client = _client(seeded, launcher=[])
    response = client.post("/api/review/1/approve", headers=GUARD, json={"note": "fine"})
    assert response.status_code == 200
    assert response.json() == {"status": "approved"}
    with Session(make_engine(f"sqlite:///{seeded}")) as s:
        row = s.get(FindingRow, 1)
        assert (row.gate_status, row.review_note, row.reviewed_at) == ("approved", "fine", NOW)
        row.gate_status = "pending_review"
        s.commit()
    response = client.post("/api/review/1/reject", headers=GUARD)
    assert response.json() == {"status": "rejected"}


def test_review_decision_conflicts_and_unknown(seeded: Path) -> None:
    client = _client(seeded, launcher=[])
    assert client.post("/api/review/99/approve", headers=GUARD).status_code == 404
    assert client.post("/api/review/1/approve", headers=GUARD).status_code == 200
    again = client.post("/api/review/1/reject", headers=GUARD)
    assert again.status_code == 409
    assert "not pending_review" in again.json()["detail"]


def test_review_decision_on_expired_is_409(seeded: Path) -> None:
    with Session(make_engine(f"sqlite:///{seeded}")) as s:
        s.get(FindingRow, 1).expires_at = NOW - timedelta(minutes=1)
        s.commit()
    response = _client(seeded, launcher=[]).post("/api/review/1/approve", headers=GUARD)
    assert response.status_code == 409


def test_review_note_over_500_chars_is_422(seeded: Path) -> None:
    response = _client(seeded, launcher=[]).post(
        "/api/review/1/approve", headers=GUARD, json={"note": "x" * 501}
    )
    assert response.status_code == 422


WRITES = [
    "/api/papers/osf:1/retry",
    "/api/problems/enrich/retry",
    "/api/review/1/approve",
    "/api/review/1/reject",
]


@pytest.mark.parametrize("url", WRITES)
def test_writes_need_guard_header(seeded: Path, url: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post(url)
    assert response.status_code == 403
    assert launched == []


@pytest.mark.parametrize("url", WRITES)
def test_writes_reject_cross_origin(seeded: Path, url: str) -> None:
    client = _client(seeded, launcher=[])
    evil = client.post(url, headers={**GUARD, "Origin": "http://evil.example"})
    assert evil.status_code == 403
    same = client.post(url, headers={**GUARD, "Origin": "http://testserver"})
    assert same.status_code != 403


@pytest.mark.parametrize("url", WRITES)
def test_writes_disabled_in_read_only_mode(seeded: Path, url: str) -> None:
    response = _client(seeded, actions=False).post(url, headers=GUARD)
    assert response.status_code == 403
    assert response.json() == {"detail": "Actions are disabled"}


def test_writes_disabled_when_only_one_of_engine_and_launcher(seeded: Path) -> None:
    url = f"sqlite:///{seeded}"
    app = create_app(
        make_readonly_engine(url), database="t", write_engine=make_engine(url), clock=lambda: NOW
    )
    client = TestClient(app)
    assert client.get("/api/summary").json()["actions"] is False
    assert client.post(WRITES[2], headers=GUARD).status_code == 403


def test_static_served_when_built(db_path: Path, tmp_path: Path) -> None:
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<h1>hi</h1>")
    response = _client(db_path, static).get("/")
    assert response.status_code == 200
    assert "<h1>hi</h1>" in response.text


def test_allowed_hosts_rejects_other_host(db_path: Path) -> None:
    app = create_app(
        make_readonly_engine(f"sqlite:///{db_path}"),
        database="test.db",
        clock=lambda: NOW,
        allowed_hosts=["testserver", "localhost"],
    )
    client = TestClient(app)
    assert client.get("/api/summary").status_code == 200
    assert client.get("/api/summary", headers={"Host": "evil.example"}).status_code == 400


def test_database_error_is_503(db_path: Path) -> None:
    with make_engine(f"sqlite:///{db_path}").begin() as conn:
        conn.execute(sa.text("DROP TABLE documents"))
    response = _client(db_path).get("/api/summary")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_a_skip_reason_is_kind_skipped(seeded: Path) -> None:
    body = _client(seeded).get("/api/problems", params={"stage": "parse"}).json()
    assert body["rows"][0]["error"]["kind"] == "skipped"


def test_a_parked_delivery_is_kind_parked(db_path: Path) -> None:
    with Session(make_engine(f"sqlite:///{db_path}")) as s:
        s.add(_doc(1, "delivery_failed"))
        s.flush()
        s.add(
            DocumentError(document_id=1, stage="deliver", reason="parked", attempts=3, last_at=NOW)
        )
        s.commit()
    body = _client(db_path).get("/api/problems").json()
    assert body["rows"][0]["error"]["kind"] == "parked"


def test_second_retry_while_the_first_still_runs_is_409(seeded: Path) -> None:
    launched: list[list[str]] = []
    client = _client(seeded, launcher=launched, proc=FakeProc(None))
    assert client.post("/api/papers/osf:1/retry", headers=GUARD).status_code == 202
    for url in ("/api/papers/osf:2/retry", "/api/problems/enrich/retry"):
        response = client.post(url, headers=GUARD)
        assert response.status_code == 409
        assert response.json() == {"detail": "A retry is already running"}
    assert len(launched) == 1


def test_retry_is_allowed_again_once_the_child_exited(seeded: Path) -> None:
    launched: list[list[str]] = []
    client = _client(seeded, launcher=launched, proc=FakeProc(3))
    assert client.post("/api/papers/osf:1/retry", headers=GUARD).status_code == 202
    assert client.post("/api/papers/osf:2/retry", headers=GUARD).status_code == 202
    assert len(launched) == 2


def test_stage_count_matches_only_retryable_papers(seeded: Path) -> None:
    with Session(make_engine(f"sqlite:///{seeded}")) as s:
        s.get(Document, 1).status = "notified"
        s.commit()
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []
