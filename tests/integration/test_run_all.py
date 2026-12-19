import json
import shutil
from pathlib import Path

import httpx
import pytest
import respx
from pdf_factory import make_pdf
from sqlalchemy import func, select
from typer.testing import CliRunner

from forrt_notify.cli import app
from forrt_notify.models.db import (
    Document,
    FindingRow,
    Notification,
    PipelineRun,
    make_engine,
    make_session_factory,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = REPO_ROOT / "tests" / "fixtures"
TEI = (FIXTURES / "check_one" / "flora_and_retraction.tei.xml").read_text(encoding="utf-8")
API = "https://api.osf.io/v2"
GROBID = "http://localhost:8070/api/processReferences"


def load_osf(name: str):
    return json.loads((FIXTURES / "osf" / name).read_text())


@pytest.fixture
def env(migrated_url, tmp_path, monkeypatch):
    flora = tmp_path / "flora.csv"
    shutil.copy(FIXTURES / "flora" / "flora_filtered_slice.csv", flora)
    retractions = tmp_path / "rw.csv"
    shutil.copy(FIXTURES / "retractions" / "retraction_watch_slice.csv", retractions)
    for key, value in {
        "FORRT_NOTIFY_ENV_FILE": str(tmp_path / "missing.env"),
        "FLORA__CSV_PATH": str(flora),
        "FLORA__USE_API": "false",
        "INGEST__SOURCES": '["osf_preprints"]',
        "RETRACTIONS__CSV_PATH": str(retractions),
        "PARSING__CACHE_DIR": str(tmp_path / "tei"),
        "PARSING__MIN_PDF_PAGES": "2",
        "PARSING__MIN_PDF_WORDS": "20",
        "PARSING__REQUEST_DELAY_SECONDS": "0",
        "OSF__REQUEST_DELAY_SECONDS": "0",
        "ENRICHMENT__REQUEST_DELAY_SECONDS": "0",
        "DELIVERY__OUTBOX_DIR": str(tmp_path / "outbox"),
    }.items():
        monkeypatch.setenv(key, value)
    monkeypatch.chdir(REPO_ROOT)
    return make_session_factory(make_engine(migrated_url))


KIDD_APA = (
    "Kidd, D. C., & Castano, E. (2013). Reading Literary Fiction Improves Theory of Mind. "
    "Science, 342(6156), 377–380."
)
RETRACTED_APA = "Author, A. (2015). RETRACTED: A paper that was later retracted. Journal, 1, 1–2."


def mock_world(router):
    page = load_osf("preprints_page1.json")
    page["data"] = page["data"][:1]
    page["links"]["next"] = None
    router.get(f"{API}/preprints/").mock(return_value=httpx.Response(200, json=page))
    router.get(f"{API}/files/filea0000000000000000001/").mock(
        return_value=httpx.Response(200, json=load_osf("file_filea0000000000000000001.json"))
    )
    router.get("https://osf.io/download/filea0000000000000000001/").mock(
        return_value=httpx.Response(
            200,
            content=make_pdf(pages=3, words_per_page=50),
            headers={"content-type": "application/pdf"},
        )
    )
    router.post(GROBID).mock(return_value=httpx.Response(200, text=TEI))
    router.get("https://api.crossref.org/works/10.9999/ret.a/transform").mock(
        return_value=httpx.Response(200, text=RETRACTED_APA)
    )
    router.get(url__regex=r"https://api\.crossref\.org/works/.*/transform").mock(
        return_value=httpx.Response(200, text=KIDD_APA)
    )
    router.get(url__regex=r"https://api\.crossref\.org/works.*").mock(
        return_value=httpx.Response(200, json={"message": {"items": []}})
    )
    router.get(url__regex=r"https://api\.openalex\.org/.*").mock(
        return_value=httpx.Response(200, json={"results": []})
    )


def run_all_cli(*args: str):
    with respx.mock(assert_all_called=False) as router:
        mock_world(router)
        return CliRunner().invoke(app, ["run-all", *args])


def count(sf, model) -> int:
    with sf() as s:
        return s.scalar(select(func.count()).select_from(model))


def test_run_all_end_to_end_dry_run(env):
    result = run_all_cli("--limit", "10")
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["errors"] == 0
    assert payload["stages"]["ingest"]["created"] == 1
    with env() as s:
        assert [d.status for d in s.scalars(select(Document))] == ["notified"]
        findings = list(s.scalars(select(FindingRow)))
        assert {f.gate_status for f in findings} == {"auto_pass"}
        assert len({f.reference_id for f in findings}) == 2
        notifications = list(s.scalars(select(Notification)))
    assert [n.status for n in notifications] == ["dry_run"]
    assert "sent" not in {n.status for n in notifications}


def test_run_all_is_idempotent(env):
    first = run_all_cli("--limit", "10")
    assert first.exit_code == 0, first.output
    before = (count(env, Notification), count(env, FindingRow))
    result = run_all_cli("--limit", "10")
    assert result.exit_code == 0, result.output
    stages = json.loads(result.stdout)["stages"]
    assert stages["ingest"]["created"] == 0
    for name in ("parse", "enrich", "check", "gate", "deliver"):
        assert not any(v for k, v in stages[name].items() if k not in ("errors", "run_id")), stages[
            name
        ]
    assert (count(env, Notification), count(env, FindingRow)) == before


def test_run_all_refuses_live_sink(env, monkeypatch):
    monkeypatch.setenv("DELIVERY__SINK", "smtp")
    result = run_all_cli("--limit", "10")
    assert result.exit_code == 1
    stages = json.loads(result.stdout)["stages"]
    assert stages["deliver"] == {"failed": "LiveSendingDisabled"}
    assert stages["gate"]["errors"] == 0
    assert count(env, Notification) == 0
    assert count(env, FindingRow) == 6


def test_run_all_timeout_exits_cleanly(env):
    result = run_all_cli("--max-seconds", "0.000001")
    assert result.exit_code == 0, result.output
    stages = json.loads(result.stdout)["stages"]
    assert stages["deliver"] == {"skipped": "budget"}
    assert stages["gate"] == {"skipped": "budget"}
    with env() as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(PipelineRun)
                .where(PipelineRun.stage == "lease", PipelineRun.finished_at.is_(None))
            )
            == 0
        )


def test_run_all_exits_3_when_busy(env):
    from datetime import timedelta

    from forrt_notify.pipeline.lease import pipeline_lease

    with pipeline_lease(env, holder="other", ttl=timedelta(hours=1)):
        result = run_all_cli()
    assert result.exit_code == 3
    assert "pipeline busy" in result.stderr
    assert count(env, Document) == 0


def test_run_all_unknown_source_exits_2(env):
    result = run_all_cli("--source", "nope")
    assert result.exit_code == 2
    assert "unknown source" in result.stderr
    assert count(env, Document) == 0


def test_run_all_keeps_going_when_one_source_is_down(env, monkeypatch):
    monkeypatch.setenv("INGEST__SOURCES", '["osf_preprints", "psycharchives"]')
    monkeypatch.setattr("time.sleep", lambda _: None)
    with respx.mock(assert_all_called=False) as router:
        mock_world(router)
        router.get("https://www.psycharchives.org/oai/request").mock(
            return_value=httpx.Response(503)
        )
        result = CliRunner().invoke(app, ["run-all", "--limit", "10"])
    assert result.exit_code == 1
    ingest = json.loads(result.stdout)["stages"]["ingest"]
    assert (ingest["created"], ingest["errors"]) == (1, 1)
    with env() as s:
        assert [d.status for d in s.scalars(select(Document))] == ["notified"]
