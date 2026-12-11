import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
import respx
from sqlalchemy import create_engine, func, select
from sqlalchemy.pool import StaticPool

from forrt_notify.http import TransientHTTPError, build_client
from forrt_notify.models.db import (
    Base,
    Document,
    PipelineRun,
    Reference,
    RunActivity,
    make_session_factory,
)
from forrt_notify.models.repositories import (
    ArtifactRepo,
    DocumentRepo,
    ErrorRepo,
    ReferenceRepo,
)
from forrt_notify.models.schemas import SourceDocument, WorkType
from forrt_notify.parsing import (
    CachedLookup,
    CitationFetcher,
    CrossrefLookup,
    OpenAlexLookup,
    TeiCache,
    parse_cached_references,
)
from forrt_notify.pipeline.enrich import run_enrich

REPO_ROOT = Path(__file__).resolve().parents[2]
TEI = (REPO_ROOT / "tests" / "fixtures" / "grobid" / "3eazu_v1.tei.xml").read_text()
SHA = "a" * 64
CROSSREF = "https://api.crossref.org/works"
OPENALEX = "https://api.openalex.org/works"
TRANSFORM = "https://api.crossref.org/works/{doi}/transform"
NO_SLEEP = {"sleep": lambda _: None}


def make_doc(i: int = 1) -> SourceDocument:
    return SourceDocument(
        source="fake",
        source_id=f"d{i}_v1",
        work_family_id=f"d{i}",
        version=1,
        work_type=WorkType.PREPRINT,
        title=f"Doc {i}",
        landing_url=f"https://example.org/d{i}",
        file_url=f"https://files.test/d{i}.pdf",
        published_at=datetime(2026, 10, i, tzinfo=UTC),
    )


@pytest.fixture
def session_factory():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(engine)
    return make_session_factory(engine)


@pytest.fixture
def cache(tmp_path):
    return TeiCache(tmp_path / "tei")


def seed_parsed(sf, cache, *, put_file=True, refs=None, i=1):
    with sf.begin() as s:
        doc_id, _ = DocumentRepo(s).upsert(make_doc(i))
    if put_file:
        cache.put(doc_id, SHA, TEI)
    parsed = parse_cached_references(TEI, "tei") if refs is None else refs
    with sf.begin() as s:
        ReferenceRepo(s).replace(doc_id, parsed)
        ArtifactRepo(s).record(doc_id, SHA, cache.ref_for(doc_id, SHA), datetime.now(UTC))
        DocumentRepo(s).set_status(doc_id, "parsed")
    return doc_id


def enrich(sf, cache, client, use_cache=False, **kw):
    kw.setdefault("limit", 100)
    kw.setdefault("max_seconds", None)
    lookups = [
        CrossrefLookup(
            client, api_base="https://api.crossref.org", mailto="", delay_seconds=0, **NO_SLEEP
        ),
        OpenAlexLookup(
            client,
            api_base="https://api.openalex.org",
            mailto="",
            api_key="",
            delay_seconds=0,
            **NO_SLEEP,
        ),
    ]
    if use_cache:
        lookups = [CachedLookup(x, sf, miss_ttl=timedelta(days=30)) for x in lookups]
    fetcher = CitationFetcher(
        client, url_template=TRANSFORM, style="apa", delay_seconds=0, **NO_SLEEP
    )
    return run_enrich(sf, lookups=lookups, citations=fetcher, cache=cache, run_id="r1", **kw)


def transform_route(router, text="Some formatted citation, 2020."):
    return router.get(url__regex=r"https://api\.crossref\.org/works/.+/transform").mock(
        return_value=httpx.Response(200, text=text)
    )


def empty_searches(router):
    router.get(CROSSREF).mock(return_value=httpx.Response(200, json={"message": {"items": []}}))
    router.get(OPENALEX).mock(return_value=httpx.Response(200, json={"results": []}))


def rows(sf, doc_id):
    with sf() as s:
        return [
            (r.ref_index, r.doi, r.doi_source, r.match_distance)
            for r in s.scalars(
                select(Reference)
                .where(Reference.document_id == doc_id)
                .order_by(Reference.ref_index)
            )
        ]


def test_enrich_stage_fills_missing_dois_and_distances(session_factory, cache):
    refs = parse_cached_references(TEI, "tei")
    morse = refs[9]
    refs[9] = morse.model_copy(
        update={
            "doi": None,
            "doi_source": None,
            "raw_citation": "Morse, J. (2020). The changing face of qualitative inquiry.",
        }
    )
    doc_id = seed_parsed(session_factory, cache, refs=refs)
    crossref = json.loads(
        (REPO_ROOT / "tests/fixtures/enrich/crossref_biblio_morse2020.json").read_text()
    )
    apa = (REPO_ROOT / "tests/fixtures/enrich/crossref_apa_morse2020.txt").read_text().strip()
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        router.get(CROSSREF).mock(
            side_effect=lambda req: httpx.Response(
                200,
                json={"message": {"items": []}} if "query.title" in req.url.params else crossref,
            )
        )
        router.get(OPENALEX).mock(return_value=httpx.Response(200, json={"results": []}))
        transform_route(router, apa)
        result = enrich(session_factory, cache, client)
    assert (result.enriched, result.references, result.errors) == (1, 25, 0)
    assert result.dois_found == {"crossref": 1}
    assert result.distances == 1
    with session_factory() as s:
        assert s.get(Document, doc_id).status == "enriched"
        run = s.scalar(select(PipelineRun))
        assert run.stage == "enrich" and run.finished_at is not None
        assert run.meta_json["run_id"] == "r1"
    by_index = {r[0]: r for r in rows(session_factory, doc_id)}
    assert by_index[9][1:3] == ("10.1177/1609406920909938", "crossref")
    assert by_index[9][3] is not None
    assert by_index[1][2] == "raw" and by_index[1][3] is None
    assert by_index[0][1:] == (None, None, None)


def test_enrich_stage_is_idempotent(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        empty_searches(router)
        transform_route(router)
        enrich(session_factory, cache, client)
        first = rows(session_factory, doc_id)
        second_result = enrich(session_factory, cache, client)
    assert second_result.enriched == 0
    assert rows(session_factory, doc_id) == first


def test_missing_cache_file_uses_raw_citation_only(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache, put_file=False)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        crossref = router.get(CROSSREF).mock(
            return_value=httpx.Response(200, json={"message": {"items": []}})
        )
        router.get(OPENALEX).mock(return_value=httpx.Response(200, json={"results": []}))
        transform_route(router)
        result = enrich(session_factory, cache, client)
    assert result.enriched == 1 and result.errors == 0
    with session_factory() as s:
        assert s.get(Document, doc_id).status == "enriched"
    assert crossref.calls
    assert all("query=" in str(c.request.url) for c in crossref.calls)


def test_transient_error_stops_and_leaves_document_parsed(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        router.get(CROSSREF).mock(return_value=httpx.Response(503))
        router.get(OPENALEX).mock(return_value=httpx.Response(503))
        transform_route(router)
        result = enrich(session_factory, cache, client)
    assert result.stopped_early and result.enriched == 0
    assert result.stop_reason == "lookup_unavailable"
    with session_factory() as s:
        assert s.get(Document, doc_id).status == "parsed"


def test_document_without_references_becomes_enriched(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache, refs=[])
    with respx.mock(assert_all_called=False), build_client() as client:
        result = enrich(session_factory, cache, client)
    assert result.enriched == 1 and result.references == 0
    with session_factory() as s:
        assert s.get(Document, doc_id).status == "enriched"


def test_unexpected_error_counts_and_continues(session_factory, cache):
    first = seed_parsed(session_factory, cache, i=1)
    second = seed_parsed(session_factory, cache, refs=[], i=2)

    class Boom:
        name = "boom"

        def find_doi(self, query):
            raise RuntimeError("boom")

    with respx.mock(assert_all_called=False), build_client() as client:
        fetcher = CitationFetcher(
            client, url_template=TRANSFORM, style="apa", delay_seconds=0, **NO_SLEEP
        )
        result = run_enrich(
            session_factory,
            lookups=[Boom()],
            citations=fetcher,
            cache=cache,
            limit=10,
            max_seconds=None,
            run_id="r2",
        )
    assert result.errors == 1 and result.enriched == 1
    with session_factory() as s:
        assert s.get(Document, first).status == "parsed"
        assert s.get(Document, second).status == "enriched"


def test_max_seconds_stops_after_first_document(session_factory, cache):
    seed_parsed(session_factory, cache, refs=[], i=1)
    seed_parsed(session_factory, cache, refs=[], i=2)
    ticks = iter([0.0, 5.0, 10.0, 15.0])
    with respx.mock(assert_all_called=False), build_client() as client:
        result = enrich(session_factory, cache, client, max_seconds=1, clock=lambda: next(ticks))
    assert result.enriched == 1 and result.stopped_early
    assert result.stop_reason == "time_budget"


class RecordingLookup:
    name = "crossref"

    def __init__(self):
        self.queries = []

    def find_doi(self, query):
        self.queries.append(query)
        return None


class NoCitations:
    def fetch(self, doi):
        return None


def _run_with(session_factory, cache, lookup, run_id):
    return run_enrich(
        session_factory,
        lookups=[lookup],
        citations=NoCitations(),
        cache=cache,
        limit=10,
        max_seconds=None,
        run_id=run_id,
    )


def test_db_references_beyond_cache_use_raw_citation(session_factory, cache):
    refs = parse_cached_references(TEI, "tei")
    extra = refs[0].model_copy(
        update={"ref_index": 99, "raw_citation": "Extra, A. (2019). Beyond cache.", "doi": None}
    )
    doc_id = seed_parsed(session_factory, cache, refs=[*refs, extra])
    lookup = RecordingLookup()
    result = _run_with(session_factory, cache, lookup, "r3")
    assert result.enriched == 1 and result.errors == 0 and result.references == 26
    beyond = [q for q in lookup.queries if q.raw_citation == extra.raw_citation]
    assert len(beyond) == 1 and beyond[0].title is None and beyond[0].authors == ()
    with session_factory() as s:
        assert s.get(Document, doc_id).status == "enriched"


def test_cached_title_authors_year_are_used_by_ref_index(session_factory, cache):
    refs = parse_cached_references(TEI, "tei")
    bare = [r.model_copy(update={"title": None, "authors": [], "year": None}) for r in refs]
    seed_parsed(session_factory, cache, refs=bare)
    lookup = RecordingLookup()
    _run_with(session_factory, cache, lookup, "r4")
    first = lookup.queries[0]
    assert first.title == refs[0].title
    assert first.authors == tuple(refs[0].authors)


def test_transient_stop_keeps_first_document_enriched(session_factory, cache):
    first = seed_parsed(session_factory, cache, refs=[], i=1)
    second = seed_parsed(session_factory, cache, i=2)
    before = rows(session_factory, second)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        router.get(CROSSREF).mock(return_value=httpx.Response(503))
        router.get(OPENALEX).mock(return_value=httpx.Response(503))
        transform_route(router)
        result = enrich(session_factory, cache, client)
    assert result.stopped_early and result.enriched == 1
    with session_factory() as s:
        assert s.get(Document, first).status == "enriched"
        assert s.get(Document, second).status == "parsed"
    assert rows(session_factory, second) == before


def test_enrich_failure_records_problem_and_success_clears_it(session_factory, cache, monkeypatch):
    doc_id = seed_parsed(session_factory, cache)
    import forrt_notify.pipeline.enrich as stage

    original = stage._load_references
    monkeypatch.setattr(stage, "_load_references", lambda *a: (_ for _ in ()).throw(KeyError("x")))
    now = datetime(2026, 11, 1, tzinfo=UTC)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        enrich(session_factory, cache, client, now=lambda: now)
        enrich(session_factory, cache, client, now=lambda: now)
        with session_factory() as s:
            err = ErrorRepo(s).get(doc_id)
        assert (err.stage, err.reason, err.attempts, err.last_at) == ("enrich", "KeyError", 2, now)
        monkeypatch.setattr(stage, "_load_references", original)
        empty_searches(router)
        transform_route(router)
        enrich(session_factory, cache, client)
    with session_factory() as s:
        assert ErrorRepo(s).get(doc_id) is None


def test_enrich_only_runs_named_documents(session_factory, cache):
    first = seed_parsed(session_factory, cache, refs=[], i=1)
    second = seed_parsed(session_factory, cache, refs=[], i=2)
    with respx.mock(assert_all_called=False), build_client() as client:
        result = enrich(session_factory, cache, client, document_ids=[second])
    assert result.enriched == 1
    with session_factory() as s:
        assert s.get(Document, first).status == "parsed"
        assert s.get(Document, second).status == "enriched"


def test_enrich_reports_each_reference_and_clears_row_on_finish(session_factory, cache, reports):
    doc_id = seed_parsed(session_factory, cache)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        empty_searches(router)
        transform_route(router)
        enrich(session_factory, cache, client)
    assert {step for step, _ in reports} == {"looking_up"}
    first = reports[0][1]
    assert first["document_id"] == doc_id
    assert first["detail"].startswith("Reference 1 of 25: ")
    assert (first["position"], first["total"]) == (1, 1)
    assert len(reports) == 25
    with session_factory() as s:
        assert s.scalar(select(func.count()).select_from(RunActivity)) == 0


def test_failure_message_is_redacted_before_storage(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache)

    class Leaky:
        name = "leaky"

        def find_doi(self, query):
            raise RuntimeError("GET https://x.org/w?api_key=SECRET failed for me@lab.org")

    with respx.mock(assert_all_called=False), build_client() as client:
        fetcher = CitationFetcher(
            client, url_template=TRANSFORM, style="apa", delay_seconds=0, **NO_SLEEP
        )
        run_enrich(
            session_factory,
            lookups=[Leaky()],
            citations=fetcher,
            cache=cache,
            limit=10,
            max_seconds=None,
            run_id="r3",
        )
    with session_factory() as s:
        message = ErrorRepo(s).get(doc_id).message
    assert message == "GET https://x.org/w?api_key=*** failed for ***"


def test_lookup_stop_keeps_a_redacted_detail_in_run_meta(session_factory, cache):
    seed_parsed(session_factory, cache)

    class Quota:
        name = "quota"

        def find_doi(self, query):
            raise TransientHTTPError("https://x.org/w?api_key=SECRET asked to retry after 3600s")

    with respx.mock(assert_all_called=False), build_client() as client:
        fetcher = CitationFetcher(
            client, url_template=TRANSFORM, style="apa", delay_seconds=0, **NO_SLEEP
        )
        run_enrich(
            session_factory,
            lookups=[Quota()],
            citations=fetcher,
            cache=cache,
            limit=10,
            max_seconds=None,
            run_id="r4",
        )
    with session_factory() as s:
        meta = s.scalar(select(PipelineRun).where(PipelineRun.stage == "enrich")).meta_json
    assert meta["stop_reason"] == "lookup_unavailable"
    assert meta["stop_detail"] == "https://x.org/w?api_key=*** asked to retry after 3600s"


def test_unexpected_error_logs_one_traceback_and_transient_none(session_factory, cache, capsys):
    from forrt_notify.logging import configure_logging

    configure_logging(json=True)
    seed_parsed(session_factory, cache, i=1)

    class Boom:
        name = "boom"

        def find_doi(self, query):
            raise RuntimeError("boom")

    with respx.mock(assert_all_called=False), build_client() as client:
        fetcher = CitationFetcher(
            client, url_template=TRANSFORM, style="apa", delay_seconds=0, **NO_SLEEP
        )
        run_enrich(
            session_factory,
            lookups=[Boom()],
            citations=fetcher,
            cache=cache,
            limit=10,
            max_seconds=None,
            run_id="r3",
        )
    lines = [json.loads(line) for line in capsys.readouterr().err.splitlines() if line]
    failures = [r for r in lines if r["event"] == "enrich_failed"]
    assert len(failures) == 1
    assert "Traceback" in failures[0]["exception"]


def test_transient_error_logs_no_traceback(session_factory, cache, capsys):
    from forrt_notify.logging import configure_logging

    configure_logging(json=True)
    seed_parsed(session_factory, cache)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        router.get(CROSSREF).mock(return_value=httpx.Response(503))
        router.get(OPENALEX).mock(return_value=httpx.Response(503))
        transform_route(router)
        enrich(session_factory, cache, client)
    err = capsys.readouterr().err
    assert "enrich_transient_error" in err
    assert "Traceback" not in err


def test_second_enrich_of_same_paper_makes_no_lookup_calls(session_factory, cache):
    doc_id = seed_parsed(session_factory, cache)
    with respx.mock(assert_all_called=False) as router, build_client() as client:
        crossref = router.get(CROSSREF).mock(
            return_value=httpx.Response(200, json={"message": {"items": []}})
        )
        openalex = router.get(OPENALEX).mock(return_value=httpx.Response(200, json={"results": []}))
        transform_route(router)
        enrich(session_factory, cache, client, use_cache=True)
        first_calls = (crossref.call_count, openalex.call_count)
        with session_factory.begin() as s:
            DocumentRepo(s).set_status(doc_id, "parsed")
        enrich(session_factory, cache, client, use_cache=True)
    assert first_calls[0] > 0
    assert (crossref.call_count, openalex.call_count) == first_calls
    with session_factory() as s:
        runs = list(s.scalars(select(PipelineRun).order_by(PipelineRun.id)))
    assert runs[0].meta_json["lookup_cache"]["misses"] > 0
    assert runs[1].meta_json["lookup_cache"] == {
        "hits": runs[0].meta_json["lookup_cache"]["misses"],
        "misses": 0,
    }
