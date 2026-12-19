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
    RunActivity,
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
    url: str,
    static_dir: Path | None = None,
    *,
    launcher: list[list[str]] | None = None,
    proc: FakeProc | None = None,
    actions: bool = True,
) -> TestClient:
    app = create_app(
        make_readonly_engine(url),
        database="test.db",
        static_dir=static_dir,
        clock=lambda: NOW,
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
def db_path(engine: sa.Engine, database_url: str) -> str:
    return database_url


@pytest.fixture
def seeded(db_path: str) -> str:
    with Session(make_engine(db_path)) as s:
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
                    gate_status="auto_pass",
                    gated_at=NOW - timedelta(days=1),
                    payload_json={"_stored": {"summary": "close", "match_distance": 0.3}},
                ),
            ]
        )
        s.commit()
    return db_path


def _set_lease(path: str) -> None:
    with Session(make_engine(path)) as s:
        s.add(_lease(NOW + timedelta(hours=1)))
        s.commit()


def test_summary_shape(seeded: str) -> None:
    _set_lease(seeded)
    body = _client(seeded, launcher=[]).get("/api/summary").json()
    assert set(body) == {
        "database",
        "documents",
        "problems",
        "problems_by_status",
        "progress",
        "lease",
        "running",
        "last_runs",
        "actions",
    }
    assert body["database"] == "test.db"
    assert body["documents"]["parsed"] == 2
    assert body["problems"] == {"enrich": 1, "parse": 1}
    assert body["problems_by_status"] == {"parsed": 1, "skipped": 1}
    assert set(body["progress"]) == {"enriched", "notified", "nothing_to_send", "completed"}
    assert body["lease"]["holder"] == "me"
    assert body["actions"] is True


def test_summary_reports_actions_off_without_launcher(db_path: str) -> None:
    body = _client(db_path, actions=False).get("/api/summary").json()
    assert body["actions"] is False
    assert body["lease"] is None


def test_papers_row_shape_and_paging(seeded: str) -> None:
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
            "message": None,
            "title": "The server took too long to answer.",
            "hint": "Usually temporary; retry later.",
        },
    }
    second = _client(seeded).get("/api/papers", params={"status": "parsed", "offset": 1}).json()
    assert [r["source_id"] for r in second["rows"]] == ["osf:2"]
    assert second["rows"][0]["error"] is None


def test_papers_unknown_status_is_empty(seeded: str) -> None:
    body = _client(seeded).get("/api/papers", params={"status": "nope"}).json()
    assert body == {"total": 0, "rows": []}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}, {}])
def test_papers_bounds(db_path: str, params: dict[str, int]) -> None:
    query = {"status": "parsed", **params} if params else {}
    assert _client(db_path).get("/api/papers", params=query).status_code == 422


def test_problems_newest_first_and_filter(seeded: str) -> None:
    client = _client(seeded)
    body = client.get("/api/problems").json()
    assert body["total"] == 2
    assert [r["source_id"] for r in body["rows"]] == ["osf:5", "osf:1"]
    enrich = client.get("/api/problems", params={"stage": "enrich"}).json()
    assert [r["source_id"] for r in enrich["rows"]] == ["osf:1"]
    assert client.get("/api/problems", params={"limit": 101}).status_code == 422


@pytest.mark.parametrize("path", ["runs", "activity", "documents", "steps/parse", "review"])
def test_removed_endpoints_are_gone(db_path: str, path: str) -> None:
    assert _client(db_path).get(f"/api/{path}").status_code in (404, 405)


def _snapshot(url: str) -> list[str]:
    engine = make_engine(url)
    with engine.connect() as conn:
        rows = [
            sorted(repr(r) for r in conn.execute(sa.select(t))) for t in Base.metadata.sorted_tables
        ]
    engine.dispose()
    return [repr(r) for r in rows]


def test_get_does_not_write(seeded: str) -> None:
    client = _client(seeded)
    before = _snapshot(seeded)
    for url in ("/api/summary", "/api/papers?status=parsed", "/api/problems"):
        assert client.get(url).status_code == 200
    assert _snapshot(seeded) == before


def test_retry_paper_launches_cli(seeded: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:1/retry", headers=GUARD)
    assert response.status_code == 202
    assert response.json() == {"stage": "enrich"}
    assert launched == [["retry", "--paper=osf:1"]]


def test_retry_paper_accepts_ids_with_a_slash(db_path: str) -> None:
    with Session(make_engine(db_path)) as s:
        doc = _doc(1, "parsed")
        doc.source_id = "20.500.12034/18.2"
        s.add(doc)
        s.commit()
    launched: list[list[str]] = []
    url = "/api/papers/20.500.12034%2F18.2/retry"
    assert _client(db_path, launcher=launched).post(url, headers=GUARD).status_code == 202
    assert launched == [["retry", "--paper=20.500.12034/18.2"]]


def test_retry_paper_skipped_goes_back_to_parse(seeded: str) -> None:
    response = _client(seeded, launcher=[]).post("/api/papers/osf:5/retry", headers=GUARD)
    assert response.json() == {"stage": "parse"}


def test_retry_paper_unknown_is_404(seeded: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:99/retry", headers=GUARD)
    assert response.status_code == 404
    assert launched == []


def test_retry_paper_not_retryable_is_422(seeded: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:4/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []


def test_retry_paper_while_run_active_is_409(seeded: str) -> None:
    _set_lease(seeded)
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/papers/osf:1/retry", headers=GUARD)
    assert response.status_code == 409
    assert response.json() == {"detail": "A pipeline run is in progress"}
    assert launched == []


def test_retry_stage_launches_cli_with_count(seeded: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 202
    assert response.json() == {"count": 1}
    assert launched == [["retry", "--stage", "enrich"]]


def test_retry_stage_unknown_or_deliver_is_404(seeded: str) -> None:
    client = _client(seeded, launcher=[])
    assert client.post("/api/problems/deliver/retry", headers=GUARD).status_code == 404
    assert client.post("/api/problems/nope/retry", headers=GUARD).status_code == 404


def test_retry_stage_without_problems_is_422(seeded: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/check/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []


def test_retry_stage_while_run_active_is_409(seeded: str) -> None:
    _set_lease(seeded)
    response = _client(seeded, launcher=[]).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 409


WRITES = [
    "/api/papers/osf:1/retry",
    "/api/problems/enrich/retry",
]


@pytest.mark.parametrize("url", WRITES)
def test_writes_need_guard_header(seeded: str, url: str) -> None:
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post(url)
    assert response.status_code == 403
    assert launched == []


@pytest.mark.parametrize("url", WRITES)
def test_writes_reject_cross_origin(seeded: str, url: str) -> None:
    client = _client(seeded, launcher=[])
    evil = client.post(url, headers={**GUARD, "Origin": "http://evil.example"})
    assert evil.status_code == 403
    same = client.post(url, headers={**GUARD, "Origin": "http://testserver"})
    assert same.status_code != 403


@pytest.mark.parametrize("url", WRITES)
def test_writes_disabled_in_read_only_mode(seeded: str, url: str) -> None:
    response = _client(seeded, actions=False).post(url, headers=GUARD)
    assert response.status_code == 403
    assert response.json() == {"detail": "Actions are disabled"}


def test_static_served_when_built(db_path: str, tmp_path: Path) -> None:
    static = tmp_path / "static"
    static.mkdir()
    (static / "index.html").write_text("<h1>hi</h1>")
    response = _client(db_path, static).get("/")
    assert response.status_code == 200
    assert "<h1>hi</h1>" in response.text


def test_allowed_hosts_rejects_other_host(db_path: str) -> None:
    app = create_app(
        make_readonly_engine(db_path),
        database="test.db",
        clock=lambda: NOW,
        allowed_hosts=["testserver", "localhost"],
    )
    client = TestClient(app)
    assert client.get("/api/summary").status_code == 200
    assert client.get("/api/summary", headers={"Host": "evil.example"}).status_code == 400


def test_database_error_is_503(db_path: str) -> None:
    with make_engine(db_path).begin() as conn:
        cascade = " CASCADE" if conn.dialect.name == "postgresql" else ""
        conn.execute(sa.text(f"DROP TABLE documents{cascade}"))
    response = _client(db_path).get("/api/summary")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_a_skip_reason_is_kind_skipped(seeded: str) -> None:
    body = _client(seeded).get("/api/problems", params={"stage": "parse"}).json()
    assert body["rows"][0]["error"]["kind"] == "skipped"


def test_second_retry_while_the_first_still_runs_is_409(seeded: str) -> None:
    launched: list[list[str]] = []
    client = _client(seeded, launcher=launched, proc=FakeProc(None))
    assert client.post("/api/papers/osf:1/retry", headers=GUARD).status_code == 202
    for url in ("/api/papers/osf:2/retry", "/api/problems/enrich/retry"):
        response = client.post(url, headers=GUARD)
        assert response.status_code == 409
        assert response.json() == {"detail": "A retry is already running"}
    assert len(launched) == 1


def test_retry_is_allowed_again_once_the_child_exited(seeded: str) -> None:
    launched: list[list[str]] = []
    client = _client(seeded, launcher=launched, proc=FakeProc(3))
    assert client.post("/api/papers/osf:1/retry", headers=GUARD).status_code == 202
    assert client.post("/api/papers/osf:2/retry", headers=GUARD).status_code == 202
    assert len(launched) == 2


def test_stage_count_matches_only_retryable_papers(seeded: str) -> None:
    with Session(make_engine(seeded)) as s:
        s.get(Document, 1).status = "notified"
        s.commit()
    launched: list[list[str]] = []
    response = _client(seeded, launcher=launched).post("/api/problems/enrich/retry", headers=GUARD)
    assert response.status_code == 422
    assert launched == []


def _add_running(path: str, *, activity: bool) -> None:
    with Session(make_engine(path)) as s:
        run = PipelineRun(stage="enrich", started_at=NOW - timedelta(minutes=2), meta_json={})
        s.add(run)
        s.flush()
        if activity:
            s.add(
                RunActivity(
                    run_pk=run.id,
                    document_id=1,
                    step="looking_up",
                    detail="Reference 2 of 9: x",
                    position=3,
                    total=7,
                    updated_at=NOW - timedelta(seconds=4),
                )
            )
        s.commit()


def test_summary_running_shape_with_lease(seeded: str) -> None:
    _set_lease(seeded)
    _add_running(seeded, activity=True)
    running = _client(seeded).get("/api/summary").json()["running"]
    assert running == {
        "stage": "enrich",
        "started_at": (NOW - timedelta(minutes=2)).isoformat(),
        "step": "looking_up",
        "detail": "Reference 2 of 9: x",
        "position": 3,
        "total": 7,
        "updated_at": (NOW - timedelta(seconds=4)).isoformat(),
        "paper": {"source_id": "osf:1", "title": "Title 1", "doi": "10.1/p1"},
    }


def test_summary_running_is_null_without_lease(seeded: str) -> None:
    _add_running(seeded, activity=True)
    assert _client(seeded).get("/api/summary").json()["running"] is None


def test_summary_running_has_null_step_before_first_report(seeded: str) -> None:
    _set_lease(seeded)
    _add_running(seeded, activity=False)
    running = _client(seeded).get("/api/summary").json()["running"]
    assert running["stage"] == "enrich"
    assert {running[k] for k in ("step", "detail", "position", "total", "updated_at", "paper")} == {
        None
    }


def test_error_message_is_redacted_on_read(db_path: str) -> None:
    with Session(make_engine(db_path)) as s:
        s.add(_doc(1, "parsed"))
        s.flush()
        s.add(
            DocumentError(
                document_id=1,
                stage="enrich",
                reason="TransientHTTPError",
                attempts=1,
                last_at=NOW,
                message="https://api.openalex.org/works?api_key=SECRET asked to retry after 3600s",
            )
        )
        s.commit()
    error = _client(db_path).get("/api/problems").json()["rows"][0]["error"]
    assert "SECRET" not in error["message"]
    assert error["title"] == "Rate limit reached."
    assert error["hint"].startswith("The service allows only so many requests")


def test_too_large_uses_the_configured_limit(db_path: str) -> None:
    with Session(make_engine(db_path)) as s:
        s.add(_doc(1, "skipped"))
        s.flush()
        s.add(
            DocumentError(document_id=1, stage="parse", reason="too_large", attempts=1, last_at=NOW)
        )
        s.commit()
    url = db_path
    app = create_app(make_readonly_engine(url), database="t", clock=lambda: NOW, max_file_mb=7)
    error = TestClient(app).get("/api/problems").json()["rows"][0]["error"]
    assert error["title"] == "The file is over the 7 MB limit."


def _finished_run(stage: str, minutes: int, items: int, errors: int, meta: dict[str, Any]) -> Any:
    return PipelineRun(
        stage=stage,
        started_at=NOW - timedelta(minutes=minutes + 1),
        finished_at=NOW - timedelta(minutes=minutes),
        items_processed=items,
        errors_count=errors,
        meta_json=meta,
    )


@pytest.mark.parametrize(("failed_run", "errors"), [("r2", 1), ("r1", 0)])
def test_last_ingest_shows_a_source_that_failed_in_the_same_run(
    db_path: str, failed_run: str, errors: int
) -> None:
    with Session(make_engine(db_path)) as s:
        s.add(_finished_run("ingest", 11, 0, 1, {"run_id": failed_run}))
        s.flush()
        s.add(_finished_run("ingest", 10, 4, 0, {"run_id": "r2"}))
        s.commit()
    [run] = _client(db_path).get("/api/summary").json()["last_runs"]
    assert run["errors_count"] == errors


def test_summary_last_runs_are_latest_per_stage_in_pipeline_order(db_path: str) -> None:
    with Session(make_engine(db_path)) as s:
        s.add_all(
            [
                _finished_run("enrich", 30, 9, 0, {"stopped_early": False}),
                _finished_run(
                    "enrich",
                    5,
                    0,
                    0,
                    {
                        "stopped_early": True,
                        "stop_reason": "lookup_unavailable",
                        "stop_detail": "api.openalex.org?api_key=SECRET asked to retry after 3600s",
                    },
                ),
                _finished_run("ingest", 10, 4, 0, {"stopped_early": False}),
                _finished_run("lease", 1, 0, 0, {}),
            ]
        )
        s.commit()
    runs = _client(db_path).get("/api/summary").json()["last_runs"]
    assert [r["stage"] for r in runs] == ["ingest", "enrich"]
    assert runs[0] == {
        "stage": "ingest",
        "finished_at": (NOW - timedelta(minutes=10)).isoformat(),
        "items_processed": 4,
        "errors_count": 0,
        "stopped_early": False,
        "stop_reason": None,
        "title": None,
        "hint": None,
        "detail": None,
    }
    enrich = runs[1]
    assert enrich["stopped_early"] is True
    assert enrich["stop_reason"] == "lookup_unavailable"
    assert enrich["title"] == "Crossref/OpenAlex lookups failed."
    assert enrich["hint"].startswith("OpenAlex daily limit used up")
    assert "SECRET" not in enrich["detail"]


def test_unhandled_error_returns_generic_500_and_logs_traceback(db_path: str, capsys) -> None:
    from forrt_notify.logging import configure_logging

    configure_logging(json=True)
    app = create_app(make_readonly_engine(db_path), database="test.db")

    @app.get("/api/boom")
    def boom() -> None:
        raise RuntimeError("secret detail api_key=SECRET")

    response = TestClient(app, raise_server_exceptions=False).get("/api/boom")
    assert response.status_code == 500
    assert response.json() == {"detail": "Internal error"}
    err = capsys.readouterr().err
    assert "Traceback" in err and "boom" in err
    assert "SECRET" not in err
