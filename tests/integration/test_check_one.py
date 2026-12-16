import json
import shutil
from pathlib import Path

import httpx
import pytest
import respx
from pdf_factory import make_pdf
from typer.testing import CliRunner

from forrt_notify.cli import app

FIXTURES = Path(__file__).parent.parent / "fixtures"
TEI = (FIXTURES / "check_one" / "flora_and_retraction.tei.xml").read_text(encoding="utf-8")
GROBID = "http://localhost:8070/api/processReferences"
KIDD = "10.1126/science.1239918"
RETRACTED = "10.9999/ret.a"


@pytest.fixture
def env(tmp_path, monkeypatch):
    flora = tmp_path / "flora.csv"
    shutil.copy(FIXTURES / "flora" / "flora_filtered_slice.csv", flora)
    retractions = tmp_path / "rw.csv"
    shutil.copy(FIXTURES / "retractions" / "retraction_watch_slice.csv", retractions)
    monkeypatch.setenv("FLORA__CSV_PATH", str(flora))
    monkeypatch.setenv("FLORA__USE_API", "false")
    monkeypatch.setenv("RETRACTIONS__CSV_PATH", str(retractions))
    monkeypatch.setenv("PARSING__MIN_PDF_PAGES", "2")
    monkeypatch.setenv("PARSING__MIN_PDF_WORDS", "20")


@pytest.fixture
def no_database(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("check-one must not touch the database")

    monkeypatch.setattr("forrt_notify.models.db.make_engine", boom)
    monkeypatch.setattr("forrt_notify.models.db.make_session_factory", boom)
    monkeypatch.setenv("DATABASE_URL", "sqlite:////nonexistent/dir/x.db")


def write_pdf(tmp_path: Path, *, pages: int = 3, words: int = 50) -> Path:
    path = tmp_path / "paper.pdf"
    path.write_bytes(make_pdf(pages=pages, words_per_page=words))
    return path


APA = {
    KIDD: "Kidd, D. C., & Castano, E. (2013). Reading Literary Fiction Improves Theory of Mind. "
    "Science, 342(6156), 377–380.",
    RETRACTED: "Milgram, S. (1963). Behavioral Study of obedience. Journal, 67(4), 371–378.",
}


def mock_citations() -> None:
    for doi, citation in APA.items():
        respx.get(f"https://api.crossref.org/works/{doi}/transform").mock(
            return_value=httpx.Response(200, text=citation)
        )


@respx.mock
def test_check_one_pdf_finds_flora_and_retraction(env, no_database, tmp_path):
    respx.post(GROBID).mock(return_value=httpx.Response(200, text=TEI))
    mock_citations()
    pdf = write_pdf(tmp_path)
    result = CliRunner().invoke(app, ["check-one", "--pdf", str(pdf)])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["references"] == 2
    assert payload["document"]["source"] == "local"
    assert payload["document"]["title"] == "paper.pdf"
    found = {f["original_doi"]: f for f in payload["findings"]}
    assert set(found) == {KIDD, RETRACTED}
    assert found[RETRACTED]["category"] == "cited_retraction"
    assert found[KIDD]["check_module"] == "flora_replications"
    assert found[KIDD]["gate"] == {"status": "auto_pass", "reason": "distance_auto_pass"}
    assert found[RETRACTED]["gate"] == {"status": "rejected", "reason": "details_differ"}


@respx.mock
def test_check_one_writes_nothing(env, no_database, tmp_path):
    mock_citations()
    respx.post(GROBID).mock(return_value=httpx.Response(200, text=TEI))
    result = CliRunner().invoke(app, ["check-one", "--pdf", str(write_pdf(tmp_path))])
    assert result.exit_code == 0, result.output
    assert not Path("/nonexistent").exists()


@respx.mock
def test_check_one_too_short_pdf_skipped(env, no_database, tmp_path):
    grobid = respx.post(GROBID).mock(return_value=httpx.Response(200, text=TEI))
    pdf = write_pdf(tmp_path, pages=1, words=5)
    result = CliRunner().invoke(app, ["check-one", "--pdf", str(pdf)])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == {"skipped": "too_short"}
    assert not grobid.called


def test_check_one_requires_exactly_one_input(env, no_database, tmp_path):
    runner = CliRunner()
    assert runner.invoke(app, ["check-one"]).exit_code == 2
    both = ["check-one", "--doi", "x", "--pdf", str(write_pdf(tmp_path))]
    assert runner.invoke(app, both).exit_code == 2


@respx.mock
def test_check_one_unsupported_doi_exits_2(env, no_database):
    respx.get(url__regex=r"https://api\.osf\.io/v2/preprints/.*").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    result = CliRunner().invoke(app, ["check-one", "--doi", "10.1234/not.osf"])
    assert result.exit_code == 2
    assert "unsupported identifier" in result.output


@respx.mock
def test_check_one_doi_success(env, no_database):
    mock_citations()
    osf = json.loads((FIXTURES / "osf" / "preprints_page1.json").read_text())["data"][0]
    file_json = json.loads((FIXTURES / "osf" / "file_filea0000000000000000001.json").read_text())
    respx.get("https://api.osf.io/v2/preprints/6nruf_v1/").mock(
        return_value=httpx.Response(200, json={"data": osf})
    )
    respx.get("https://api.osf.io/v2/files/filea0000000000000000001/").mock(
        return_value=httpx.Response(200, json=file_json)
    )
    respx.get("https://osf.io/download/filea0000000000000000001/").mock(
        return_value=httpx.Response(
            200,
            content=make_pdf(pages=3, words_per_page=50),
            headers={"content-type": "application/pdf"},
        )
    )
    respx.post(GROBID).mock(return_value=httpx.Response(200, text=TEI))
    result = CliRunner().invoke(app, ["check-one", "--doi", "https://osf.io/6nruf_v1"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["references"] == 2
    assert {f["original_doi"] for f in payload["findings"]} == {KIDD, RETRACTED}
