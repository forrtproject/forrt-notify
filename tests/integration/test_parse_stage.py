import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
import respx
import structlog.testing
from pdf_factory import make_pdf
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool
from typer.testing import CliRunner

from forrt_notify.cli import app
from forrt_notify.config import IngestSettings, OsfSettings, ParsingSettings
from forrt_notify.http import TransientHTTPError, build_client
from forrt_notify.logging import configure_logging
from forrt_notify.models.db import (
    Base,
    Document,
    DocumentArtifact,
    PipelineRun,
    Reference,
    RunActivity,
    make_engine,
    make_session_factory,
)
from forrt_notify.models.repositories import DocumentRepo, ErrorRepo
from forrt_notify.models.schemas import SourceDocument, WorkType
from forrt_notify.parsing import GrobidClient, TeiCache
from forrt_notify.pipeline.parse import run_parse
from forrt_notify.sources.osf_preprints import OsfPreprintsAdapter

NOW = datetime(2026, 11, 1, tzinfo=UTC)
REPO_ROOT = Path(__file__).resolve().parents[2]
TEI = (REPO_ROOT / "tests" / "fixtures" / "grobid" / "3eazu_v1.tei.xml").read_text()
GROBID = "http://grobid.test"
PROCESS = f"{GROBID}/api/processReferences"
PDF = make_pdf(pages=5, words_per_page=250)
JATS = (REPO_ROOT / "tests" / "fixtures" / "jats" / "element_citation_PMC4573467.xml").read_bytes()


def file_url(i: int) -> str:
    return f"https://files.test/d{i}.pdf"


def make_doc(i: int, *, with_file: bool = True) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"d{i}_v1",
        work_family_id=f"d{i}",
        version=1,
        work_type=WorkType.PREPRINT,
        title=f"Doc {i}",
        landing_url=f"https://example.org/d{i}",
        file_url=file_url(i) if with_file else None,
        published_at=datetime(2026, 10, i, tzinfo=UTC),
    )


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


def seed(sf, *docs):
    with sf.begin() as s:
        return [DocumentRepo(s).upsert(d)[0] for d in docs]


def status_of(sf, doc_id):
    with sf() as s:
        return s.get(Document, doc_id).status


def parse(sf, tmp_path, **kw):
    kw.setdefault("limit", 100)
    kw.setdefault("max_seconds", None)
    kw.setdefault("soffice_bin", None)
    settings = ParsingSettings(request_delay_seconds=0, min_pdf_pages=5, min_pdf_words=1000)
    with build_client(token=None) as dl, httpx.Client() as gc:
        grobid = GrobidClient(gc, GROBID, timeout_seconds=5, sleep=lambda _: None)
        return run_parse(
            sf,
            download_client=dl,
            grobid=grobid,
            cache=TeiCache(tmp_path / "tei"),
            settings=settings,
            run_id="r1",
            sleep=lambda _: None,
            **kw,
        )


def serve(router, i, body=PDF):
    router.get(file_url(i)).mock(return_value=httpx.Response(200, content=body))


def test_happy_path_stores_references_artifact_and_cache(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        route = router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert route.call_count == 1
    assert (result.parsed, result.references, result.errors, result.cache_hits) == (1, 25, 0, 0)
    assert not result.stopped_early
    assert status_of(session_factory, doc_id) == "parsed"
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Reference)) == 25
        artifact = s.scalar(select(DocumentArtifact))
        assert artifact.tei_ref == f"{doc_id}/{artifact.file_sha256}.tei.xml"
        assert artifact.parsed_at is not None
        run = s.scalar(select(PipelineRun))
        assert run.stage == "parse" and run.source is None
        assert run.finished_at is not None
        assert run.items_processed == 1
        assert run.meta_json["references"] == 25
        assert run.meta_json["run_id"] == "r1"
    assert (tmp_path / "tei" / artifact.tei_ref).is_file()


def test_rerun_uses_cache_without_calling_grobid(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        route = router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path)
        with session_factory.begin() as s:
            DocumentRepo(s).set_status(doc_id, "ingested")
        result = parse(session_factory, tmp_path)
    assert route.call_count == 1
    assert result.cache_hits == 1 and result.parsed == 1
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(Reference)) == 25
        assert s.scalar(select(func.count()).select_from(DocumentArtifact)) == 1


def test_svg_body_is_marked_unsupported(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        route = router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert route.call_count == 0
    assert result.skipped == {"unsupported_format": 1}
    assert status_of(session_factory, doc_id) == "unsupported"


def test_jats_body_parsed_without_grobid(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, JATS)
        route = router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert route.call_count == 0
    assert (result.parsed, result.references) == (1, 22)
    assert status_of(session_factory, doc_id) == "parsed"
    with session_factory() as s:
        artifact = s.scalar(select(DocumentArtifact))
        assert TeiCache.format_of(artifact.tei_ref) == "jats"
        assert artifact.tei_ref == f"{doc_id}/{artifact.file_sha256}.jats.xml"
    assert (tmp_path / "tei" / artifact.tei_ref).is_file()


def test_tei_body_parsed_without_grobid(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, TEI.encode())
        route = router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert route.call_count == 0
    assert (result.parsed, result.references) == (1, 25)
    assert status_of(session_factory, doc_id) == "parsed"
    with session_factory() as s:
        assert TeiCache.format_of(s.scalar(select(DocumentArtifact)).tei_ref) == "tei"


def test_pdf_artifact_format_is_tei(session_factory, tmp_path):
    seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path)
    with session_factory() as s:
        assert TeiCache.format_of(s.scalar(select(DocumentArtifact)).tei_ref) == "tei"


def test_unsupported_does_not_consume_limit(session_factory, tmp_path):
    bad, good = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path, limit=1)
        assert status_of(session_factory, bad) == "unsupported"
        assert status_of(session_factory, good) == "ingested"
        result = parse(session_factory, tmp_path, limit=1)
    assert result.parsed == 1
    assert status_of(session_factory, good) == "parsed"
    assert status_of(session_factory, bad) == "unsupported"


def test_retry_unsupported_reparses_them(session_factory, tmp_path):
    bad, good = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, b'<svg xmlns="http://www.w3.org/2000/svg"/>')
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path, limit=1)
        serve(router, 1, JATS)
        result = parse(session_factory, tmp_path, limit=1, retry_unsupported=True)
    assert result.parsed == 1 and result.references == 22
    assert status_of(session_factory, bad) == "parsed"
    assert status_of(session_factory, good) == "ingested"


def test_malformed_jats_skips_and_run_continues(session_factory, tmp_path):
    bad, good = seed(session_factory, make_doc(1), make_doc(2))
    broken = b"<?xml version='1.0'?><article><back><ref-list><ref></ref-list></back></article>"
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, broken)
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"jats_invalid": 1}
    assert result.parsed == 1
    assert status_of(session_factory, bad) == "skipped"
    assert status_of(session_factory, good) == "parsed"


def test_malformed_tei_skips_without_caching(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    body = b'<?xml version="1.0"?><TEI xmlns="http://www.tei-c.org/ns/1.0"><broken></TEI>'
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, body)
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"tei_invalid": 1}
    assert status_of(session_factory, doc_id) == "skipped"
    assert not list((tmp_path / "tei").rglob("*.xml"))


def test_cli_retry_unsupported_flag_passed_through(tmp_path, monkeypatch):
    import forrt_notify.pipeline.parse as stage

    seen = {}

    def fake(*args, **kwargs):
        seen.update(kwargs)
        return stage.ParseResult("r", 0, {}, 0, 0, 0, False)

    monkeypatch.setattr(stage, "run_parse", fake)
    url = f"sqlite:///{tmp_path / 'n.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    Base.metadata.create_all(make_engine(url))
    monkeypatch.setenv("GROBID_URL", GROBID)
    monkeypatch.setenv("PARSING__CACHE_DIR", str(tmp_path / "tei"))
    monkeypatch.chdir(REPO_ROOT)
    runner = CliRunner()
    assert runner.invoke(app, ["run", "--stage", "parse"]).exit_code == 0
    assert seen["retry_unsupported"] is False
    assert runner.invoke(app, ["run", "--stage", "parse", "--retry-unsupported"]).exit_code == 0
    assert seen["retry_unsupported"] is True


def test_grobid_204_parses_with_zero_references(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(204))
        result = parse(session_factory, tmp_path)
    assert (result.parsed, result.references) == (1, 0)
    assert status_of(session_factory, doc_id) == "parsed"


def test_grobid_rejection_skips_document(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(400))
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"grobid_rejected": 1}
    assert status_of(session_factory, doc_id) == "skipped"


def test_invalid_tei_skips_document(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text="<not-tei"))
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"tei_invalid": 1}
    assert status_of(session_factory, doc_id) == "skipped"


def test_grobid_down_stops_run_and_leaves_document_ingested(session_factory, tmp_path):
    first, second = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        serve(router, 2)
        router.post(PROCESS).mock(side_effect=httpx.ConnectError("refused"))
        result = parse(session_factory, tmp_path)
    assert result.stopped_early and result.errors == 1 and result.parsed == 0
    assert result.stop_reason == "parse_failed"
    assert status_of(session_factory, first) == "ingested"
    assert status_of(session_factory, second) == "ingested"
    with session_factory() as s:
        run = s.scalar(select(PipelineRun))
        assert run.finished_at is not None and run.errors_count == 1


def test_download_outage_stops_run(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        router.get(file_url(1)).mock(return_value=httpx.Response(503))
        result = parse(session_factory, tmp_path)
    assert result.stopped_early and result.errors == 1
    assert status_of(session_factory, doc_id) == "ingested"


def test_docx_without_mime_or_soffice_is_unsupported_and_run_continues(session_factory, tmp_path):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", "<w/>")
    docx, good = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, buf.getvalue())
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"conversion_unavailable": 1}
    assert result.parsed == 1 and not result.stopped_early
    assert status_of(session_factory, docx) == "unsupported"
    assert status_of(session_factory, good) == "parsed"


def test_docx_by_mime_without_soffice_is_left_out_and_does_not_use_the_limit(
    session_factory, tmp_path
):
    docx = make_doc(1).model_copy(update={"file_mime": "application/msword"})
    docx_id, pdf_id = seed(session_factory, docx, make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        docx_route = router.get(file_url(1)).mock(return_value=httpx.Response(200, content=PDF))
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        with structlog.testing.capture_logs() as logs:
            result = parse(session_factory, tmp_path, limit=1)
    assert result.parsed == 1 and not docx_route.called
    assert status_of(session_factory, pdf_id) == "parsed"
    assert status_of(session_factory, docx_id) == "ingested"
    warned = [e for e in logs if e["event"] == "soffice_missing"]
    assert len(warned) == 1 and warned[0]["left_out"] == 1


def test_download_4xx_skips_document_and_run_continues(session_factory, tmp_path):
    blocked, good = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        router.get(file_url(1)).mock(return_value=httpx.Response(403))
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path, limit=2)
    assert result.skipped == {"file_unavailable": 1}
    assert result.parsed == 1 and not result.stopped_early and result.errors == 0
    assert status_of(session_factory, blocked) == "skipped"
    assert status_of(session_factory, good) == "parsed"


def test_download_client_sends_no_authorization(session_factory, tmp_path):
    seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        file_route = router.get(file_url(1)).mock(return_value=httpx.Response(200, content=PDF))
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path)
    assert "authorization" not in file_route.calls[0].request.headers


def test_no_file_document_is_parsed_after_refetch_finds_a_file(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))
    calls = []

    def refetch(source, source_id):
        calls.append((source, source_id))
        return make_doc(1)

    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path, refetch=refetch)
    assert calls == [("fake", "d1_v1")]
    assert result.parsed == 1
    assert status_of(session_factory, doc_id) == "parsed"
    with session_factory() as s:
        assert s.get(Document, doc_id).file_url == file_url(1)


@pytest.mark.parametrize("mode", ["still_no_file", "refetch_none", "no_refetch"])
def test_no_file_document_is_skipped_when_refetch_cannot_help(session_factory, tmp_path, mode):
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))
    refetch = {
        "still_no_file": lambda s, i: make_doc(1, with_file=False),
        "refetch_none": lambda s, i: None,
        "no_refetch": None,
    }[mode]
    result = parse(session_factory, tmp_path, refetch=refetch)
    assert result.skipped == {"no_file": 1}
    assert status_of(session_factory, doc_id) == "skipped"


@pytest.mark.parametrize("status", [403, 410])
def test_refetch_permanent_4xx_skips_as_no_file(session_factory, tmp_path, status):
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))

    def refetch(source, source_id):
        request = httpx.Request("GET", "https://api.test/x")
        raise httpx.HTTPStatusError("nope", request=request, response=httpx.Response(status))

    result = parse(session_factory, tmp_path, refetch=refetch)
    assert result.skipped == {"no_file": 1}
    assert not result.stopped_early
    assert status_of(session_factory, doc_id) == "skipped"


def test_refetch_transient_file_lookup_failure_stops_run_via_osf_adapter(session_factory, tmp_path):
    api = "https://api.osf.io/v2"
    fixtures = Path(__file__).parent.parent / "fixtures" / "osf"
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))
    with httpx.Client() as osf_client:
        adapter = OsfPreprintsAdapter(
            osf_client, OsfSettings(), IngestSettings(), sleep=lambda _: None
        )
        with respx.mock(assert_all_called=False) as router:
            router.get(f"{api}/preprints/5b8xu_v2/").mock(
                return_value=httpx.Response(
                    200, json=json.loads((fixtures / "preprint_single.json").read_text())
                )
            )
            router.get(f"{api}/files/fileb0000000000000000002/").mock(
                return_value=httpx.Response(500)
            )
            result = parse(
                session_factory,
                tmp_path,
                refetch=lambda source, source_id: adapter.fetch_one("5b8xu_v2"),
            )
    assert result.stopped_early and result.errors == 1
    assert status_of(session_factory, doc_id) == "ingested"


def test_refetch_transient_failure_stops_run(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))

    def refetch(source, source_id):
        raise TransientHTTPError("osf down")

    result = parse(session_factory, tmp_path, refetch=refetch)
    assert result.stopped_early and result.errors == 1
    assert status_of(session_factory, doc_id) == "ingested"


def test_no_file_documents_count_towards_limit(session_factory, tmp_path):
    seed(session_factory, make_doc(1, with_file=False), make_doc(2), make_doc(3))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 2)
        serve(router, 3)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path, limit=2)
    assert result.parsed + sum(result.skipped.values()) == 2


def test_zero_budget_processes_exactly_one_document(session_factory, tmp_path):
    seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path, max_seconds=0)
    assert result.parsed == 1 and result.stopped_early and result.errors == 0
    assert result.stop_reason == "time_budget"


def test_log_context_carries_run_id_stage_and_document_id(session_factory, tmp_path, capsys):
    configure_logging(json=True)
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, b"<html/>")
        parse(session_factory, tmp_path)
    events = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line]
    skipped = next(e for e in events if e["event"] == "document_skipped")
    assert (skipped["run_id"], skipped["stage"], skipped["document_id"]) == ("r1", "parse", doc_id)


def test_cli_run_parse_prints_json(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'notify.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("GROBID_URL", GROBID)
    monkeypatch.setenv("PARSING__CACHE_DIR", str(tmp_path / "tei"))
    monkeypatch.setenv("PARSING__REQUEST_DELAY_SECONDS", "0")
    monkeypatch.chdir(REPO_ROOT)
    runner = CliRunner()
    assert runner.invoke(app, ["db", "upgrade"]).exit_code == 0
    engine = create_engine(url)
    seed(make_session_factory(engine), make_doc(1))
    engine.dispose()
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = runner.invoke(app, ["run", "--stage", "parse"])
    assert result.exit_code == 0, result.stderr
    payload = json.loads(result.stdout)
    assert payload["parsed"] == 1 and payload["references"] == 25


def test_cli_run_parse_exits_1_on_errors(tmp_path, monkeypatch):
    def down(self, pdf):
        raise TransientHTTPError("grobid down")

    monkeypatch.setattr(GrobidClient, "process_references", down)
    url = f"sqlite:///{tmp_path / 'notify.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    monkeypatch.setenv("GROBID_URL", GROBID)
    monkeypatch.setenv("PARSING__CACHE_DIR", str(tmp_path / "tei"))
    monkeypatch.setenv("PARSING__REQUEST_DELAY_SECONDS", "0")
    monkeypatch.chdir(REPO_ROOT)
    runner = CliRunner()
    assert runner.invoke(app, ["db", "upgrade"]).exit_code == 0
    engine = create_engine(url)
    seed(make_session_factory(engine), make_doc(1))
    engine.dispose()
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        result = runner.invoke(app, ["run", "--stage", "parse"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["errors"] == 1


def test_convertible_mime_without_soffice_is_left_out_of_the_limit(session_factory, tmp_path):
    html = make_doc(1).model_copy(update={"file_mime": "text/html"})
    html_id, pdf_id = seed(session_factory, html, make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        html_route = router.get(file_url(1)).mock(return_value=httpx.Response(200, content=b"<p>"))
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        with structlog.testing.capture_logs() as logs:
            result = parse(session_factory, tmp_path, limit=1)
    assert result.parsed == 1 and not html_route.called
    assert status_of(session_factory, pdf_id) == "parsed"
    assert status_of(session_factory, html_id) == "ingested"
    assert [e["left_out"] for e in logs if e["event"] == "soffice_missing"] == [1]


def test_mismatched_mime_convertible_without_soffice_becomes_unsupported(session_factory, tmp_path):
    rtf = make_doc(1).model_copy(update={"file_mime": "application/octet-stream"})
    (doc_id,) = seed(session_factory, rtf)
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, b"{\\rtf1\\ansi hello}")
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"conversion_unavailable": 1}
    assert status_of(session_factory, doc_id) == "unsupported"


def test_latin1_declared_jats_is_parsed_and_cached_as_utf8(session_factory, tmp_path):
    body = (
        '<?xml version="1.0" encoding="ISO-8859-1"?><article><back><ref-list><ref>'
        "<mixed-citation>Caf\xe9 au lait. 2020.</mixed-citation></ref></ref-list></back></article>"
    ).encode("latin-1")
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, body)
        result = parse(session_factory, tmp_path)
    assert (result.parsed, result.references) == (1, 1)
    with session_factory() as s:
        ref = s.scalar(select(DocumentArtifact)).tei_ref
    cached = (tmp_path / "tei" / ref).read_text(encoding="utf-8")
    assert "Café" in cached and 'encoding="UTF-8"' in cached


def test_undecodable_xml_bytes_are_jats_invalid(session_factory, tmp_path):
    body = (
        b'<?xml version="1.0" encoding="UTF-8"?><article><back><ref-list/>\xff\xfe</back></article>'
    )
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, body)
        result = parse(session_factory, tmp_path)
    assert result.skipped == {"jats_invalid": 1}
    assert status_of(session_factory, doc_id) == "skipped"


def error_of(sf, doc_id):
    with sf() as s:
        return ErrorRepo(s).get(doc_id)


def test_no_file_skip_records_problem(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))
    parse(session_factory, tmp_path, refetch=None, now=lambda: NOW)
    err = error_of(session_factory, doc_id)
    assert (err.stage, err.reason, err.attempts, err.last_at) == ("parse", "no_file", 1, NOW)


def test_parse_crash_records_problem_and_success_clears_it(session_factory, tmp_path):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(side_effect=httpx.ConnectError("refused"))
        parse(session_factory, tmp_path, now=lambda: NOW)
    err = error_of(session_factory, doc_id)
    assert (err.stage, err.attempts) == ("parse", 1)
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path)
    assert status_of(session_factory, doc_id) == "parsed"
    assert error_of(session_factory, doc_id) is None


def test_parse_only_runs_named_documents(session_factory, tmp_path):
    first, second = seed(session_factory, make_doc(1), make_doc(2))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        serve(router, 2)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        result = parse(session_factory, tmp_path, document_ids=[second])
    assert result.parsed == 1
    assert status_of(session_factory, first) == "ingested"
    assert status_of(session_factory, second) == "parsed"


def test_recording_failure_does_not_change_control_flow(session_factory, tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise RuntimeError("db gone")

    monkeypatch.setattr(ErrorRepo, "record", boom)
    (doc_id,) = seed(session_factory, make_doc(1, with_file=False))
    result = parse(session_factory, tmp_path, refetch=None)
    assert result.skipped == {"no_file": 1}
    assert status_of(session_factory, doc_id) == "skipped"
    assert error_of(session_factory, doc_id) is None


def test_parse_reports_pdf_substeps_and_clears_row(session_factory, tmp_path, reports):
    (doc_id,) = seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1)
        router.post(PROCESS).mock(return_value=httpx.Response(200, text=TEI))
        parse(session_factory, tmp_path)
    assert [step for step, _ in reports] == ["downloading", "extracting", "saving_references"]
    assert {kw["document_id"] for _, kw in reports} == {doc_id}
    assert {(kw["position"], kw["total"]) for _, kw in reports} == {(1, 1)}
    assert reports[1][1]["detail"] == "GROBID"
    assert reports[2][1]["detail"] == "25 references"
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0


def test_parse_reports_jats_extractor(session_factory, tmp_path, reports):
    seed(session_factory, make_doc(1))
    with respx.mock(assert_all_called=False) as router:
        serve(router, 1, JATS)
        parse(session_factory, tmp_path)
    assert dict(reports)["extracting"]["detail"] == "JATS"
