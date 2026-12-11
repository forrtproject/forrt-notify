import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import sqlalchemy as sa

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from forrt_notify.dashboard.api import create_app  # noqa: E402
from forrt_notify.models.db import (  # noqa: E402
    Base,
    Document,
    FindingRow,
    Notification,
    PipelineRun,
    make_engine,
    make_readonly_engine,
)

NOW = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)


def _client(path: Path, static_dir: Path | None = None) -> TestClient:
    app = create_app(
        make_readonly_engine(f"sqlite:///{path}"),
        database="test.db",
        static_dir=static_dir,
        clock=lambda: NOW,
    )
    return TestClient(app)


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "t.db"
    Base.metadata.create_all(make_engine(f"sqlite:///{path}"))
    return path


@pytest.fixture
def seeded(db_path: Path) -> Path:
    with Session(make_engine(f"sqlite:///{db_path}")) as s:
        s.add(
            Document(
                source="osf",
                source_id="osf:1",
                work_family_id="fam1",
                work_type="preprint",
                provider="psyarxiv",
                title="Title 1",
                landing_url="https://x",
                status="checked",
                published_at=NOW,
            )
        )
        s.flush()
        s.add(
            FindingRow(
                document_id=1,
                original_doi="10.1/x",
                check_module="flora",
                category="c",
                confidence="high",
                gate_status="pending_review",
                expires_at=NOW + timedelta(days=1),
            )
        )
        s.add(Notification(document_id=1, recipient_policy="p", status="sent"))
        s.add(
            PipelineRun(
                stage="lease",
                started_at=NOW - timedelta(minutes=5),
                meta_json={
                    "holder": "me",
                    "expires_at": (NOW + timedelta(hours=1)).isoformat(),
                },
            )
        )
        s.add(PipelineRun(stage="ingest", source="osf", started_at=NOW, meta_json={}))
        s.commit()
    return db_path


def test_summary_shape_and_counts(seeded: Path) -> None:
    body = _client(seeded).get("/api/summary").json()
    assert body["database"] == "test.db"
    assert body["generated_at"] == NOW.isoformat()
    assert body["documents"]["checked"] == 1
    assert body["findings"] == [
        {"check_module": "flora", "gate_status": "pending_review", "count": 1}
    ]
    assert body["review"] == {"pending": 1, "next_expiry": (NOW + timedelta(days=1)).isoformat()}
    assert body["notifications"] == {"sent": 1}
    assert body["lease"]["holder"] == "me"

    runs = _client(seeded).get("/api/runs").json()["runs"]
    assert [r["stage"] for r in runs] == ["ingest"]
    docs = _client(seeded).get("/api/documents", params={"status": "checked"}).json()
    assert [d["source_id"] for d in docs["documents"]] == ["osf:1"]


def test_summary_on_empty_database(db_path: Path) -> None:
    body = _client(db_path).get("/api/summary").json()
    assert set(body["documents"].values()) == {0}
    assert body["findings"] == []
    assert body["review"] == {"pending": 0, "next_expiry": None}
    assert body["lease"] is None


@pytest.mark.parametrize("limit", [0, 201])
def test_runs_limit_bounds(db_path: Path, limit: int) -> None:
    assert _client(db_path).get("/api/runs", params={"limit": limit}).status_code == 422


def test_documents_requires_status(db_path: Path) -> None:
    assert _client(db_path).get("/api/documents").status_code == 422


def test_api_is_read_only(seeded: Path) -> None:
    client = _client(seeded)
    for url in ("/api/summary", "/api/runs", "/api/documents?status=checked"):
        assert client.post(url).status_code == 405
    before = hashlib.sha256(seeded.read_bytes()).hexdigest()
    for _ in range(5):
        for url in ("/api/summary", "/api/runs", "/api/documents?status=checked"):
            assert client.get(url).status_code == 200
    assert hashlib.sha256(seeded.read_bytes()).hexdigest() == before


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
    assert client.get("/api/runs").status_code == 200
    assert client.get("/api/runs", headers={"Host": "evil.example"}).status_code == 400


def test_database_error_is_503(db_path: Path) -> None:
    with make_engine(f"sqlite:///{db_path}").begin() as conn:
        conn.execute(sa.text("DROP TABLE documents"))
    response = _client(db_path).get("/api/summary")
    assert response.status_code == 503
    assert response.json() == {"detail": "Database unavailable"}


def test_activity_shape(seeded: Path) -> None:
    body = _client(seeded).get("/api/activity?days=2").json()
    assert [d["date"] for d in body["days"]] == ["2026-12-08", "2026-12-09", "2026-12-10"]
    assert all(isinstance(d["statuses"], dict) for d in body["days"])
    assert body["providers"] == {"psyarxiv": 1}


@pytest.mark.parametrize("days", [0, 366])
def test_activity_days_bounds(db_path: Path, days: int) -> None:
    assert _client(db_path).get(f"/api/activity?days={days}").status_code == 422


def test_runs_filter_by_stage(seeded: Path) -> None:
    client = _client(seeded)
    stages = [
        r["stage"] for r in client.get("/api/runs", params={"stage": "ingest"}).json()["runs"]
    ]
    assert stages == ["ingest"]
    assert client.get("/api/runs", params={"stage": "parse"}).json() == {"runs": []}
    assert client.get("/api/runs", params={"stage": "bogus"}).status_code == 422


def test_step_items_shape_and_paging(seeded: Path) -> None:
    client = _client(seeded)
    body = client.get("/api/steps/ingest", params={"limit": 1}).json()
    assert body["step"] == "ingest"
    assert body["total"] == 1
    assert body["columns"] == ["Title", "Server", "Published", "Status"]
    assert body["rows"][0][0] == "Title 1"
    assert client.get("/api/steps/ingest", params={"offset": 1}).json()["rows"] == []


def test_step_items_unknown_step_is_404(db_path: Path) -> None:
    response = _client(db_path).get("/api/steps/nope")
    assert response.status_code == 404
    assert response.json() == {"detail": "Unknown step"}


@pytest.mark.parametrize("params", [{"limit": 0}, {"limit": 101}, {"offset": -1}])
def test_step_items_bounds(db_path: Path, params: dict[str, int]) -> None:
    assert _client(db_path).get("/api/steps/parse", params=params).status_code == 422
