from forrt_notify.models.schemas import ExtractedReference
from forrt_notify.parsing.enrich import build_query, enrich_reference
from forrt_notify.parsing.matching import LookupFailed, ReferenceQuery

RAW = "Smith, J. (2020). A study of things. Journal of Stuff, 1(2), 3-4."


class FakeLookup:
    def __init__(self, name: str, doi: str | None) -> None:
        self.name = name
        self._doi = doi
        self.calls = 0

    def find_doi(self, query: ReferenceQuery) -> str | None:
        self.calls += 1
        return self._doi


class FakeCitations:
    def __init__(self, text: str | None) -> None:
        self._text = text
        self.calls: list[str] = []

    def fetch(self, doi: str) -> str | None:
        self.calls.append(doi)
        return self._text


def _ref(raw: str = RAW, doi: str | None = None, source: str | None = None, **kw):
    return ExtractedReference(ref_index=0, raw_citation=raw, doi=doi, doi_source=source, **kw)


def test_raw_doi_skips_lookups_and_distance():
    lookup = FakeLookup("crossref", "10.1234/zzzzzzz")
    citations = FakeCitations(RAW)
    ref = _ref(raw=RAW + " https://doi.org/10.1234/abcdef1")
    out = enrich_reference(ref, lookups=[lookup], citations=citations)
    assert (out.doi, out.doi_source, out.match_distance) == ("10.1234/abcdef1", "raw", None)
    assert lookup.calls == 0
    assert citations.calls == []


def test_grobid_doi_gets_distance():
    out = enrich_reference(
        _ref(doi="10.1234/abcdef", source="grobid"), lookups=[], citations=FakeCitations(RAW)
    )
    assert out.doi_source == "grobid"
    assert out.match_distance == 0.0


def test_jats_doi_gets_distance():
    out = enrich_reference(
        _ref(doi="10.1234/abcdef", source="jats"), lookups=[], citations=FakeCitations("Other text")
    )
    assert out.doi_source == "jats"
    assert out.match_distance is not None and out.match_distance > 0


def test_missing_doi_uses_first_lookup_that_answers():
    crossref = FakeLookup("crossref", None)
    openalex = FakeLookup("openalex", "10.1234/abcdef")
    out = enrich_reference(_ref(), lookups=[crossref, openalex], citations=FakeCitations(RAW))
    assert (out.doi, out.doi_source) == ("10.1234/abcdef", "openalex")
    assert out.match_distance == 0.0


def test_first_answer_stops_chain():
    second = FakeLookup("openalex", "10.1234/second1")
    out = enrich_reference(
        _ref(),
        lookups=[FakeLookup("crossref", "10.1234/first11"), second],
        citations=FakeCitations(None),
    )
    assert out.doi_source == "crossref"
    assert second.calls == 0


def test_lookup_returning_overlong_doi_is_skipped():
    first = FakeLookup("crossref", "10.1234/" + "a" * 300)
    second = FakeLookup("openalex", "10.1234/abcdef")
    out = enrich_reference(_ref(), lookups=[first, second], citations=FakeCitations(None))
    assert (out.doi, out.doi_source) == ("10.1234/abcdef", "openalex")


def test_lookup_returning_whitespace_or_non_doi_is_skipped():
    out = enrich_reference(
        _ref(),
        lookups=[
            FakeLookup("crossref", "10.1234/a b"),
            FakeLookup("x", "not a doi"),
            FakeLookup("openalex", "10.1234/abcdef"),
        ],
        citations=FakeCitations(None),
    )
    assert out.doi_source == "openalex"


def test_no_citation_text_gives_none_distance():
    out = enrich_reference(
        _ref(doi="10.1234/abcdef", source="grobid"), lookups=[], citations=FakeCitations(None)
    )
    assert out.match_distance is None


def test_no_doi_anywhere_leaves_none():
    out = enrich_reference(
        _ref(), lookups=[FakeLookup("crossref", None)], citations=FakeCitations(RAW)
    )
    assert (out.doi, out.doi_source, out.match_distance) == (None, None, None)


def test_input_is_not_mutated():
    ref = _ref()
    enrich_reference(
        ref, lookups=[FakeLookup("crossref", "10.1234/abcdef")], citations=FakeCitations(None)
    )
    assert ref.doi is None


def test_build_query_prefers_raw_year():
    q = build_query(_ref(title="T", authors=["A", "B"], year=1999))
    assert q == ReferenceQuery(raw_citation=RAW, title="T", authors=("A", "B"), year=2020)


def test_build_query_falls_back_to_ref_year():
    q = build_query(_ref(raw="no year here", year=1999))
    assert q.year == 1999


def test_conflicting_parsed_and_raw_dois_fall_back_to_lookup():
    raw = RAW + " doi:10.1234/aaaaaa1 doi:10.1234/bbbbbb2"
    out = enrich_reference(
        _ref(raw=raw, doi="10.1234/cccccc3", source="grobid"),
        lookups=[FakeLookup("crossref", "10.1234/dddddd4")],
        citations=FakeCitations("Other text"),
    )
    assert (out.doi, out.doi_source) == ("10.1234/dddddd4", "crossref")
    assert out.match_distance is not None


def test_lookup_failed_is_treated_as_no_result_and_next_lookup_runs():
    class Failing(FakeLookup):
        def find_doi(self, query: ReferenceQuery) -> str | None:
            raise LookupFailed("down")

    second = FakeLookup("openalex", "10.1234/abcdef1")
    out = enrich_reference(
        _ref(), lookups=[Failing("crossref", None), second], citations=FakeCitations(None)
    )
    assert (out.doi, out.doi_source) == ("10.1234/abcdef1", "openalex")
